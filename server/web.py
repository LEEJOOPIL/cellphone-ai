"""폰 화면을 보여주고 버튼 명령을 받는다.

서버는 127.0.0.1에서만 듣고, 밖에서는 Tailscale Serve를 거쳐서만 들어온다.
"""

import asyncio
import json
from pathlib import Path

from aiohttp import WSMsgType, web

from server.segments import Segment, SegmentError, Segments, State

STATIC = Path(__file__).parent.parent / "web"
# 화면에 보여 줄 최근 구간 수
RECENT = 50
# Tailscale Serve가 접속한 사람의 계정을 넣어 주는 헤더. 밖에서 보낸 같은 이름의 헤더는 지운다.
USER_HEADER = "Tailscale-User-Login"
PROXY_HEADERS = ("x-forwarded-", "forwarded", "tailscale-")

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Web:
    """local_hosts는 이 Mac에서 여는 주소, public_host와 user는 Tailscale 주소와 허용할 계정이다."""

    def __init__(self, segments: Segments, local_hosts: set[str], public_host: str = "", user: str = ""):
        self._segments = segments
        self._local_hosts = local_hosts
        self._public_host = public_host
        self._user = user
        self._calling = False
        self._sockets: set[web.WebSocketResponse] = set()
        # 보내는 중인 작업. 참조가 없으면 끝나기 전에 사라질 수 있다.
        self._tasks: set[asyncio.Task] = set()
        self.app = web.Application(middlewares=[self._guard])
        self.app.router.add_get("/", self._index)
        self.app.router.add_get("/ws", self._socket)
        self.app.router.add_static("/", STATIC)
        self.app.on_shutdown.append(self._close_all)

    def set_calling(self, calling: bool) -> None:
        """통화가 연결되거나 끊겼음을 알린다. 끊기면 말하던 구간을 끝낸다."""
        self._calling = calling
        if not calling:
            self._segments.finish()
        self.broadcast()

    def broadcast(self, _segment: Segment | None = None) -> None:
        """바뀐 상태를 열려 있는 모든 화면에 보낸다."""
        message = self._state()
        for socket in self._sockets:
            self._send(socket, message)

    @web.middleware
    async def _guard(self, request: web.Request, handler) -> web.StreamResponse:
        if not self._allowed(request):
            raise web.HTTPForbidden(text="접속할 수 없습니다.")
        response = await handler(request)
        if not response.prepared:
            response.headers.update(SECURITY_HEADERS)
        return response

    def _allowed(self, request: web.Request) -> bool:
        # Tailscale Serve는 보낸 사람이 적은 Host를 그대로 넘기므로 Host만으로는 이 Mac에서 온 요청인지 알 수
        # 없다. Serve가 반드시 붙이는 헤더가 없을 때만 로컬 요청으로 본다.
        proxied = any(name.lower().startswith(PROXY_HEADERS) for name in request.headers)
        if not proxied and request.host in self._local_hosts:
            return True
        # 모르는 주소를 막아야 다른 사이트가 자기 도메인을 이 서버로 연결해 접근하지 못한다.
        return bool(self._public_host and self._user) and (
            request.host == self._public_host and request.headers.get(USER_HEADER) == self._user
        )

    async def _index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC / "index.html")

    async def _socket(self, request: web.Request) -> web.StreamResponse:
        # 브라우저는 다른 사이트의 페이지에서도 WebSocket을 열 수 있으므로 출처를 확인한다.
        origin = request.headers.get("Origin", "")
        if origin.partition("://")[2] != request.host:
            raise web.HTTPForbidden(text="접속할 수 없습니다.")
        socket = web.WebSocketResponse(heartbeat=15, max_msg_size=4096)
        await socket.prepare(request)
        self._sockets.add(socket)
        try:
            self._send(socket, self._state())
            async for message in socket:
                if message.type is WSMsgType.TEXT and (error := self._run(message.data)):
                    self._send(socket, {"type": "error", "message": error})
        finally:
            self._sockets.discard(socket)
        return socket

    def _run(self, data: str) -> str:
        """명령을 실행하고, 할 수 없으면 이유를 돌려준다."""
        try:
            match json.loads(data):
                case {"cmd": "start"}:
                    if not self._calling:
                        return "통화가 연결되지 않았습니다."
                    self._segments.start()
                case {"cmd": "finish", "id": str(segment_id)}:
                    self._segments.finish(segment_id)
                case {"cmd": "cancel", "id": str(segment_id)}:
                    self._segments.cancel(segment_id)
                case {"cmd": "retry", "id": str(segment_id)}:
                    self._segments.retry(segment_id)
                case _:
                    return "알 수 없는 명령입니다."
        except ValueError:
            return "알 수 없는 명령입니다."
        except SegmentError as error:
            return str(error)
        except OSError:
            return "녹음 파일을 저장하지 못했습니다."
        return ""

    def _state(self) -> dict:
        everything = self._segments.all()
        # 오래된 구간도 녹음이 남아 있으면 보여야 다시 변환하거나 지울 수 있다.
        older = [s for s in everything[:-RECENT] if s.can_retry or s.state is State.PROCESSING]
        shown = older + everything[-RECENT:]
        return {
            "type": "state",
            "calling": self._calling,
            "segments": [
                {
                    "id": segment.id,
                    "state": segment.state,
                    "text": segment.text,
                    "error": segment.error,
                    "canRetry": segment.can_retry,
                    "startedAt": segment.started_at,
                }
                for segment in shown
            ],
        }

    def _send(self, socket: web.WebSocketResponse, message: dict) -> None:
        async def send():
            try:
                await socket.send_json(message)
            except ConnectionError:
                # 끊긴 화면은 다시 연결하면서 전체 상태를 받는다.
                pass

        task = asyncio.get_running_loop().create_task(send())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _close_all(self, _app: web.Application) -> None:
        for socket in list(self._sockets):
            await socket.close()
