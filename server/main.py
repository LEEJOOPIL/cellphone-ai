"""서버를 켠다: python -m server.main

아직 통화 수신은 없다. --demo로 WAV 파일을 통화 소리 대신 들려주며 나머지를 시험할 수 있다.
"""

import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from aiohttp import web

from server.audio_out import SAMPLE_BYTES, SAMPLE_RATE, load_wav
from server.segments import Segments
from server.web import Web

ROOT = Path(__file__).parent.parent
CHUNK_TIME = 0.01


def load_env(path: Path) -> None:
    """.env의 KEY=VALUE 줄을 환경 변수로 읽는다. 이미 있는 값은 바꾸지 않는다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


async def play_demo(path: str, feed) -> None:
    """WAV 파일을 실제 통화처럼 조금씩 되풀이해 들려준다."""
    pcm, _ = load_wav(path, phone_quality=True)
    size = round(SAMPLE_RATE * CHUNK_TIME) * SAMPLE_BYTES
    loop = asyncio.get_running_loop()
    due = loop.time()
    while True:
        for start in range(0, len(pcm), size):
            feed(pcm[start : start + size])
            due += CHUNK_TIME
            await asyncio.sleep(due - loop.time())


async def serve(port: int, demo: str | None) -> None:
    # 종료 신호를 받아도 녹음을 지우고 받아쓰기를 멈추도록 취소로 바꾼다.
    for number in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(number, asyncio.current_task().cancel)
    # 구간과 화면이 서로를 알아야 해서 화면은 나중에 연결한다.
    segments = Segments(ROOT / "data/segments", lambda segment: page.broadcast(segment), channels=1)
    segments.restore()
    page = Web(
        segments,
        {f"localhost:{port}", f"127.0.0.1:{port}"},
        os.environ.get("WEB_HOST", ""),
        os.environ.get("WEB_USER", ""),
    )
    runner = web.AppRunner(page.app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
        print(f"http://localhost:{port}", flush=True)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(segments.run())
            if demo:
                page.set_calling(True)
                tasks.create_task(play_demo(demo, segments.feed))
    finally:
        await runner.cleanup()


def main() -> None:
    load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(prog="python -m server.main", description="통화 받아쓰기 서버를 켭니다.")
    parser.add_argument("--demo", metavar="FILE.wav", help="통화 대신 들려줄 단일 채널 WAV 파일")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(serve(int(os.environ.get("WEB_PORT", "8830")), args.demo))
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    main()
