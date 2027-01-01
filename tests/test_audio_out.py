import threading
import time
import wave

import numpy as np
import pytest

from server import audio_out
from server.audio_out import AudioOut, AudioOutError

DEVICES = [
    {"name": "가짜 마이크", "max_output_channels": 0},
    {"name": "가짜 스피커", "max_output_channels": 2},
    {"name": audio_out.DEFAULT_DEVICE, "max_output_channels": 2},
]


class FakeStream:
    """장치 대신 테스트가 직접 콜백을 불러 소리를 꺼내는 스트림."""

    def __init__(self, **options):
        self.options = options
        self.closed = False

    def start(self):
        pass

    def close(self):
        self.closed = True

    def pull(self, frames):
        outdata = bytearray(b"\xff" * (frames * 4))
        try:
            self.options["callback"](memoryview(outdata), frames, None, None)
        except FakeSd.CallbackStop:
            self.options["finished_callback"]()
        return bytes(outdata)


class FakeSd:
    class CallbackStop(Exception):
        pass

    class PortAudioError(Exception):
        pass

    def __init__(self, devices):
        self.devices = devices
        self.streams = []

    def query_devices(self):
        return self.devices

    def RawOutputStream(self, **options):
        self.streams.append(FakeStream(**options))
        return self.streams[-1]


@pytest.fixture
def fake_sd(monkeypatch):
    fake = FakeSd(DEVICES)
    monkeypatch.setattr(audio_out, "sd", fake)
    return fake


def started(fake_sd, **options):
    out = AudioOut(**options)
    out.start()
    return out, fake_sd.streams[-1]


def pcm(*values):
    return np.array(values, dtype="<i2").tobytes()


def finish_in_thread(out, **options):
    """finish()를 다른 스레드에서 부르고, 재생 종료 상태로 들어갈 때까지 기다린다."""
    errors = []

    def run():
        try:
            out.finish(**options)
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    while True:
        try:
            out.write(b"")
        except RuntimeError:
            return thread, errors
        time.sleep(0.001)


def test_opens_the_named_device_as_48khz_stereo(fake_sd):
    _, stream = started(fake_sd)
    assert stream.options["device"] == 2
    assert stream.options["samplerate"] == 48000
    assert stream.options["channels"] == 2
    assert stream.options["dtype"] == "int16"


@pytest.mark.parametrize("name", ["없는 장치", "BlackHole", "가짜 마이크"])
def test_missing_device_never_falls_back(fake_sd, name):
    out = AudioOut(name)
    with pytest.raises(AudioOutError, match="가짜 스피커, BlackHole 2ch"):
        out.start()
    assert fake_sd.streams == []
    with pytest.raises(RuntimeError):
        out.write(b"")


def test_byte_order_is_kept_over_odd_chunks(fake_sd):
    out, stream = started(fake_sd)
    data = pcm(*range(1000, 1040))
    played = b""
    for start in range(0, len(data), 7):
        out.write(data[start : start + 7])
        available = min(start + 7, len(data)) - len(played)
        played += stream.pull(available // 4)
    assert played == data


def test_mono_is_copied_to_both_channels(fake_sd):
    out, stream = started(fake_sd, channels=1)
    out.write(pcm(1, -2, 3))
    assert stream.pull(3) == pcm(1, 1, -2, -2, 3, 3)


def test_underrun_plays_silence_and_recovers(fake_sd):
    out, stream = started(fake_sd)
    assert stream.pull(2) == bytes(8)
    out.write(pcm(1, 2))
    assert stream.pull(3) == pcm(1, 2, 0, 0, 0, 0)
    out.write(pcm(3, 4))
    assert stream.pull(1) == pcm(3, 4)


def test_finish_plays_the_buffer_and_tail_then_closes(fake_sd):
    out, stream = started(fake_sd, sample_rate=1000)
    out.write(pcm(*range(1, 11)))
    thread, errors = finish_in_thread(out, silence_tail=0.01)
    assert stream.pull(5) == pcm(*range(1, 11))
    assert stream.pull(9) == bytes(36)
    time.sleep(0.02)
    assert thread.is_alive()
    assert stream.pull(1) == bytes(4)
    thread.join(2)
    assert not thread.is_alive()
    assert stream.closed
    assert errors == []


def test_finish_gives_up_when_the_device_is_dead(fake_sd):
    out, stream = started(fake_sd)
    out.write(pcm(1, 2))
    with pytest.raises(TimeoutError):
        out.finish(timeout=0.01)
    assert stream.closed


def test_finish_does_not_hang_when_close_hangs(fake_sd, monkeypatch):
    monkeypatch.setattr(audio_out, "CLOSE_TIMEOUT", 0.01)
    out, stream = started(fake_sd)
    release = threading.Event()
    stream.close = release.wait
    with pytest.raises(TimeoutError):
        out.finish(timeout=0.01)
    release.set()


def test_finish_reports_a_device_that_stopped_early(fake_sd):
    out, stream = started(fake_sd)
    out.write(pcm(1, 2))
    stream.options["finished_callback"]()
    with pytest.raises(AudioOutError):
        out.finish()
    assert stream.closed


def test_abort_drops_the_buffer_and_closes(fake_sd):
    out, stream = started(fake_sd)
    out.write(pcm(1, 2, 3, 4))
    out.abort()
    assert stream.closed
    assert stream.pull(2) == bytes(8)
    out.abort()


def test_abort_while_opening_closes_the_stream(fake_sd, monkeypatch):
    out = AudioOut()
    open_stream = fake_sd.RawOutputStream

    def open_and_abort(**options):
        stream = open_stream(**options)
        out.abort()
        return stream

    monkeypatch.setattr(fake_sd, "RawOutputStream", open_and_abort)
    with pytest.raises(AudioOutError, match="취소"):
        out.start()
    assert fake_sd.streams[-1].closed


def test_device_that_cannot_be_opened_is_an_audio_error(fake_sd, monkeypatch):
    def refuse(**options):
        raise fake_sd.PortAudioError("장치 오류")

    monkeypatch.setattr(fake_sd, "RawOutputStream", refuse)
    with pytest.raises(AudioOutError, match="장치 오류"):
        AudioOut().start()


def test_close_does_not_block_the_callback(fake_sd):
    """실제 장치의 close()는 실행 중인 콜백을 기다리므로, 잠금을 쥔 채 닫으면 멈춘다."""
    out, stream = started(fake_sd)

    def close():
        stream.pull(1)
        stream.closed = True

    stream.close = close
    out.abort()
    assert stream.closed


def test_abort_releases_a_waiting_finish(fake_sd):
    out, _ = started(fake_sd)
    out.write(pcm(1, 2))
    thread, errors = finish_in_thread(out, timeout=30)
    out.abort()
    thread.join(2)
    assert not thread.is_alive()
    assert errors == []


def test_write_outside_playback_raises(fake_sd):
    out = AudioOut()
    with pytest.raises(RuntimeError):
        out.write(b"\0\0")

    aborted, _ = started(fake_sd)
    aborted.abort()
    with pytest.raises(RuntimeError):
        aborted.write(b"\0\0")

    finished, stream = started(fake_sd)
    thread, _ = finish_in_thread(finished, silence_tail=0)
    stream.pull(1)
    thread.join(2)
    with pytest.raises(RuntimeError):
        finished.write(b"\0\0")


def test_writes_from_several_threads_lose_nothing(fake_sd):
    out, stream = started(fake_sd)
    writers = [
        threading.Thread(target=lambda value=value: [out.write(pcm(value, value)) for _ in range(500)])
        for value in (1, 2, 3, 4)
    ]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    played = np.frombuffer(stream.pull(2000), dtype="<i2")
    assert [int((played == value).sum()) for value in (1, 2, 3, 4)] == [1000] * 4


def tone(frequency, rate, seconds=1.0):
    return np.sin(2 * np.pi * frequency * np.arange(round(rate * seconds)) / rate)[:, None]


@pytest.mark.parametrize("rate", [8000, 16000, 44100, 96000])
def test_resample_keeps_duration_and_tone(rate):
    result = audio_out.resample(tone(440, rate), rate, 48000)
    assert result.shape == (48000, 1)
    assert np.abs(result - tone(440, 48000)).max() < 1e-6


def test_resample_of_nothing_is_nothing():
    assert audio_out.resample(np.zeros((0, 2)), 44100, 48000).shape == (0, 2)


def save_wav(path, samples, rate, width=2):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(samples.shape[1])
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(samples.astype(f"<i{width}").tobytes())
    return str(path)


def test_phone_quality_keeps_only_the_voice_band(tmp_path):
    source = 8000 * (tone(100, 44100) + tone(1000, 44100) + tone(6000, 44100))
    data, channels = audio_out.load_wav(save_wav(tmp_path / "a.wav", source, 44100), phone_quality=True)
    spectrum = np.abs(np.fft.rfft(np.frombuffer(data, dtype="<i2"))) / 24000
    assert channels == 1
    assert len(data) == 48000 * 2
    assert spectrum[1000] == pytest.approx(8000, rel=0.01)
    assert max(spectrum[100], spectrum[6000]) < 10


def test_load_wav_keeps_48khz_samples_as_they_are(tmp_path):
    source = np.array([[1, -2], [32767, -32768]])
    data, channels = audio_out.load_wav(save_wav(tmp_path / "a.wav", source, 48000))
    assert (data, channels) == (pcm(1, -2, 32767, -32768), 2)


def test_cli_reports_bad_files_without_playing(fake_sd, tmp_path, capsys):
    wide = save_wav(tmp_path / "wide.wav", np.zeros((4, 1)), 48000, width=4)
    assert audio_out.main([wide]) == 1
    assert audio_out.main([str(tmp_path / "missing.wav")]) == 1
    assert capsys.readouterr().err.count("오류:") == 2
    assert fake_sd.streams == []


def test_cli_lists_output_devices_only(fake_sd, capsys):
    assert audio_out.main(["--list"]) == 0
    assert capsys.readouterr().out.splitlines() == ["가짜 스피커", "BlackHole 2ch"]
