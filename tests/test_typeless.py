import asyncio
import json
import tempfile
from pathlib import Path

import pytest

from server import typeless
from server.typeless import DictationError, dictate


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    for name in ("REPLY_TIMEOUT", "BUSY_TIMEOUT", "TEXT_TIMEOUT"):
        monkeypatch.setattr(typeless, name, 0.2)
    monkeypatch.setattr(typeless, "BUSY_INTERVAL", 0.01)
    monkeypatch.setattr(typeless, "SETTLE_TIME", 0.05)
    monkeypatch.setattr(typeless, "_typeless_running", lambda: asyncio.sleep(0, True))


async def no_sound():
    pass


def run(handler, play=no_sound):
    """handler(command, send)로 답하는 가짜 Catcher에 받아쓰기를 시키고 (결과, 받은 명령)을 돌려준다."""

    async def main():
        commands = []
        closed = asyncio.Event()

        async def serve(reader, writer):
            def send(event, **values):
                values.setdefault("id", command["id"])
                writer.write(json.dumps({"event": event, **values}).encode() + b"\n")

            while line := await reader.readline():
                command = json.loads(line)
                commands.append(command["cmd"])
                if handler(command["cmd"], send) == "hang up":
                    break
            writer.close()
            closed.set()

        # macOS의 소켓 경로는 길이 제한이 있어 짧은 임시 폴더를 쓴다.
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = Path(folder) / "s"
            async with await asyncio.start_unix_server(serve, path):
                try:
                    result = await dictate(play, path)
                except DictationError as error:
                    result = error
                await asyncio.wait_for(closed.wait(), 1)
        return result, commands

    return asyncio.run(main())


def normal(command, send):
    if command == "begin":
        send("started")
    elif command == "end":
        send("stopped")
        send("text", text="안녕")
        send("text", text="안녕하세요.\n")


def test_returns_the_last_text_and_closes():
    assert run(normal) == ("안녕하세요.", ["begin", "end", "close"])


def test_plays_only_between_begin_and_end():
    order = []

    async def play():
        order.append("play")

    def handler(command, send):
        order.append(command)
        normal(command, send)

    run(handler, play)
    assert order == ["begin", "play", "end", "close"]


def test_waits_while_the_previous_segment_is_cleaned_up():
    replies = iter(["busy", "busy"])

    def handler(command, send):
        if command == "begin" and next(replies, None):
            # 다시 연결하면 앞 구간의 이벤트도 온다.
            send("idle", id="old")
            send("error", code="busy", message="바쁨")
        else:
            normal(command, send)

    assert run(handler) == ("안녕하세요.", ["begin", "begin", "begin", "end", "close"])


def test_reconnects_when_the_previous_connection_is_still_open():
    """Catcher는 앞 연결이 남아 있으면 id 없는 busy를 보내고 바로 끊는다."""
    replies = iter(["busy"])

    def handler(command, send):
        if command == "begin" and next(replies, None):
            send("error", id=None, code="busy", message="다른 클라이언트")
            return "hang up"
        return normal(command, send)

    assert run(handler) == ("안녕하세요.", ["begin", "begin", "end", "close"])


def test_connection_lost_before_begin_is_retried(monkeypatch):
    original = typeless._Connection.begin
    failures = iter([BrokenPipeError()])

    async def begin(self):
        if error := next(failures, None):
            raise error
        await original(self)

    monkeypatch.setattr(typeless._Connection, "begin", begin)

    async def main():
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            async def serve(reader, writer):
                while line := await reader.readline():
                    command = json.loads(line)

                    def send(event, **values):
                        writer.write(json.dumps({"event": event, "id": command["id"], **values}).encode() + b"\n")

                    normal(command["cmd"], send)
                writer.close()

            path = Path(folder) / "s"
            async with await asyncio.start_unix_server(serve, path):
                return await dictate(no_sound, path)

    assert asyncio.run(main()) == "안녕하세요."


def test_typeless_that_is_not_running_is_reported_at_once(monkeypatch):
    monkeypatch.setattr(typeless, "_typeless_running", lambda: asyncio.sleep(0, False))
    with pytest.raises(DictationError, match="Typeless가 실행 중이"):
        asyncio.run(dictate(no_sound))


def test_gives_up_when_always_busy():
    result, commands = run(lambda command, send: send("error", code="busy", message="바쁨"))
    assert str(result) == "바쁨"
    assert set(commands) == {"begin"}


def test_other_errors_are_not_retried():
    result, commands = run(lambda command, send: send("error", code="accessibility_missing", message="권한 없음"))
    assert str(result) == "권한 없음"
    assert commands == ["begin"]


def test_no_text_is_a_failure_and_never_closes_normally():
    """close 대신 연결을 끊어야 Catcher가 늦게 온 글을 버린다."""

    def handler(command, send):
        send({"begin": "started", "end": "stopped"}[command])
        if command == "begin":
            send("focus_lost")

    result, commands = run(handler)
    assert "글이 오지 않았습니다" in str(result) and "커서" in str(result)
    assert commands == ["begin", "end"]


def test_typing_during_dictation_does_not_replace_the_real_text(monkeypatch):
    """누가 입력창에 글자를 쳐도, 늦게 오는 진짜 글을 끝까지 기다린다."""

    def handler(command, send):
        if command == "begin":
            send("started")
            send("text", text="ㅋ")
        elif command == "end":
            send("stopped")
            delay = typeless.SETTLE_TIME * 2
            asyncio.get_running_loop().call_later(delay, lambda: send("text", id=ids[0], text="ㅋ안녕"))

    ids = []
    original = typeless._Connection.begin

    async def begin(self):
        ids.append(self._id)
        await original(self)

    monkeypatch.setattr(typeless._Connection, "begin", begin)
    assert run(handler)[0] == "ㅋ안녕"


def test_text_of_another_segment_is_ignored():
    def handler(command, send):
        send({"begin": "started", "end": "stopped"}[command])
        send("text", text="남의 글", id="old")

    result, _ = run(handler)
    assert isinstance(result, DictationError)


def test_lost_or_silent_catcher_is_reported():
    assert "끊겼" in str(run(lambda command, send: "hang up")[0])
    assert "응답하지" in str(run(lambda command, send: None)[0])


def test_missing_catcher_is_reported(tmp_path):
    with pytest.raises(DictationError, match="실행 중이 아닙니다"):
        asyncio.run(dictate(no_sound, tmp_path / "s"))


def test_playback_failure_disconnects_without_end():
    class Broken(Exception):
        pass

    async def play():
        raise Broken

    commands = []

    def handler(command, send):
        commands.append(command)
        normal(command, send)

    with pytest.raises(Broken):
        run(handler, play)
    assert commands == ["begin"]
