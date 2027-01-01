import asyncio
import threading

import numpy as np
import pytest

from server import segments as module
from server.audio_out import AudioOutError
from server.segments import SegmentError, Segments, State
from server.typeless import DictationError


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(module, "LATE_AUDIO_TIME", 0.03)
    monkeypatch.setattr(module, "POLL_INTERVAL", 0.001)
    monkeypatch.setattr(module, "KEEP_TIME", 0.05)


class Output:
    """들려준 소리를 기록하는 가짜 출력 장치."""

    def __init__(self, **options):
        self.data = b""
        self.finished = False
        self.closed = False

    def start(self):
        pass

    def write(self, pcm):
        self.data += pcm

    def finish(self):
        self.finished = True

    def abort(self):
        # 2초까지 걸릴 수 있으므로 이벤트 루프에서 부르면 안 된다.
        assert threading.current_thread() is not threading.main_thread()
        self.closed = True


class Rig:
    def __init__(self, folder):
        self.folder = folder / "segments"
        self.outputs = []
        self.changes = []
        self.failures = 0
        self.hold = None
        self.segments = Segments(
            self.folder,
            on_change=lambda segment: self.changes.append((segment.id, segment.state)),
            dictate=self.dictate,
            open_output=self.open_output,
        )

    def open_output(self, **options):
        self.outputs.append(Output(**options))
        return self.outputs[-1]

    async def dictate(self, play):
        """들려준 소리를 그대로 글로 바꾸는 가짜 Typeless."""
        await play()
        if self.hold:
            await self.hold.wait()
        if self.failures:
            self.failures -= 1
            raise DictationError("글이 오지 않음")
        return self.outputs[-1].data.lstrip(b"\0").decode()

    def files(self):
        return list(self.folder.iterdir())


def scenario(tmp_path, steps):
    async def main():
        rig = Rig(tmp_path)
        worker = asyncio.create_task(rig.segments.run())
        try:
            async with asyncio.timeout(5):
                await steps(rig)
            assert not worker.done()
        finally:
            worker.cancel()

    asyncio.run(main())


async def until(segment, *states):
    while segment.state not in states:
        await asyncio.sleep(0.001)


def test_three_segments_come_out_in_order(tmp_path):
    async def steps(rig):
        made = []
        for text in (b"one", b"two", b"three"):
            segment = rig.segments.start()
            rig.segments.feed(text)
            rig.segments.finish()
            made.append(segment)
        await until(made[-1], State.DONE)
        assert [segment.text for segment in made] == ["one", "two", "three"]
        done = [change[0] for change in rig.changes if change[1] is State.DONE]
        assert done == [segment.id for segment in made]
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == []
        assert not any(segment.can_retry for segment in made)

    scenario(tmp_path, steps)


def test_sound_is_played_while_still_talking(tmp_path):
    async def steps(rig):
        segment = rig.segments.start()
        rig.segments.feed(b"live")
        while not (rig.outputs and rig.outputs[0].data.endswith(b"live")):
            await asyncio.sleep(0.001)
        assert segment.state is State.RECORDING
        assert not rig.outputs[0].finished
        assert rig.outputs[0].data[:-4] == bytes(len(rig.outputs[0].data) - 4)
        assert len(rig.outputs[0].data) - 4 == 48000 * 4 // 2

    scenario(tmp_path, steps)


def test_late_sound_is_kept_but_sound_outside_is_not(tmp_path):
    async def steps(rig):
        rig.segments.feed(b"before")
        segment = rig.segments.start()
        rig.segments.feed(b"a")
        rig.segments.finish()
        rig.segments.feed(b"late")
        await until(segment, State.DONE)
        rig.segments.feed(b"after")
        assert segment.text == "alate"

    scenario(tmp_path, steps)


def test_recording_is_private(tmp_path):
    async def steps(rig):
        segment = rig.segments.start()
        assert segment.path.stat().st_mode & 0o777 == 0o600
        assert rig.folder.stat().st_mode & 0o777 == 0o700

    scenario(tmp_path, steps)


def test_one_failure_is_retried_from_the_recording(tmp_path):
    async def steps(rig):
        rig.failures = 1
        segment = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        await until(segment, State.DONE, State.FAILED)
        assert (segment.state, segment.text) == (State.DONE, "hello")
        assert len(rig.outputs) == 2

    scenario(tmp_path, steps)


def test_failed_segment_keeps_its_recording_for_a_retry(tmp_path):
    async def steps(rig):
        rig.failures = 2
        failed = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        following = rig.segments.start()
        rig.segments.feed(b"next")
        rig.segments.finish()
        await until(following, State.DONE)
        assert (failed.state, failed.error) == (State.FAILED, "글이 오지 않음")
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == [failed.path]
        rig.segments.retry(failed.id)
        await until(failed, State.DONE)
        assert (failed.text, failed.error) == ("hello", "")
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == []

    scenario(tmp_path, steps)


def test_failure_while_talking_waits_for_the_whole_recording(tmp_path):
    async def steps(rig):
        original = rig.dictate
        calls = 0

        async def refuse_first(play):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise DictationError("Catcher가 실행 중이 아닙니다.")
            return await original(play)

        rig.segments._dictate = refuse_first
        segment = rig.segments.start()
        rig.segments.feed(b"first ")
        await asyncio.sleep(0.02)
        assert (calls, segment.state) == (1, State.RECORDING)
        rig.segments.feed(b"second")
        rig.segments.finish()
        await until(segment, State.DONE)
        assert segment.text == "first second"

    scenario(tmp_path, steps)


@pytest.mark.parametrize("error", [AudioOutError("장치 오류"), ZeroDivisionError("버그")])
def test_broken_output_fails_only_that_segment(tmp_path, error):
    async def steps(rig):
        opened = 0
        original = rig.open_output

        def open_output(**options):
            nonlocal opened
            opened += 1
            if opened <= module.ATTEMPTS:
                raise error
            return original(**options)

        rig.segments._open_output = open_output
        broken = rig.segments.start()
        rig.segments.feed(b"broken")
        rig.segments.finish()
        following = rig.segments.start()
        rig.segments.feed(b"next")
        rig.segments.finish()
        await until(following, State.DONE)
        assert broken.state is State.FAILED and broken.error
        assert following.text == "next"
        rig.segments.retry(broken.id)
        await until(broken, State.DONE)
        assert broken.text == "broken"

    scenario(tmp_path, steps)


def test_broken_listener_does_not_stop_the_queue(tmp_path):
    async def steps(rig):
        def broken(segment):
            if segment.state is State.DONE:
                raise ZeroDivisionError

        rig.segments._on_change = broken
        for text in (b"one", b"two"):
            segment = rig.segments.start()
            rig.segments.feed(text)
            rig.segments.finish()
        await until(segment, State.DONE)
        assert segment.text == "two"

    scenario(tmp_path, steps)


def test_old_delayed_close_does_not_cut_a_new_segment(tmp_path):
    async def steps(rig):
        rig.segments.start()
        rig.segments.finish()
        segment = rig.segments.start()
        rig.segments.feed(b"aa")
        await asyncio.sleep(module.LATE_AUDIO_TIME * 2)
        rig.segments.feed(b"bb")
        rig.segments.finish()
        await until(segment, State.DONE)
        assert segment.text == "aabb"

    scenario(tmp_path, steps)


def test_cancel_while_talking_stops_and_deletes(tmp_path):
    async def steps(rig):
        segment = rig.segments.start()
        rig.segments.feed(b"secret")
        while not rig.outputs:
            await asyncio.sleep(0.001)
        rig.segments.cancel(segment.id)
        rig.segments.feed(b"more")
        assert rig.files() == []
        assert segment.complete.is_set() and rig.segments._file is None
        following = rig.segments.start()
        rig.segments.feed(b"ok")
        rig.segments.finish()
        await until(following, State.DONE)
        assert rig.outputs[0].closed and not rig.outputs[0].finished
        assert (segment.state, segment.text, following.text) == (State.CANCELLED, "", "ok")

    scenario(tmp_path, steps)


def test_cancel_in_the_queue_never_plays(tmp_path):
    async def steps(rig):
        rig.hold = asyncio.Event()
        first = rig.segments.start()
        rig.segments.feed(b"first")
        rig.segments.finish()
        waiting = rig.segments.start()
        rig.segments.feed(b"waiting")
        rig.segments.finish()
        last = rig.segments.start()
        rig.segments.feed(b"last")
        rig.segments.finish()
        rig.segments.cancel(waiting.id)
        rig.hold.set()
        await until(last, State.DONE)
        assert (first.text, last.text) == ("first", "last")
        assert len(rig.outputs) == 2

    scenario(tmp_path, steps)


def test_cancel_discards_a_failed_recording(tmp_path):
    async def steps(rig):
        rig.failures = 2
        segment = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        await until(segment, State.FAILED)
        rig.segments.cancel(segment.id)
        assert rig.files() == []

    scenario(tmp_path, steps)


def test_silent_segment_fails_at_once(tmp_path):
    async def steps(rig):
        rig.hold = asyncio.Event()
        silent = rig.segments.start()
        rig.segments.feed(np.full(1000, module.SILENCE_PEAK - 1, "<i2").tobytes())
        rig.segments.finish()
        await until(silent, State.FAILED)
        assert "들리지" in silent.error and not silent.can_retry
        assert rig.files() == []
        rig.hold.set()
        loud = rig.segments.start()
        rig.segments.feed(np.array([0, -32768], "<i2").tobytes())
        assert loud.peak == 32768
        rig.segments.cancel(loud.id)
        following = rig.segments.start()
        rig.segments.feed(b"ok")
        rig.segments.finish()
        await until(following, State.DONE)
        assert following.text == "ok"

    scenario(tmp_path, steps)


def test_wrong_text_can_be_converted_again_or_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "KEEP_TIME", 60)

    async def steps(rig):
        segment = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        await until(segment, State.DONE)
        segment.text = "k"
        rig.segments.retry(segment.id)
        await until(segment, State.DONE)
        assert segment.text == "hello"
        rig.segments.cancel(segment.id)
        assert (rig.files(), rig.segments.all(), segment.text) == ([], [], "")

    scenario(tmp_path, steps)


def test_failed_reconversion_keeps_the_old_text(tmp_path):
    async def steps(rig):
        segment = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        await until(segment, State.DONE)
        rig.failures = 2
        rig.segments.retry(segment.id)
        await until(segment, State.DONE)
        assert segment.text == "hello" and "다시 변환하지 못했습니다" in segment.error
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == []

    scenario(tmp_path, steps)


def test_keep_timer_does_not_delete_a_recording_being_converted_again(tmp_path):
    async def steps(rig):
        segment = rig.segments.start()
        rig.segments.feed(b"hello")
        rig.segments.finish()
        await until(segment, State.DONE)
        rig.hold = asyncio.Event()
        rig.segments.retry(segment.id)
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == [segment.path]
        # 첫 타이머가 지난 뒤 실패해도 새 타이머가 녹음을 지워야 한다.
        rig.failures = 2
        rig.hold.set()
        await until(segment, State.DONE)
        assert segment.text == "hello" and segment.error
        assert rig.files() == [segment.path]
        await asyncio.sleep(module.KEEP_TIME * 2)
        assert rig.files() == []

    scenario(tmp_path, steps)


def test_restore_skips_files_it_cannot_convert(tmp_path):
    async def steps(rig):
        rig.folder.mkdir()
        (rig.folder / "folder.pcm").mkdir()
        (rig.folder / "broken.pcm").symlink_to(rig.folder / "missing")
        (rig.folder / "empty.pcm").touch()
        (rig.folder / "good.pcm").write_bytes(b"good")
        rig.segments.restore()
        assert [segment.id for segment in rig.segments.all()] == ["good"]
        assert not (rig.folder / "empty.pcm").exists()

    scenario(tmp_path, steps)


def test_restart_keeps_only_unconverted_recordings(tmp_path):
    async def before(rig):
        done = rig.segments.start()
        rig.segments.feed(b"done")
        rig.segments.finish()
        await until(done, State.DONE)
        rig.segments.start()
        rig.segments.feed(b"cut off")

    async def after(rig):
        rig.segments.restore()
        [segment] = rig.segments.all()
        assert segment.state is State.FAILED and segment.can_retry and "멈췄" in segment.error
        rig.segments.retry(segment.id)
        await until(segment, State.DONE)
        assert segment.text == "cut off"

    scenario(tmp_path, before)
    scenario(tmp_path, after)


def test_requests_in_the_wrong_state_are_refused(tmp_path):
    async def steps(rig):
        rig.segments.finish()
        segment = rig.segments.start()
        with pytest.raises(SegmentError, match="이미 말하는 중"):
            rig.segments.start()
        with pytest.raises(SegmentError, match="녹음이 없습니다"):
            rig.segments.retry(segment.id)
        rig.segments.feed(b"hello")
        rig.segments.finish()
        rig.segments.finish()
        await until(segment, State.DONE)
        await asyncio.sleep(module.KEEP_TIME * 2)
        with pytest.raises(SegmentError, match="녹음이 없습니다"):
            rig.segments.retry(segment.id)
        with pytest.raises(SegmentError, match="없는"):
            rig.segments.cancel("x")

    scenario(tmp_path, steps)
