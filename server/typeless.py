"""Catcher를 통해 Typeless로 받아쓰고 정리된 글을 돌려받는다.

받아쓰기 한 번마다 새로 연결한다. 도중에 연결을 끊으면 Catcher가 받아쓰기를 멈추고 늦게 들어오는
글까지 버리므로, 취소와 실패는 모두 연결을 끊는 것으로 처리한다.
"""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

SOCKET_PATH = Path.home() / "Library/Application Support/CellphoneAI/catcher.sock"

# 명령의 답을 기다리는 시간(초). begin은 포커스를 확인하느라 2초까지 걸린다.
REPLY_TIMEOUT = 5.0
# 앞 구간을 정리하는 동안(busy) 다시 시도하는 시간과 간격(초)
BUSY_TIMEOUT = 20.0
BUSY_INTERVAL = 0.5
# 받아쓰기를 멈춘 뒤 글을 기다리는 시간(초)
TEXT_TIMEOUT = 20.0
# 글이 이만큼 바뀌지 않으면 완성으로 본다(초)
SETTLE_TIME = 1.0


class DictationError(RuntimeError):
    """받아쓰기를 시작하지 못했거나 글을 받지 못했다."""


class _Busy(DictationError):
    """Catcher가 앞 구간이나 앞 연결을 아직 정리하는 중이다."""


class _Connection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._reader = reader
        self._writer = writer
        self._id = uuid.uuid4().hex
        self._text = ""
        self._focus_lost = False

    async def begin(self) -> None:
        reply = await self._command("begin", "started")
        if reply["event"] == "error":
            raise (_Busy if reply["code"] == "busy" else DictationError)(reply["message"])

    async def end(self) -> str:
        reply = await self._command("end", "stopped")
        if reply["event"] == "error":
            raise DictationError(reply["message"])
        # 받아쓰는 동안 누가 친 글자를 결과로 여기지 않도록, 멈춘 뒤에 바뀐 글만 받는다.
        self._text = ""
        try:
            while True:
                await self._next(SETTLE_TIME if self._text else TEXT_TIMEOUT)
        except TimeoutError:
            pass
        text = self._text.strip()
        if not text:
            reason = " 입력창이 커서를 놓쳤습니다." if self._focus_lost else ""
            raise DictationError(f"Typeless에서 글이 오지 않았습니다.{reason}")
        self._send("close")
        await self._writer.drain()
        return text

    async def _command(self, command: str, success: str) -> dict:
        self._send(command)
        try:
            async with asyncio.timeout(REPLY_TIMEOUT):
                while True:
                    event = await self._next(None)
                    if event["event"] in (success, "error"):
                        return event
        except TimeoutError:
            raise DictationError("Catcher가 응답하지 않습니다.") from None

    def _send(self, command: str) -> None:
        self._writer.write(json.dumps({"cmd": command, "id": self._id}).encode() + b"\n")

    async def _next(self, timeout: float | None) -> dict:
        async with asyncio.timeout(timeout):
            line = await self._reader.readline()
        if not line.endswith(b"\n"):
            raise DictationError("Catcher와 연결이 끊겼습니다.")
        event = json.loads(line)
        # 다시 연결하면 앞 구간의 이벤트가 섞여 올 수 있다.
        if event.get("id") == self._id:
            if event["event"] == "text":
                self._text = event["text"]
            elif event["event"] == "focus_lost":
                self._focus_lost = True
        elif event["event"] != "error":
            return {"event": "other"}
        return event


async def dictate(play: Callable[[], Awaitable[None]], socket_path: Path = SOCKET_PATH) -> str:
    """받아쓰기를 켜고 play()로 소리를 모두 들려준 뒤, 정리된 글을 돌려준다."""
    if not await _typeless_running():
        raise DictationError("Typeless가 실행 중이 아닙니다.")
    deadline = asyncio.get_running_loop().time() + BUSY_TIMEOUT
    while True:
        try:
            return await _dictate_once(play, socket_path)
        except _Busy:
            if asyncio.get_running_loop().time() > deadline:
                raise
        # 앞 연결이 남아 있으면 Catcher가 이 연결을 끊으므로 새로 연결한다.
        await asyncio.sleep(BUSY_INTERVAL)


async def _typeless_running() -> bool:
    """꺼져 있으면 단축키를 눌러도 아무 일이 없어 오래 기다리게 되므로 미리 확인한다."""
    process = await asyncio.create_subprocess_exec("/usr/bin/pgrep", "-xq", "Typeless")
    return await process.wait() == 0


async def _dictate_once(play: Callable[[], Awaitable[None]], socket_path: Path) -> str:
    try:
        # 긴 글도 한 줄로 오므로 줄 길이 제한을 넉넉히 둔다.
        reader, writer = await asyncio.open_unix_connection(str(socket_path), limit=4 * 1024 * 1024)
    except OSError as error:
        raise DictationError("Catcher가 실행 중이 아닙니다.") from error
    try:
        connection = _Connection(reader, writer)
        try:
            await connection.begin()
        except ConnectionError as error:
            # Catcher가 앞 연결 때문에 거절하고 먼저 끊으면 begin을 보내다가 실패할 수 있다.
            raise _Busy("Catcher와 연결하지 못했습니다.") from error
        await play()
        return await connection.end()
    except (ConnectionError, ValueError) as error:
        raise DictationError("Catcher와 통신하지 못했습니다.") from error
    finally:
        writer.close()
