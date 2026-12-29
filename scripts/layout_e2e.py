"""Real key injection under non-US layouts, asserted on what X receives.

Run through ``scripts/layout_e2e.sh`` (``just layout-e2e``), which starts the
X server this needs. A Tk window holds focus and logs every key event; deckd
runs with its real uinput sink, and presses go over its WebSocket the way the
phone sends them.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "scripts" / "layout_e2e_fixtures"

CONTROL_MASK = 0x4
MODIFIER_KEYSYMS = {
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
    "Meta_L", "Meta_R", "Super_L", "Super_R", "ISO_Level3_Shift", "Mode_switch",
}
SWITCH_LIMIT_S = 6.0
GREETING = "Grüße @ 3€ <ok>"
EMOJI_TEXT = "ok 🎉"
FRENCH_TYPED = "Hé @ Az"

results: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    results.append(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail != "" else ""), flush=True)
    if not ok:
        raise AssertionError(f"{name}: {detail}")


def run_capture_window(log_path: Path) -> None:
    import tkinter as tk

    out = log_path.open("a", buffering=1, encoding="utf-8")
    root = tk.Tk()
    root.title("deckd layout e2e")
    root.geometry("320x120+0+0")

    def on_key(event: tk.Event) -> None:
        out.write(json.dumps({"keysym": event.keysym, "char": event.char, "state": event.state}) + "\n")

    root.bind_all("<KeyPress>", on_key)

    # No window manager hands out focus, so take it and keep it.
    def keep_focus() -> None:
        root.focus_force()
        root.after(300, keep_focus)

    def ready() -> None:
        keep_focus()
        out.write(json.dumps({"ready": True}) + "\n")

    root.after(200, ready)
    root.mainloop()


class Capture:
    def __init__(self, workdir: Path) -> None:
        self.path = workdir / "keys.jsonl"
        self.path.write_text("")
        self.proc = subprocess.Popen(
            [sys.executable, "-u", __file__, "--capture", str(self.path)],
        )
        self._offset = 0
        _wait("capture window ready", lambda: any(e.get("ready") for e in self._all()), 15)
        self.mark()

    def _all(self) -> list[dict]:
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]

    def mark(self) -> None:
        self._offset = len(self._all())

    def keys(self) -> list[dict]:
        """Non-modifier key presses since the last ``mark``."""
        return [
            e for e in self._all()[self._offset:]
            if "keysym" in e and e["keysym"] not in MODIFIER_KEYSYMS
        ]

    def expect(self, count: int, timeout: float = 5.0) -> list[dict]:
        """Wait for ``count`` presses, then a beat longer so extras show up too."""
        with contextlib.suppress(TimeoutError):
            _wait(f"{count} key presses", lambda: len(self.keys()) >= count, timeout)
        time.sleep(0.4)
        return self.keys()

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(5)


def _wait(what: str, cond: Callable[[], object], timeout: float) -> float:
    start = time.monotonic()
    while True:
        if cond():
            return time.monotonic() - start
        if time.monotonic() - start > timeout:
            raise TimeoutError(f"timed out after {timeout}s waiting for {what}")
        time.sleep(0.1)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def setxkbmap(layout: str) -> None:
    subprocess.run(["setxkbmap", layout], check=True)


def deckd_devices() -> int:
    out = subprocess.run(["xinput", "list", "--name-only"], capture_output=True, text=True, check=True).stdout
    return sum(1 for line in out.splitlines() if line.strip() == "deckd")


class Daemon:
    def __init__(self, workdir: Path, name: str, env: dict[str, str], extra_args: tuple[str, ...]) -> None:
        self.port = _free_port()
        self.log_path = workdir / f"deckd-{name}.log"
        self._log = self.log_path.open("w")
        self.proc = subprocess.Popen(
            [
                sys.executable, "-m", "deckd",
                "--port", str(self.port),
                "--decks-dir", str(FIXTURES),
                "--no-overlay", "--no-focus", "--no-auth", "--allow-while-locked",
                "--verbose", *extra_args,
            ],
            env={**env, "PYTHONPATH": str(REPO / "daemon")},
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self._env = env
        _wait("deckd /health", self._healthy, 30)
        # Xorg adds a hotplugged keyboard with its default layout, so the
        # caller sets the layout only once X has the device.
        _wait("X to add deckd's uinput keyboard", deckd_devices, 15)

    def _healthy(self) -> bool:
        if self.proc.poll() is not None:
            raise RuntimeError(f"deckd exited with {self.proc.returncode}; see {self.log_path}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=1) as resp:
                return resp.status == 200
        except OSError:
            return False

    def diag(self) -> dict:
        """Through ``deckctl diag``, the command the manual checklist uses."""
        out = subprocess.run(
            [sys.executable, "-m", "deckd.cli", "--port", str(self.port), "diag"],
            env={**self._env, "PYTHONPATH": str(REPO / "daemon")},
            capture_output=True, text=True, check=True,
        ).stdout
        return json.loads(out)

    def layout(self) -> dict:
        return self.diag()["input"]["keyboard_layout"]

    def wait_layout(self, expected: dict[str, str]) -> float:
        def matches() -> bool:
            current = self.layout()
            return all(current.get(k) == v for k, v in expected.items())

        try:
            return _wait(f"diag keyboard_layout {expected}", matches, SWITCH_LIMIT_S)
        except TimeoutError as exc:
            raise AssertionError(f"{exc}; last: {self.layout()}") from None

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._log.close()
        _wait("X to drop deckd's keyboard", lambda: deckd_devices() == 0, 10)


class Deck:
    """One WebSocket session, as the phone holds it."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._loop = asyncio.new_event_loop()
        self._ws = self._loop.run_until_complete(self._connect())
        self._drain = self._loop.create_task(self._drain_forever())

    async def _connect(self):
        import websockets

        ws = await websockets.connect(f"ws://127.0.0.1:{self._port}/ws", open_timeout=5)
        await ws.send(json.dumps({"type": "hello", "client": "layout-e2e"}))
        return ws

    async def _drain_forever(self) -> None:
        with contextlib.suppress(Exception):
            async for _ in self._ws:
                pass

    def send(self, message: dict) -> None:
        self._loop.run_until_complete(self._ws.send(json.dumps(message)))
        self._loop.run_until_complete(asyncio.sleep(0.05))

    def press(self, widget_id: str) -> None:
        self.send({"type": "press", "id": widget_id})

    def close(self) -> None:
        self._drain.cancel()
        self._loop.run_until_complete(self._ws.close())
        self._loop.close()


@contextlib.contextmanager
def daemon(workdir: Path, name: str, env: dict[str, str], extra_args: tuple[str, ...] = ()) -> Iterator[tuple[Daemon, Deck]]:
    d = Daemon(workdir, name, env, extra_args)
    deck = Deck(d.port)
    try:
        yield d, deck
    finally:
        deck.close()
        d.stop()


def summarise(keys: list[dict]) -> list[tuple[str, str]]:
    return [(k["keysym"], hex(k["state"])) for k in keys]


def check_combo(capture: Capture, deck: Deck, widget: str, keysym: str, name: str) -> None:
    capture.mark()
    deck.press(widget)
    keys = capture.expect(1)
    ok = len(keys) == 1 and keys[0]["keysym"] == keysym and bool(keys[0]["state"] & CONTROL_MASK)
    check(name, ok, summarise(keys))


def check_typed(capture: Capture, send: Callable[[], None], expected: str, name: str) -> None:
    capture.mark()
    send()
    keys = capture.expect(len(expected))
    typed = "".join(k["char"] for k in keys)
    check(name, typed == expected, f"typed {typed!r}, keysyms {[k['keysym'] for k in keys]}")


def check_layout(d: Daemon, expected: dict[str, str], name: str) -> None:
    elapsed = d.wait_layout(expected)
    check(name, True, f"{d.layout()} after {elapsed:.1f}s")


def x11_phase(capture: Capture, workdir: Path, env: dict[str, str]) -> None:
    setxkbmap("us")
    with daemon(workdir, "x11", env) as (d, deck):
        setxkbmap("us")
        check("diag: real uinput sink", d.diag()["input"]["sink"] == "UinputSink", d.diag()["input"])
        check_layout(d, {"detected": "us", "source": "setxkbmap", "keymap": "us"}, "diag: US detected from setxkbmap")
        check_combo(capture, deck, "undo", "z", "US: primary+z arrives as Ctrl+z")

        setxkbmap("de")
        check_layout(d, {"detected": "de", "source": "setxkbmap", "keymap": "de"},
                     f"switch to German picked up without a restart (limit {SWITCH_LIMIT_S:.0f}s)")
        check_combo(capture, deck, "undo", "z", "German: primary+z arrives as Ctrl+z, not Ctrl+y")
        check_typed(capture, lambda: deck.press("greeting"), GREETING, f"German: text {GREETING!r} types exactly")

        capture.mark()
        deck.press("emoji")
        keys = capture.expect(1)
        pasted = subprocess.run(
            ["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True, env=env
        ).stdout
        pasted_once = len(keys) == 1 and keys[0]["keysym"] == "v" and bool(keys[0]["state"] & CONTROL_MASK)
        check("emoji text falls back to paste: one Ctrl+v and nothing typed", pasted_once, summarise(keys))
        check("emoji text is on the clipboard for the paste", pasted == EMOJI_TEXT, repr(pasted))

        setxkbmap("fr")
        check_layout(d, {"detected": "fr", "source": "setxkbmap", "keymap": "fr"},
                     f"switch to French picked up without a restart (limit {SWITCH_LIMIT_S:.0f}s)")
        check_combo(capture, deck, "select-all", "a", "French: primary+a arrives as Ctrl+a, not Ctrl+q")
        check_typed(capture, lambda: deck.send({"type": "type", "text": FRENCH_TYPED}), FRENCH_TYPED,
                    f"French: manual-control typing {FRENCH_TYPED!r} types exactly")

        setxkbmap("us")
        check_layout(d, {"detected": "us", "keymap": "us"},
                     f"switch back to US picked up without a restart (limit {SWITCH_LIMIT_S:.0f}s)")
        check_combo(capture, deck, "undo", "z", "US again: primary+z arrives as Ctrl+z")


def gsettings_set(env: dict[str, str], key: str, value: str) -> None:
    subprocess.run(["gsettings", "set", "org.gnome.desktop.input-sources", key, value], env=env, check=True)


def gnome_phase(capture: Capture, workdir: Path, env: dict[str, str]) -> None:
    # The keyfile backend needs no dconf service, and gsettings reads and
    # writes the same schema GNOME's own settings use.
    gnome_env = {
        **env,
        "XDG_CURRENT_DESKTOP": "GNOME",
        "GSETTINGS_BACKEND": "keyfile",
        "XDG_CONFIG_HOME": str(workdir / "gnome-config"),
    }
    gsettings_set(gnome_env, "sources", "[('xkb', 'de'), ('xkb', 'fr')]")
    gsettings_set(gnome_env, "mru-sources", "[('xkb', 'de'), ('xkb', 'fr')]")
    setxkbmap("us")
    with daemon(workdir, "gnome", gnome_env) as (d, deck):
        setxkbmap("us")
        check_layout(d, {"detected": "de", "source": "gnome", "keymap": "de"},
                     "GNOME: the input source wins over setxkbmap's us")
        setxkbmap("de")
        check_combo(capture, deck, "undo", "z", "GNOME German: primary+z arrives as Ctrl+z")

        gsettings_set(gnome_env, "mru-sources", "[('xkb', 'fr'), ('xkb', 'de')]")
        setxkbmap("fr")
        check_layout(d, {"detected": "fr", "source": "gnome", "keymap": "fr"},
                     f"GNOME: switching input source picked up (limit {SWITCH_LIMIT_S:.0f}s)")
        check_combo(capture, deck, "select-all", "a", "GNOME French: primary+a arrives as Ctrl+a")

        gsettings_set(gnome_env, "sources", "[('xkb', 'de')]")
        setxkbmap("de")
        check_layout(d, {"detected": "de", "source": "gnome", "keymap": "de"},
                     f"GNOME: removing the active source falls back to one still configured (limit {SWITCH_LIMIT_S:.0f}s)")


def override_phase(capture: Capture, workdir: Path, env: dict[str, str]) -> None:
    setxkbmap("us")
    with daemon(workdir, "override", env, ("--keyboard-layout", "fr")) as (d, deck):
        setxkbmap("fr")
        check_layout(d, {"detected": "fr", "source": "override", "keymap": "fr"},
                     "--keyboard-layout fr sets source: override")
        check_combo(capture, deck, "select-all", "a", "override French: primary+a arrives as Ctrl+a")


def control_phase(capture: Capture, workdir: Path, env: dict[str, str]) -> None:
    """Pins deckd to US key positions, as before it followed the layout, to
    show these checks can fail."""
    setxkbmap("us")
    with daemon(workdir, "control", env, ("--keyboard-layout", "us")) as (d, deck):
        setxkbmap("de")
        check_layout(d, {"source": "override", "keymap": "us"}, "control: keymap pinned to US")
        check_combo(capture, deck, "undo", "y", "control: US positions on German send Ctrl+y")
        setxkbmap("fr")
        check_combo(capture, deck, "select-all", "q", "control: US positions on French send Ctrl+q")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--capture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.capture:
        run_capture_window(args.capture)
        return 0
    if args.workdir is None:
        parser.error("--workdir is required")

    env = {k: v for k, v in os.environ.items() if k not in ("XDG_CURRENT_DESKTOP", "WAYLAND_DISPLAY")}
    capture = Capture(args.workdir)
    try:
        for phase in (x11_phase, gnome_phase, override_phase, control_phase):
            print(f"== {phase.__name__} ==", flush=True)
            phase(capture, args.workdir, env)
    except Exception:
        for log in sorted(args.workdir.glob("deckd-*.log")):
            print(f"--- tail of {log.name} ---")
            print("\n".join(log.read_text(errors="replace").splitlines()[-40:]))
        raise
    finally:
        capture.close()
        print("\n".join(["", "summary:", *results]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
