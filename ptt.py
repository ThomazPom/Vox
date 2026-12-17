"""Capture the requested source only between matching press and release events."""

import asyncio
import json
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parent
LIMIT = 300
RATE = 32000


async def collect(process, ribbon=None):
    audio = bytearray()
    while block := await process.stdout.read(4096):
        audio.extend(block)
        if ribbon:
            ribbon.put(b"A" + block)
        if len(audio) > RATE * LIMIT:
            raise ValueError("Recording too long")
    return bytes(audio)


async def capture(reader, event, resolve, ribbon=None):
    source = event["source"]
    if (event["event"] != "down" or type(event["id"]) is not int
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,200}", source)
            or source.endswith(".monitor")):
        raise ValueError("Invalid press")
    process = await asyncio.create_subprocess_exec(
        "parec", "--device=" + source, "--property=node.dont-reconnect=true",
        "--raw", "--format=s16le", "--rate=16000", "--channels=1", "--latency-msec=30",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    recording = asyncio.create_task(collect(process, ribbon))
    release = asyncio.create_task(reader.readline())
    try:
        target = await asyncio.to_thread(resolve)
        if ribbon:
            ribbon.target(target)
        done, _ = await asyncio.wait([recording, release], timeout=LIMIT,
                                     return_when=asyncio.FIRST_COMPLETED)
        if release not in done or recording in done or process.returncode is not None:
            raise ValueError("Capture interrupted")
        line = release.result()
        if not line:
            return
        end = json.loads(line)
        if end != dict(event, event="up"):
            return
        process.terminate()
        audio = await asyncio.wait_for(recording, 2)
        if len(audio) >= RATE // 10:
            return target, audio
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        for task in (release, recording):
            task.cancel()
        await asyncio.gather(recording, release, return_exceptions=True)
        await process.wait()


async def finish(take, voice, client, send):
    target, audio = take
    try:
        text = voice["clean_text"](await asyncio.to_thread(voice["transcribe"], audio))
        if text and send:
            print(await asyncio.to_thread(client["connect"], **target, text=text), flush=True)
        elif text:
            print(text, flush=True)
    except Exception:
        print("No confirmed delivery. Check the target.", file=sys.stderr)


async def run(reader, send):
    voice = runpy.run_path(str(ROOT / "stream"))
    client = runpy.run_path(str(ROOT / "send"))
    resolve = client["default_target"] if send else lambda: None
    async with asyncio.TaskGroup() as jobs:
        while line := await reader.readline():
            try:
                event = json.loads(line)
                ribbon = voice["Live"]()
                try:
                    ribbon.event("Preview")
                    take = await capture(reader, event, resolve, ribbon)
                finally:
                    ribbon.close()
                if take:
                    jobs.create_task(finish(take, voice, client, send))
            except Exception:
                print("Capture cancelled. Check the source and target.", file=sys.stderr)


async def listen(send):
    reader = asyncio.StreamReader(limit=4096)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    try:
        await run(reader, send)
    finally:
        transport.close()


def main(send):
    try:
        asyncio.run(listen(send))
    except KeyboardInterrupt:
        pass
