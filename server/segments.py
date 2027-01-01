"""버튼으로 나눈 통화 구간을 파일에 저장하고, 시작한 순서대로 글로 바꾼다."""

import asyncio
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import numpy as np

from server import typeless
from server.audio_out import SAMPLE_BYTES, SAMPLE_RATE, AudioOut, AudioOutError

# 끝내기를 누른 뒤에도 늦게 도착하는 통화 소리를 더 받는 시간(초)
LATE_AUDIO_TIME = 0.5
# Typeless가 마이크를 여는 동안 첫마디가 잘리지 않도록 앞에 넣는 무음(초).
# 통화 소리가 고르지 않게 도착할 때 끊기지 않게 하는 여유이기도 하다.
LEAD_SILENCE = 0.5
POLL_INTERVAL = 0.02
ATTEMPTS = 2
# 글이 잘못 나왔을 때 다시 바꿀 수 있도록 녹음을 더 보관하는 시간(초)
KEEP_TIME = 600
# 가장 큰 소리가 이보다 작으면 말하지 않은 것으로 본다(16비트 기준 약 -44dB).
SILENCE_PEAK = 200

log = logging.getLogger(__name__)


class State(StrEnum):
    RECORDING = "recording"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SegmentError(RuntimeError):
    """지금 상태에서는 할 수 없는 요청이다."""


@dataclass(eq=False)
class Segment:
    id: str
    path: Path
    state: State = State.RECORDING
    text: str = ""
    error: str = ""
    started_at: float = field(default_factory=time.time)
    # 지금까지 들어온 가장 큰 소리
    peak: int = 0
    # 더 들어올 소리가 없음
    complete: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def can_retry(self) -> bool:
        return self.state in (State.DONE, State.FAILED) and self.path.exists()


Dictate = Callable[[Callable[[], Awaitable[None]]], Awaitable[str]]


class Segments:
    """모든 메서드는 이벤트 루프에서 부른다. run()이 돌고 있어야 글로 바뀐다."""

    def __init__(
        self,
        folder: Path,
        on_change: Callable[[Segment], None] = lambda segment: None,
        channels: int = 2,
        dictate: Dictate = typeless.dictate,
        open_output: Callable[..., AudioOut] = AudioOut,
    ):
        self._folder = folder
        self._on_change = on_change
        self._channels = channels
        self._dictate = dictate
        self._open_output = open_output
        self._segments: dict[str, Segment] = {}
        self._queue: asyncio.Queue[Segment] = asyncio.Queue()
        self._current: Segment | None = None
        self._file = None
        self._closing: asyncio.TimerHandle | None = None
        self._working: tuple[Segment, asyncio.Task] | None = None

    def all(self) -> list[Segment]:
        return list(self._segments.values())

    def restore(self) -> None:
        """서버가 꺼질 때 글로 바꾸지 못한 녹음을 다시 시도할 수 있게 불러온다."""
        files = [path for path in self._folder.glob("*.pcm") if path.is_file()]
        for path in sorted(files, key=lambda path: path.stat().st_mtime):
            if path.stat().st_size == 0:
                path.unlink()
                continue
            segment = Segment(
                path.stem, path, State.FAILED, error="서버가 꺼져서 멈췄습니다.", started_at=path.stat().st_mtime
            )
            segment.complete.set()
            self._segments[segment.id] = segment

    def start(self) -> Segment:
        """새 구간을 시작한다. Typeless가 쉬고 있으면 말하는 동안 바로 들려준다."""
        if self._current and self._current.state is State.RECORDING:
            raise SegmentError("이미 말하는 중입니다.")
        self._complete_current()
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        segment_id = uuid.uuid4().hex
        segment = Segment(segment_id, self._folder / f"{segment_id}.pcm")
        # 통화 녹음이므로 본인만 읽을 수 있게 만든다.
        descriptor = os.open(segment.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._file = open(descriptor, "wb", buffering=0)
        self._current = segment
        self._segments[segment.id] = segment
        self._queue.put_nowait(segment)
        self._on_change(segment)
        return segment

    def feed(self, pcm: bytes) -> None:
        """통화 소리를 넣는다. 말하는 중이 아니면 버린다."""
        if self._file:
            self._file.write(pcm)
            samples = np.frombuffer(pcm, dtype="<i2", count=len(pcm) // SAMPLE_BYTES)
            if samples.size:
                # -32768의 절댓값은 int16에 담기지 않는다.
                self._current.peak = max(self._current.peak, int(samples.max()), -int(samples.min()))

    def finish(self, segment_id: str | None = None) -> None:
        """말하기를 끝낸다. id를 주면 그 구간을 말하는 중일 때만 끝낸다.

        통화가 끊겼을 때는 id 없이 부르며, 말하는 중이 아니면 아무 일도 하지 않는다.
        """
        segment = self._current
        recording = segment is not None and segment.state is State.RECORDING
        if segment_id is not None and not (recording and segment.id == segment_id):
            raise SegmentError("이미 끝난 구간입니다.")
        if not recording:
            return
        self._closing = asyncio.get_running_loop().call_later(LATE_AUDIO_TIME, self._complete_current)
        self._set(segment, State.PROCESSING)

    def cancel(self, segment_id: str) -> None:
        """구간을 버리고 녹음과 글을 지운다."""
        segment = self._get(segment_id)
        if segment is self._current:
            self._close_current()
        self._stop(segment)
        del self._segments[segment.id]
        segment.text = ""
        self._set(segment, State.CANCELLED)

    def retry(self, segment_id: str) -> None:
        """끝난 구간을 보관해 둔 녹음으로 다시 글로 바꾼다."""
        segment = self._get(segment_id)
        if not segment.can_retry:
            raise SegmentError("다시 시도할 수 있는 녹음이 없습니다.")
        segment.error = ""
        self._queue.put_nowait(segment)
        self._set(segment, State.PROCESSING)

    async def run(self) -> None:
        """구간을 하나씩 글로 바꾼다. 취소될 때까지 끝나지 않으며, 끝날 때 글이 나온 녹음을 지운다."""
        try:
            await self._work()
        finally:
            for segment in self.all():
                if segment.state is State.DONE:
                    segment.path.unlink(missing_ok=True)

    async def _work(self) -> None:
        while True:
            segment = await self._queue.get()
            if segment.state not in (State.RECORDING, State.PROCESSING):
                continue
            task = asyncio.create_task(self._process(segment))
            self._working = (segment, task)
            try:
                # wait는 구간만 취소됐을 때 예외를 내지 않으므로 다음 구간으로 넘어간다.
                await asyncio.wait({task})
            finally:
                task.cancel()
                self._working = None
            if not task.cancelled() and (error := task.exception()):
                log.error("구간 상태를 알리지 못했습니다.", exc_info=error)

    async def _process(self, segment: Segment) -> None:
        for _ in range(ATTEMPTS):
            try:
                text = await self._dictate(lambda: self._play(segment))
            except Exception as error:
                # 무엇이 잘못됐든 이 구간만 실패로 두고 다음 구간을 계속 처리한다.
                failure = str(error)
                if not isinstance(error, (typeless.DictationError, AudioOutError, TimeoutError)):
                    log.exception("받아쓰기 중 예상하지 못한 오류")
                    failure = "예상하지 못한 오류가 났습니다."
                # 말하는 도중에 실패했으면 끝까지 녹음한 뒤 처음부터 다시 들려준다.
                await segment.complete.wait()
            else:
                segment.text = text
                self._keep(segment)
                return
        if segment.text:
            # 먼저 나온 글이 있으면 그대로 둔다.
            segment.error = f"다시 변환하지 못했습니다. {failure}"
            self._keep(segment)
            return
        segment.error = failure
        self._set(segment, State.FAILED)

    def _keep(self, segment: Segment) -> None:
        asyncio.get_running_loop().call_later(KEEP_TIME, self._expire, segment)
        self._set(segment, State.DONE)

    async def _play(self, segment: Segment) -> None:
        output = self._open_output(channels=self._channels)
        try:
            await asyncio.to_thread(output.start)
            output.write(bytes(round(LEAD_SILENCE * SAMPLE_RATE) * self._channels * SAMPLE_BYTES))
            with open(segment.path, "rb") as file:
                while True:
                    # 읽기 전에 확인해야 마지막에 들어온 소리를 놓치지 않는다.
                    complete = segment.complete.is_set()
                    if pcm := file.read(64 * 1024):
                        output.write(pcm)
                    elif complete:
                        break
                    else:
                        await asyncio.sleep(POLL_INTERVAL)
            await asyncio.to_thread(output.finish)
        finally:
            # 장치가 죽었으면 2초까지 걸리므로 이벤트 루프 밖에서 닫는다.
            await asyncio.to_thread(output.abort)

    def _expire(self, segment: Segment) -> None:
        # 그사이 다시 시도하는 중이면 끝난 뒤의 타이머가 지운다.
        if segment.state is State.DONE and segment.path.exists():
            segment.path.unlink()
            self._on_change(segment)

    def _stop(self, segment: Segment) -> None:
        """처리 중이면 멈추고 녹음을 지운다."""
        if self._working and self._working[0] is segment:
            self._working[1].cancel()
        segment.path.unlink(missing_ok=True)

    def _complete_current(self) -> None:
        """녹음을 마친다. 아무 말도 없었으면 글을 기다리지 않고 바로 실패로 끝낸다."""
        segment = self._current
        self._close_current()
        if segment and segment.peak < SILENCE_PEAK:
            self._stop(segment)
            segment.error = "소리가 들리지 않았습니다."
            self._set(segment, State.FAILED)

    def _close_current(self) -> None:
        if self._closing:
            self._closing.cancel()
            self._closing = None
        if self._file:
            self._file.close()
            self._file = None
        if self._current:
            self._current.complete.set()
            self._current = None

    def _get(self, segment_id: str) -> Segment:
        try:
            return self._segments[segment_id]
        except KeyError:
            raise SegmentError("없는 구간입니다.") from None

    def _set(self, segment: Segment, state: State) -> None:
        segment.state = state
        self._on_change(segment)
