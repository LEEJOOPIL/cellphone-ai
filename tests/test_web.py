import asyncio
import json
import os

import numpy as np
import pytest
from aiohttp import ClientConnectorError, ClientSession, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer, unused_port

from server import main
from server import segments as module
from server.main import load_env
from server.segments import Segments
from server.web import RECENT, USER_HEADER, Web

PUBLIC = "mac.example.ts.test:8443"
USER = "me@example.test"
SOUND = np.full(100, 9000, "<i2").tobytes()


class Output:
    def __init__(self, **options):
        pass

    def start(self):
        pass

    def write(self, pcm):
        pass

    finish = abort = start


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(module, "LATE_AUDIO_TIME", 0.01)


def scenario(tmp_path, steps, **options):
    async def dictate(play):
        await play()
        return "<b>안녕</b>"

    async def main():
        segments = Segments(
            tmp_path / "segments", lambda segment: page.broadcast(segment), dictate=dictate, open_output=Output
        )
        page = Web(segments, set(), PUBLIC, options.get("user", USER))
        server = TestServer(page.app)
        async with TestClient(server) as client:
            page._local_hosts.add(f"127.0.0.1:{server.port}")
            worker = asyncio.create_task(segments.run())
            try:
                async with asyncio.timeout(5):
                    await steps(client, page, segments)
            finally:
                worker.cancel()

    asyncio.run(main())


def connect(client, host=None, **headers):
    host = host or f"127.0.0.1:{client.port}"
    return client.ws_connect("/ws", headers={"Host": host, "Origin": f"http://{host}", **headers})


async def state_until(socket, check):
    while True:
        message = await socket.receive_json()
        if message["type"] == "state" and check(message):
            return message


def test_buttons_turn_a_call_into_text(tmp_path):
    async def steps(client, page, segments):
        page.set_calling(True)
        async with connect(client) as socket, connect(client) as other:
            assert (await socket.receive_json()) == {"type": "state", "calling": True, "segments": []}
            await socket.send_json({"cmd": "start"})
            live = await state_until(socket, lambda state: state["segments"])
            assert live["segments"][0]["state"] == "recording"
            segments.feed(SOUND)
            # 이미 끝난 구간을 끝내려던 늦은 명령이 지금 구간을 끝내면 안 된다.
            await socket.send_json({"cmd": "finish", "id": "old"})
            assert "이미 끝난" in (await socket.receive_json())["message"]
            await socket.send_json({"cmd": "finish", "id": live["segments"][0]["id"]})
            for screen in (socket, other):
                done = await state_until(screen, lambda s: s["segments"] and s["segments"][0]["state"] == "done")
                assert done["segments"][0]["text"] == "<b>안녕</b>"
                assert done["segments"][0]["canRetry"]
            await socket.send_json({"cmd": "cancel", "id": done["segments"][0]["id"]})
            await state_until(socket, lambda state: state["segments"] == [])

    scenario(tmp_path, steps)


def test_start_needs_a_call_and_hanging_up_finishes(tmp_path):
    async def steps(client, page, segments):
        async with connect(client) as socket:
            await socket.receive_json()
            await socket.send_json({"cmd": "start"})
            assert "통화가 연결되지" in (await socket.receive_json())["message"]
            page.set_calling(True)
            await socket.send_json({"cmd": "start"})
            await state_until(socket, lambda state: state["segments"])
            segments.feed(SOUND)
            page.set_calling(False)
            done = await state_until(socket, lambda state: state["segments"][0]["state"] == "done")
            assert done["calling"] is False

    scenario(tmp_path, steps)


def test_reconnecting_shows_the_current_state(tmp_path):
    async def steps(client, page, segments):
        page.set_calling(True)
        async with connect(client) as socket:
            await socket.send_json({"cmd": "start"})
            await state_until(socket, lambda state: state["segments"])
        segments.feed(SOUND)
        async with connect(client) as socket:
            assert (await socket.receive_json())["segments"][0]["state"] == "recording"

    scenario(tmp_path, steps)


@pytest.mark.parametrize(
    "data", ["", "nope", "[]", "1", "null", '{"cmd":"x"}', '{"cmd":"cancel"}', '{"cmd":"finish"}', '{"cmd":"retry","id":1}', '{"cmd":"retry","id":"x"}']
)
def test_bad_commands_are_answered_and_change_nothing(tmp_path, data):
    async def steps(client, page, segments):
        async with connect(client) as socket:
            await socket.receive_json()
            await socket.send_str(data)
            assert (await socket.receive_json())["type"] == "error"
        assert segments.all() == []

    scenario(tmp_path, steps)


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Host": PUBLIC, USER_HEADER: USER}, 200),
        ({"Host": PUBLIC}, 403),
        ({"Host": PUBLIC, USER_HEADER: "other@example.test"}, 403),
        ({"Host": "evil.example", USER_HEADER: USER}, 403),
        ({}, 200),
        # Tailscale Serve는 보낸 사람이 적은 Host를 그대로 넘긴다. 로컬 주소를 적어도 계정을 확인해야 한다.
        ({"X-Forwarded-Host": "127.0.0.1"}, 403),
        ({"X-Forwarded-For": "100.64.0.9", USER_HEADER: "other@example.test"}, 403),
        ({USER_HEADER: USER}, 403),
        ({"Tailscale-Funnel-Request": "?1"}, 403),
        ({"Host": PUBLIC, "X-Forwarded-Host": PUBLIC, USER_HEADER: USER}, 200),
    ],
)
def test_only_my_address_and_account_get_in(tmp_path, headers, status):
    async def steps(client, page, segments):
        for path in ("/", "/app.js"):
            assert (await client.get(path, headers=headers)).status == status

    scenario(tmp_path, steps)


def test_public_address_is_closed_without_an_account_setting(tmp_path):
    async def steps(client, page, segments):
        for headers in ({}, {USER_HEADER: ""}):
            assert (await client.get("/", headers={"Host": PUBLIC, **headers})).status == 403

    scenario(tmp_path, steps, user="")


def test_other_sites_cannot_open_the_socket(tmp_path):
    async def steps(client, page, segments):
        host = f"127.0.0.1:{client.port}"
        for origin in ("http://evil.example", f"http://{host}.evil.example", "null", ""):
            with pytest.raises(WSServerHandshakeError) as refused:
                await connect(client, Origin=origin)
            assert refused.value.status == 403
        for refused_connection in (
            connect(client, host=PUBLIC),
            connect(client, **{"X-Forwarded-Host": "127.0.0.1", USER_HEADER: "other@example.test"}),
        ):
            with pytest.raises(WSServerHandshakeError):
                await refused_connection
        async with connect(client, host=PUBLIC, **{USER_HEADER: USER}) as socket:
            assert (await socket.receive_json())["type"] == "state"

    scenario(tmp_path, steps)


def test_pages_are_served_with_security_headers_only_from_the_web_folder(tmp_path):
    async def steps(client, page, segments):
        response = await client.get("/")
        assert "말로 쓰기" in await response.text()
        assert "default-src 'self'" in response.headers["Content-Security-Policy"]
        for path in ("/../server/web.py", "/%2e%2e/.env", "/..%2f.env", "/.env"):
            assert (await client.get(path)).status in (403, 404)
        manifest = await client.get("/manifest.webmanifest")
        assert json.loads(await manifest.text())["start_url"] == "/"

    scenario(tmp_path, steps)


def test_old_failures_stay_visible(tmp_path):
    async def steps(client, page, segments):
        folder = tmp_path / "segments"
        folder.mkdir()
        (folder / "old.pcm").write_bytes(SOUND)
        segments.restore()
        # 소리가 없어 녹음이 남지 않은 구간은 최근 것만 보인다.
        for _ in range(RECENT + 1):
            segments.start()
            segments.finish()
        async with connect(client) as socket:
            shown = [segment["id"] for segment in (await socket.receive_json())["segments"]]
            assert shown[0] == "old" and len(shown) == RECENT + 1
            # 다시 변환하는 동안과 그 결과도 보여야 한다.
            await socket.send_json({"cmd": "retry", "id": "old"})
            for expected in ("processing", "done"):
                await state_until(
                    socket, lambda s: (s["segments"][0]["id"], s["segments"][0]["state"]) == ("old", expected)
                )

    scenario(tmp_path, steps)


def test_server_shows_recordings_left_by_the_last_run(tmp_path, monkeypatch):
    folder = tmp_path / "data/segments"
    folder.mkdir(parents=True)
    (folder / "old.pcm").write_bytes(SOUND)
    monkeypatch.setattr(main, "ROOT", tmp_path)
    port = unused_port()

    async def steps():
        server = asyncio.create_task(main.serve(port, None))
        try:
            async with asyncio.timeout(5), ClientSession() as client:
                while True:
                    try:
                        address = f"http://127.0.0.1:{port}"
                        async with client.ws_connect(f"{address}/ws", headers={"Origin": address}) as socket:
                            return await socket.receive_json()
                    except ClientConnectorError:
                        await asyncio.sleep(0.01)
        finally:
            server.cancel()
            await asyncio.wait([server])

    assert [segment["id"] for segment in asyncio.run(steps())["segments"]] == ["old"]


def test_env_file_does_not_override_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPHONE_A", "keep")
    monkeypatch.delenv("CELLPHONE_B", raising=False)
    (tmp_path / ".env").write_text("# 설명=무시\nCELLPHONE_A=x\nCELLPHONE_B = a=b \n\n")
    load_env(tmp_path / ".env")
    load_env(tmp_path / "missing")
    assert (os.environ["CELLPHONE_A"], os.environ.pop("CELLPHONE_B")) == ("keep", "a=b")
