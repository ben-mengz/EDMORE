"""Voice control without the desktop app: talk, and the agent acts while you are still speaking.

Reuses the app's session (speech detection, on-device recognition, early actions, barge-in, Esc) in one process: the
microphone feeds it, this computer's own screen, mouse and keyboard serve it, and no port is opened.

Writes one JSON object per line to stdout, everything else goes to stderr. Ends when stdin closes. Environment:
  SKYDIVE_API_BASE_URL, SKYDIVE_API_TOKEN, SKYDIVE_MODEL   an OpenAI-compatible vision model
  SKYDIVE_MCP_COORD_SPACE    `pixel` (default) or `normalized`
  SKYDIVE_VOICE_WAV          a recording instead of the microphone, for tests
  SKYDIVE_VOICE_BAR=0        show nothing on the screen
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, AsyncIterator

from .actions.macos_desktop import BLOCKED, require_desktop

MIC_RATE = 24000  # what the app's session expects
MEDIA_HEADER = struct.Struct(">BdI")
AUDIO = 2
STOP_WORDS = frozenset({
    "stop", "stop it", "stop that", "cancel", "never mind", "停", "停下", "停下来", "停止", "停一下", "别动", "取消", "算了",
})
# The speech detector on its own: the Python package silero-vad would bring PyTorch along.
SILERO_URLS = tuple(
    f"https://{host}/deepghs/silero-vad-onnx/resolve/main/silero_vad.onnx" for host in ("huggingface.co", "hf-mirror.com")
)
SILERO_SHA256 = "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"
VOICE_RULES = """\
**In this session:** `run_bash` is switched off; never plan or use it. When an action fails, `say` what failed. Do not open
another program instead, and never say that something is done when its action failed."""
PERMISSION_LIMIT_S = 300
SETTINGS_PAGES = {
    "Accessibility": "Privacy_Accessibility", "Screen Recording": "Privacy_ScreenCapture", "Microphone": "Privacy_Microphone",
}
SILENCE_LIMIT_S = 5
SHOWN_ONLY = ("level", "act")  # for the screen, not for the program that started this one
HANDS = frozenset({  # actions with the mouse or the keyboard
    "click", "double_click", "right_click", "move", "drag", "scroll", "type", "set", "hotkey", "press", "mouse_down", "mouse_up",
    "stroke", "circle", "ellipse",
})
_events = sys.stdout


def ensure_silero() -> str:
    """Path of the speech detector, downloaded once. Empty if that fails: loudness is used instead."""
    from .config import _default_user_data_dir

    path: Path = _default_user_data_dir() / "models" / "silero_vad.onnx"
    if path.is_file():
        return str(path)
    for url in SILERO_URLS:
        try:
            with urllib.request.urlopen(url, timeout=20) as reply:
                data = reply.read()
            if hashlib.sha256(data).hexdigest() != SILERO_SHA256:
                raise ValueError("unexpected content")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return str(path)
        except Exception as exc:
            print(f"Speech detector not loaded from {url}: {exc}", file=sys.stderr)
    return ""


def responsible_app(processes: str, pid: int) -> str:
    """The app that macOS asks about: the outermost one that `pid` runs under. `processes`: output of `ps -axo pid=,ppid=,comm=`."""
    table = {int(row[0]): (int(row[1]), row[2]) for row in (line.split(None, 2) for line in processes.splitlines()) if len(row) == 3}
    app = ""
    while pid in table:
        pid, path = table[pid]
        if ".app/" in path:
            app = path.split(".app/")[0].rsplit("/", 1)[-1]
    return app


def missing_permissions() -> list[str]:
    """What the user still has to allow on macOS before anything can work, by the name in System Settings."""
    if sys.platform != "darwin":
        return []
    from .actions.executor import check_macos_permissions

    granted = check_macos_permissions()
    return [name for name, key in (("Accessibility", "accessibility"), ("Screen Recording", "screen_recording")) if not granted[key]]


def ask_for_permissions(missing: list[str]) -> str:
    """Has macOS ask for them, opens the page of the first one in System Settings, and says what to do there."""
    import ApplicationServices
    import Quartz

    # Asking puts the app on the list, so that the user only has to switch it on.
    if "Accessibility" in missing:
        ApplicationServices.AXIsProcessTrustedWithOptions({ApplicationServices.kAXTrustedCheckOptionPrompt: True})
    if "Screen Recording" in missing:
        Quartz.CGRequestScreenCaptureAccess()
    open_settings(missing[0])
    processes = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True).stdout
    app = responsible_app(processes, os.getpid()) or "the program that runs dsh"
    return (
        f"Please switch on {app} under {' and '.join(missing)} (System Settings, Privacy & Security). Voice control then "
        f"starts by itself. If it does not, quit {app}, open it again and type /talk."
    )


def open_settings(permission: str) -> None:
    subprocess.run(["open", f"x-apple.systempreferences:com.apple.preference.security?{SETTINGS_PAGES[permission]}"], check=False)


async def wait_for_permissions(report: Any, commands: "queue.Queue[str]") -> bool:
    """True once everything is allowed, False if the user gives up."""
    asked: list[str] = []
    waited = 0
    while missing := missing_permissions():
        if missing != asked:
            asked = missing
            report("needs", text=ask_for_permissions(missing))
        await asyncio.sleep(1)
        waited += 1
        if waited > PERMISSION_LIMIT_S:
            raise PermissionError(f"Not allowed yet: {' and '.join(missing)}. Type /talk to try again.")
        if not commands.empty() and commands.get_nowait() == "quit":
            return False
    return True


def drop_bracketed_no_proxy() -> None:
    """dsh lists `[::1]` in NO_PROXY for its own HTTP client; httpx refuses to start with it."""
    for name in ("NO_PROXY", "no_proxy"):
        if name in os.environ:
            os.environ[name] = ",".join(host for host in os.environ[name].split(",") if not host.strip().startswith("["))


def is_stop_word(text: str) -> bool:
    return re.sub(r"[\s。，！？,.!?…]+", " ", text).strip().lower() in STOP_WORDS


class LocalClient:
    """Stands in for the app's WebSocket: `receive` hands over audio and messages, `send_text` reports what happens."""

    def __init__(self, report: Any) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._report = report

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    def post(self, kind: str, **data: Any) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps({"type": kind, "data": data})})

    def close(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})

    async def send_text(self, raw: str) -> None:
        event = json.loads(raw)
        kind, data = event["type"], event["data"]
        if kind == "live.transcript":
            self._report("heard", text=data["text"], final=data["final"])
            if data["final"] and is_stop_word(data["text"]):
                self.post("computer.input.nack", scope="user")
        elif kind == "say":
            self._report("say", text=data["text"])
        elif kind == "computer.label.updated":
            self._report("state", text=data["label"])
        elif kind == "live.state" and not data["on"]:  # Esc twice
            self.close()
        elif kind == "error":
            self._report("error", text=data["message"])
        elif kind == "task.updated" and data["state"] != "active":
            self._report("task", text=data["title"], outcome=data.get("outcome") or data["state"])


async def microphone() -> AsyncIterator[bytes]:
    """24 kHz mono PCM16 from the default input. A device that refuses this rate is read at its own rate."""
    from .api.skydive_session import resample_pcm16

    try:
        import sounddevice as sd
    except OSError as exc:  # the Python package is there, the system library is not
        raise RuntimeError("PortAudio is missing. On Debian or Ubuntu: sudo apt install libportaudio2") from exc
    loop = asyncio.get_running_loop()
    chunks: asyncio.Queue[bytes] = asyncio.Queue()

    def on_audio(data: Any, _frames: int, _time: Any, _status: Any) -> None:
        loop.call_soon_threadsafe(chunks.put_nowait, bytes(data))

    def stream(rate: int) -> Any:
        return sd.RawInputStream(samplerate=rate, blocksize=rate * 30 // 1000, channels=1, dtype="int16", callback=on_audio)

    rate = MIC_RATE
    try:
        source = stream(rate)
    except sd.PortAudioError:
        rate = int(sd.query_devices(kind="input")["default_samplerate"])
        source = stream(rate)
    with source:
        while True:
            chunk = await chunks.get()
            yield chunk if rate == MIC_RATE else resample_pcm16(chunk, rate, MIC_RATE)


async def recording(path: str) -> AsyncIterator[bytes]:
    from .api.skydive_session import resample_pcm16
    from .audio.mic import iter_wav_pcm16

    async for chunk in iter_wav_pcm16(path):
        yield resample_pcm16(chunk, 16000, MIC_RATE)
    while True:  # the speaker has finished, the room is quiet
        await asyncio.sleep(0.03)
        yield bytes(MIC_RATE * 30 // 1000 * 2)


def loudness(pcm: bytes) -> float:
    """From 0, a quiet room, to 1, somebody speaking close to the microphone."""
    import numpy as np

    samples = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    level = 20 * np.log10(np.sqrt(np.mean(samples**2)) + 1e-6) if len(samples) else -120
    return float(np.clip((level + 48) / 32, 0, 1))


def make_config(runs_dir: str) -> Any:
    from .config import load_config

    cfg = load_config()
    cfg.context.runs_dir = runs_dir
    cfg.context.persistent_desktop_memory = False
    cfg.context.restore_recent_memory = False
    cfg.context.prefill_on_rollover = False  # a warm-up request costs money at a hosted model
    cfg.llm.dialect = "openai"
    cfg.asr.mode = "local"
    cfg.vad.silero_model_path = ensure_silero()
    cfg.agent.dry_run = False
    # A partial transcript and the final goal must never both actuate a switch.
    cfg.agent.early_action_on_partial = False
    cfg.agent.act_while_speaking = True
    cfg.agent.allow_slow_bash = False
    cfg.agent.proactive_screen_watch = False
    cfg.agent.extra_instructions = VOICE_RULES
    if sys.platform == "darwin":
        cfg.agent.extra_instructions += (" Never attempt to unlock the desktop, enter login credentials, or act on a security prompt. "
                                         "Ask the user to restore the intended window.")
    cfg.agent.coord_space = os.environ.get("SKYDIVE_MCP_COORD_SPACE") or "pixel"
    return cfg


async def run(report: Any, commands: "queue.Queue[str]", bar: Any = None) -> None:
    from .agent.runtime import SkyDiveRuntime
    from .api.skydive_session import SkydiveAppSession

    with tempfile.TemporaryDirectory(prefix="micdive-", ignore_cleanup_errors=True) as runs_dir:
        if sys.platform == "darwin":
            require_desktop()
        if not await wait_for_permissions(report, commands):
            return
        report("state", text="Preparing speech recognition")
        base = SkyDiveRuntime(await asyncio.to_thread(make_config, runs_dir))
        await base.asr.prewarm()
        client = LocalClient(report)
        session = SkydiveAppSession(client, base)

        async def watch_actions(event: Any) -> None:
            if bar is not None and event.type in ("task.stopped", "task.completed"):
                await bar.step_aside(False)
            if event.type in ("action.emit", "action.result") and event.data["verb"] in HANDS:
                if bar is not None:
                    await bar.step_aside(event.type == "action.emit")
                if event.type == "action.result":
                    report("act", text=event.data["verb"])
            if event.type == "action.result" and (event.data.get("error") or "").startswith(BLOCKED):
                report("error", text=event.data["error"])
                client.close()
            if event.type == "action.result" and "Accessibility permission" in (event.data.get("error") or ""):
                missing = missing_permissions()
                report("error", text=ask_for_permissions(missing) if missing else event.data["error"])
                client.close()

        session.runtime.on_event(watch_actions)
        client.post("session.create", modes=["drive"], mode="drive", live=True)
        client.post("live.start")

        async def listen() -> None:
            wav = os.environ.get("SKYDIVE_VOICE_WAV")
            ready = False
            started = time.monotonic()
            silent = not wav  # a microphone that macOS refuses delivers zeros instead of an error
            async for pcm in recording(wav) if wav else microphone():
                if silent and any(pcm):
                    silent = False
                elif silent and time.monotonic() - started > SILENCE_LIMIT_S:
                    if sys.platform == "darwin":
                        open_settings("Microphone")
                    raise RuntimeError("The microphone delivers no sound. Is it allowed for this program, and switched on?")
                report("level", value=loudness(pcm))
                if not ready:
                    ready = True
                    report("ready", text="Listening")
                client.inbox.put_nowait({"type": "websocket.receive", "bytes": MEDIA_HEADER.pack(AUDIO, 0.0, 0) + pcm})

        async def obey() -> None:
            while True:
                try:
                    command = commands.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.05)
                    continue
                if command == "quit":
                    client.close()
                    return
                client.post("computer.input.nack", scope="user")

        async def watched(work: Any) -> None:
            try:
                await work
            except Exception as exc:
                report("error", text=str(exc) or type(exc).__name__)
                client.close()

        helpers = [asyncio.create_task(watched(listen())), asyncio.create_task(watched(obey()))]
        try:
            await session.run()
        finally:
            for task in helpers:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            await base.aclose()


def main() -> None:
    drop_bracketed_no_proxy()
    sys.stdout = sys.stderr  # stdout carries only events
    commands: queue.Queue[str] = queue.Queue()
    bar: Any = None
    if os.environ.get("SKYDIVE_VOICE_BAR") != "0":
        try:
            from .overlay import VoiceOverlay

            bar = VoiceOverlay(commands)
        except Exception as exc:  # no display
            print(f"Nothing shown on the screen: {exc}", file=sys.stderr)

    def report(kind: str, **data: Any) -> None:
        if kind in SHOWN_ONLY:
            if kind == "level" and bar is not None:
                bar.level = data["value"]
            elif bar is not None:
                bar.updates.put((kind, data["text"]))
            return
        _events.write(json.dumps({"type": kind, **data}) + "\n")
        _events.flush()
        if bar is not None:
            bar.updates.put((kind, str(data.get("text", ""))))

    def read_stdin() -> None:
        for line in sys.stdin:
            commands.put(line.strip())
        commands.put("quit")

    def work() -> None:
        try:
            asyncio.run(run(report, commands, bar))
        except Exception as exc:
            report("error", text=str(exc) or type(exc).__name__)

    threading.Thread(target=read_stdin, daemon=True).start()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    if bar is not None:
        bar.show(worker)
    worker.join()


if __name__ == "__main__":
    main()
