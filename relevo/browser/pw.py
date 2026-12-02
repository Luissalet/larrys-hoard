"""Browser automation for what has no API on this workstation. Optional.

Uses Playwright when the package is installed, driving the browser the machine
already has (Edge or Chrome) with a profile of its own, so the person signs in
once and the session stays. Nothing is downloaded: no bundled browser.

Three uses:
* **captures** – a screenshot of a page as evidence on a card;
* **recipes** – short step lists a team writes in its profile for things done by
  hand today (fill the planning sheet online, open the "create story" link…);
* **checks** – any project test that needs a browser runs as a normal check command.

A recipe is a list of steps, each a one-key object:
``{"goto": url}``, ``{"click": selector}``, ``{"fill": [selector, text]}``, ``{"type": text}``,
``{"press": key}``, ``{"wait": selector}``, ``{"pause": seconds}``, ``{"read": [selector, name]}``,
``{"expect": [selector, text]}``, ``{"screenshot": name}``. Texts may use ``{ticket}``-style variables.
"""
from __future__ import annotations

import importlib.util
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from pathlib import Path

CHANNELS = {
    "msedge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
               "/usr/bin/microsoft-edge", "/Applications/Microsoft Edge.app"],
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
               "/usr/bin/google-chrome", "/Applications/Google Chrome.app"],
}

# Ready-made recipes. A team profile can add its own under "browser_recipes" or replace these.
BUILTIN = {
    # An online spreadsheet with a name box: jump to the cell, type, confirm, and read it back from the formula bar.
    "hoja_en_linea": [
        {"goto": "{url}"}, {"wait": "#t-name-box"}, {"click": "#t-name-box"}, {"type": "{cell}"}, {"press": "Enter"},
        {"type": "{value}"}, {"press": "Enter"}, {"click": "#t-name-box"}, {"type": "{cell}"}, {"press": "Enter"},
        {"pause": 0.6}, {"screenshot": "planning-{cell}"},
    ],
}


class BrowserError(Exception):
    pass


def installed() -> bool:
    return importlib.util.find_spec("playwright") is not None


def channels() -> list[str]:
    return [name for name, paths in CHANNELS.items() if any(os.path.exists(p) for p in paths) or shutil.which(name)]


def status() -> dict:
    version = ""
    if installed():
        try:
            from importlib.metadata import version as v
            version = v("playwright")
        except Exception:
            pass
    return {"installed": installed(), "version": version, "channels": channels(), "running": _WORKER is not None and _WORKER.alive()}


def install() -> str:
    """Installs the Python package only, through whatever package index the machine is configured for. No browser download."""
    p = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "playwright"], capture_output=True, text=True, timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise BrowserError("No se pudo instalar: " + (p.stderr or p.stdout).strip().splitlines()[-1][:240])
    importlib.invalidate_caches()
    return "Playwright instalado. Usa el navegador que ya tiene este puesto."


class _Worker:
    """One thread owns the browser: Playwright's synchronous API must stay on the thread that started it."""

    def __init__(self, profile_dir: Path, channel: str, headless: bool):
        self.profile_dir, self.channel, self.headless = profile_dir, channel, headless
        self.jobs: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.ready = threading.Event()
        self.error = ""
        self.thread.start()

    def alive(self) -> bool:
        return self.thread.is_alive() and not self.error

    def _run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                self.profile_dir.mkdir(parents=True, exist_ok=True)
                ctx = p.chromium.launch_persistent_context(str(self.profile_dir), channel=self.channel, headless=self.headless,
                                                           viewport={"width": 1360, "height": 900})
                self.ready.set()
                while True:
                    job = self.jobs.get()
                    if job is None:
                        break
                    fn, box = job
                    try:
                        box["result"] = fn(ctx)
                    except Exception as e:
                        box["error"] = f"{type(e).__name__}: {str(e).splitlines()[0][:240]}"
                    box["done"].set()
                ctx.close()
        except Exception as e:
            self.error = f"{type(e).__name__}: {str(e).splitlines()[0][:240]}"
            self.ready.set()

    def call(self, fn, timeout: float = 120):
        box = {"done": threading.Event()}
        self.jobs.put((fn, box))
        if not box["done"].wait(timeout):
            raise BrowserError("El navegador no respondió a tiempo.")
        if "error" in box:
            raise BrowserError(box["error"])
        return box["result"]

    def close(self) -> None:
        self.jobs.put(None)


_WORKER: _Worker | None = None
_LOCK = threading.Lock()


def _worker(data_dir, channel: str = "", headless: bool = False) -> _Worker:
    global _WORKER
    with _LOCK:
        directory = (Path(data_dir) / "navegador").resolve()
        if (_WORKER is not None and _WORKER.alive() and _WORKER.headless == headless
                and _WORKER.profile_dir == directory and (not channel or _WORKER.channel == channel)):
            return _WORKER
        if _WORKER is not None:
            _WORKER.close()
            _WORKER.thread.join(10)
            if _WORKER.thread.is_alive():
                raise BrowserError("El navegador sigue ocupado. Inténtalo de nuevo cuando termine.")
        if not installed():
            raise BrowserError("Playwright no está instalado en este puesto. Instálalo desde «Conexiones».")
        available = channels()
        channel = channel or (available[0] if available else "")
        if not channel:
            raise BrowserError("No se encuentra Edge ni Chrome en este puesto.")
        w = _Worker(directory, channel, headless)
        w.ready.wait(60)
        if w.error:
            raise BrowserError("No se pudo abrir el navegador: " + w.error)
        _WORKER = w
        return w


def close() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None:
            _WORKER.close()
            _WORKER = None


def _page(ctx):
    return ctx.pages[0] if ctx.pages else ctx.new_page()


def open_url(data_dir, url: str, channel: str = "") -> str:
    """Opens a page in the visible browser of Larry's Hoard, e.g. to sign in once."""
    def go(ctx):
        page = _page(ctx)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.bring_to_front()
        return page.title()
    return _worker(data_dir, channel, headless=False).call(go)


def read_jira_json(data_dir, url):
    """Read an authenticated Jira resource in the workstation's dedicated browser."""
    from ..connectors._http import ConnectorError
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ConnectorError("Configura una dirección HTTPS de Jira sin credenciales.")
    def read(ctx):
        page = ctx.new_page()
        try:
            response = page.goto(url, wait_until="commit", timeout=25000)
            if not response:
                return None, 0
            actual = urlsplit(response.url)
            if (actual.scheme, actual.netloc, actual.path) != (parsed.scheme, parsed.netloc, parsed.path):
                return None, 401
            if not response.ok or "json" not in response.headers.get("content-type", "").lower():
                return None, response.status
            return response.json(), response.status
        finally:
            page.close()
    try:
        data, status = _worker(data_dir, headless=False).call(read)
    except BrowserError as exc:
        raise ConnectorError("No se pudo leer Jira con el navegador del puesto. Reabre Jira desde Conexiones.") from exc
    if isinstance(data, dict):
        return data
    raise ConnectorError(f"Jira no devolvió datos de la API (HTTP {status}). Comprueba la sesión y el acceso al proyecto.", status)


def capture(data_dir, url: str, out_file, full_page: bool = True, headless: bool = True, channel: str = "") -> dict:
    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    def go(ctx):
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=45000)
            page.screenshot(path=str(out_file), full_page=full_page)
            return {"title": page.title(), "url": page.url, "file": str(out_file)}
        finally:
            page.close()
    return _worker(data_dir, channel, headless=headless).call(go)


def run_recipe(data_dir, steps: list[dict], variables: dict, shots_dir, headless: bool = False, channel: str = "") -> dict:
    """Runs a step list. Returns {"read": {...}, "shots": [...], "steps": n}. Stops at the first step that fails, saying which."""
    fill = lambda s: str(s).format(**variables)
    shots_dir = Path(shots_dir)

    def go(ctx):
        page = _page(ctx)
        read, shots = {}, []
        for n, step in enumerate(steps, 1):
            (verb, arg), = step.items()
            try:
                if verb == "goto":
                    page.goto(fill(arg), wait_until="domcontentloaded", timeout=45000)
                elif verb == "click":
                    page.click(fill(arg), timeout=15000)
                elif verb == "fill":
                    page.fill(fill(arg[0]), fill(arg[1]), timeout=15000)
                elif verb == "type":
                    page.keyboard.type(fill(arg))
                elif verb == "press":
                    page.keyboard.press(fill(arg))
                elif verb == "wait":
                    page.wait_for_selector(fill(arg), timeout=30000)
                elif verb == "pause":
                    time.sleep(float(arg))
                elif verb == "read":
                    el = page.wait_for_selector(fill(arg[0]), timeout=15000)
                    read[arg[1]] = (el.input_value() if el.evaluate("e => 'value' in e") else el.inner_text()).strip()
                elif verb == "expect":
                    el = page.wait_for_selector(fill(arg[0]), timeout=15000)
                    got = (el.input_value() if el.evaluate("e => 'value' in e") else el.inner_text()).strip()
                    if fill(arg[1]) not in got:
                        raise BrowserError(f"se esperaba «{fill(arg[1])}» y hay «{got[:80]}»")
                elif verb == "screenshot":
                    shots_dir.mkdir(parents=True, exist_ok=True)
                    f = shots_dir / (fill(arg).replace("/", "-") + ".png")
                    page.screenshot(path=str(f))
                    shots.append(str(f))
                else:
                    raise BrowserError(f"paso desconocido «{verb}»")
            except Exception as e:
                raise BrowserError(f"Paso {n} ({verb}): {str(e).splitlines()[0][:200]}")
        return {"read": read, "shots": shots, "steps": len(steps), "url": page.url}
    return _worker(data_dir, channel, headless=headless).call(go, timeout=300)


def selftest(service) -> dict:
    """Opens a blank page in the installed browser without showing a window, and reads it back."""
    if not installed():
        return {"ok": False, "detail": "Playwright no está instalado."}
    try:
        out = run_recipe(service.data, [{"goto": "data:text/html,<title>ok</title><p id=x>listo</p>"}, {"read": ["#x", "texto"]}], {},
                         service.data / "evidencias", headless=True)
        return {"ok": out["read"].get("texto") == "listo", "detail": f"Navegador del puesto ({_WORKER.channel}) manejado correctamente."}
    except BrowserError as e:
        return {"ok": False, "detail": str(e)}
    finally:
        close()
