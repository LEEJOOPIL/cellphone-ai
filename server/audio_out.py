"""통화 소리를 가상 마이크(BlackHole)로 재생한다.

입력은 16비트 리틀 엔디언 PCM이며, 조각의 크기와 도착 간격은 일정하지 않아도 된다.
"""

import argparse
import sys
import threading
import wave

import numpy as np
import sounddevice as sd

DEFAULT_DEVICE = "BlackHole 2ch"
SAMPLE_RATE = 48000
OUTPUT_CHANNELS = 2
SAMPLE_BYTES = 2
SILENCE_TAIL = 0.3
# finish()가 남은 재생 시간에 더해 기다리는 여유(초)
FINISH_MARGIN = 3.0
# 스트림을 닫을 때 기다리는 최대 시간(초)
CLOSE_TIMEOUT = 2.0

PHONE_RATE = 8000
PHONE_BAND = (300, 3400)


class AudioOutError(RuntimeError):
    """출력 장치를 쓸 수 없거나 재생이 중간에 끊겼다."""


def output_devices() -> list[tuple[int, str]]:
    return [
        (index, device["name"])
        for index, device in enumerate(sd.query_devices())
        if device["max_output_channels"] > 0
    ]


def find_output_device(name: str) -> int:
    """이름이 정확히 같은 출력 장치의 번호를 돌려준다.

    없으면 예외를 낸다. 기본 출력으로 대신 재생하면 통화가 스피커로 새어 나가므로
    절대 대체하지 않는다.
    """
    devices = output_devices()
    for index, device_name in devices:
        if device_name == name:
            return index
    available = ", ".join(device_name for _, device_name in devices) or "없음"
    raise AudioOutError(f"출력 장치 '{name}'을(를) 찾을 수 없습니다. 사용 가능한 출력 장치: {available}")


class AudioOut:
    """한 구간의 소리를 재생한다. 한 번 닫은 객체는 다시 쓰지 않는다.

    channels는 write()에 넣는 소리의 채널 수(1 또는 2)이며, 출력은 항상 스테레오다.
    """

    def __init__(
        self,
        device_name: str = DEFAULT_DEVICE,
        sample_rate: int = SAMPLE_RATE,
        channels: int = 2,
    ):
        if channels not in (1, 2):
            raise ValueError("channels는 1 또는 2여야 합니다.")
        self._device_name = device_name
        self._sample_rate = sample_rate
        self._channels = channels
        self._frame_bytes = channels * SAMPLE_BYTES
        self._lock = threading.Lock()
        self._buffer = bytearray()
        # new -> running -> finishing -> closed
        self._state = "new"
        self._tail_frames = 0
        self._drained = False
        self._ended = threading.Event()
        self._stream = None

    def start(self) -> None:
        with self._lock:
            if self._state != "new":
                raise RuntimeError("start()는 한 번만 부를 수 있습니다.")
            self._state = "running"
        try:
            stream = sd.RawOutputStream(
                device=find_output_device(self._device_name),
                samplerate=self._sample_rate,
                channels=OUTPUT_CHANNELS,
                dtype="int16",
                callback=self._callback,
                finished_callback=self._ended.set,
            )
            with self._lock:
                # 여는 동안 abort()가 불렸으면 여기서 닫아야 한다.
                aborted = self._state != "running"
                if not aborted:
                    self._stream = stream
            if aborted:
                stream.close()
                raise AudioOutError("재생을 시작하는 동안 취소됐습니다.")
            stream.start()
        except BaseException as error:
            self.abort()
            if isinstance(error, sd.PortAudioError):
                raise AudioOutError(f"출력 장치를 열 수 없습니다: {error}") from error
            raise

    def write(self, pcm: bytes) -> None:
        """소리를 버퍼에 넣고 바로 돌아온다."""
        with self._lock:
            if self._state != "running":
                raise RuntimeError("재생 중이 아니어서 소리를 쓸 수 없습니다.")
            self._buffer += pcm

    def finish(self, silence_tail: float = SILENCE_TAIL, timeout: float | None = None) -> None:
        """남은 소리와 끝 무음을 모두 재생한 뒤 닫는다.

        timeout(초)을 주지 않으면 남은 재생 시간에 여유를 더해 정한다. 그 안에 끝나지
        않으면 닫고 TimeoutError를, 장치가 먼저 멈추면 AudioOutError를 낸다.
        """
        with self._lock:
            if self._state == "new":
                raise RuntimeError("start()를 먼저 불러야 합니다.")
            if self._state != "running":
                return
            self._state = "finishing"
            self._tail_frames = round(silence_tail * self._sample_rate)
            frames = len(self._buffer) // self._frame_bytes + self._tail_frames
        if timeout is None:
            timeout = frames / self._sample_rate + FINISH_MARGIN

        ended = self._ended.wait(timeout)
        with self._lock:
            aborted = self._state == "closed"
            drained = self._drained
        self.abort()
        if aborted:
            return
        if not ended:
            raise TimeoutError("출력 장치가 응답하지 않아 재생을 끝내지 못했습니다.")
        if not drained:
            raise AudioOutError("소리를 다 재생하기 전에 출력 장치가 멈췄습니다.")

    def abort(self) -> None:
        """남은 소리를 버리고 바로 닫는다. 여러 번 불러도 된다."""
        with self._lock:
            self._state = "closed"
            self._buffer.clear()
            stream, self._stream = self._stream, None
        self._ended.set()
        if stream is not None:
            # 장치가 죽으면 close()가 돌아오지 않을 수 있어 따로 돌리고 정해진 시간만 기다린다.
            closer = threading.Thread(target=stream.close, daemon=True)
            closer.start()
            closer.join(CLOSE_TIMEOUT)

    def _callback(self, outdata, frames, _time, _status) -> None:
        with self._lock:
            count = min(frames, len(self._buffer) // self._frame_bytes)
            size = count * self._frame_bytes
            data = bytes(self._buffer[:size])
            del self._buffer[:size]
            if self._state == "finishing":
                self._tail_frames -= frames - count
                # 프레임 하나가 안 되는 나머지 바이트는 재생할 수 없으므로 버린다.
                empty = len(self._buffer) < self._frame_bytes
                self._drained = empty and self._tail_frames <= 0
            stop = self._drained or self._state == "closed"
        if self._channels == 1:
            data = np.repeat(np.frombuffer(data, dtype="<i2"), OUTPUT_CHANNELS).tobytes()
        # 소리가 모자라면 나머지는 무음으로 채운다.
        outdata[: len(data)] = data
        outdata[len(data) :] = bytes(len(outdata) - len(data))
        if stop:
            raise sd.CallbackStop


def resample(
    samples: np.ndarray, source_rate: int, target_rate: int, band: tuple[int, int] | None = None
) -> np.ndarray:
    """(프레임, 채널) 배열의 샘플레이트를 FFT로 바꾼다. band를 주면 그 대역(Hz)만 남긴다."""
    length = len(samples)
    target_length = round(length * target_rate / source_rate)
    if length == 0 or target_length == 0:
        return np.zeros((target_length, samples.shape[1]))
    spectrum = np.fft.rfft(samples, axis=0)
    if band is not None:
        frequencies = np.fft.rfftfreq(length, 1 / source_rate)
        spectrum[(frequencies < band[0]) | (frequencies > band[1])] = 0
    return np.fft.irfft(spectrum, target_length, axis=0) * (target_length / length)


def load_wav(path: str, phone_quality: bool = False) -> tuple[bytes, int]:
    """16비트 WAV를 읽어 48kHz PCM과 채널 수로 돌려준다."""
    with wave.open(path, "rb") as wav:
        channels = wav.getnchannels()
        rate = wav.getframerate()
        if wav.getsampwidth() != SAMPLE_BYTES or channels not in (1, 2):
            raise ValueError("16비트, 1~2채널 WAV 파일만 재생할 수 있습니다.")
        data = wav.readframes(wav.getnframes())
    samples = np.frombuffer(data, dtype="<i2").reshape(-1, channels).astype(float)
    if phone_quality:
        samples = resample(samples, rate, PHONE_RATE, band=PHONE_BAND)
        rate = PHONE_RATE
    if rate != SAMPLE_RATE:
        samples = resample(samples, rate, SAMPLE_RATE)
    return np.clip(np.rint(samples), -32768, 32767).astype("<i2").tobytes(), channels


def play_wav(path: str, device_name: str, phone_quality: bool) -> None:
    pcm, channels = load_wav(path, phone_quality)
    out = AudioOut(device_name, channels=channels)
    out.start()
    try:
        out.write(pcm)
        out.finish()
    finally:
        out.abort()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m server.audio_out", description="WAV 파일을 가상 마이크로 재생합니다."
    )
    parser.add_argument("file", nargs="?", metavar="FILE.wav", help="재생할 16비트 WAV 파일")
    parser.add_argument("--device", default=DEFAULT_DEVICE, help="출력 장치 이름 (기본값: %(default)s)")
    parser.add_argument("--phone-quality", action="store_true", help="전화 음질(약 300~3400Hz)로 낮춰 재생")
    parser.add_argument("--list", action="store_true", help="출력 장치 목록 보기")
    args = parser.parse_args(argv)

    if args.list:
        for _, name in output_devices():
            print(name)
        return 0
    if args.file is None:
        parser.error("재생할 WAV 파일을 지정하세요.")
    try:
        play_wav(args.file, args.device, args.phone_quality)
    except KeyboardInterrupt:
        return 130
    except (AudioOutError, TimeoutError, ValueError, OSError, EOFError, wave.Error, sd.PortAudioError) as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
