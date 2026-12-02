"""Coding agents the chain can hand work to.

An engine is data in the team profile. Three kinds:

* ``cli``  – any agent with a non-interactive command line (GitHub Copilot CLI in
  programmatic mode, and others). The brief is written to a file and the command
  receives a one-line prompt pointing at it, so quoting never breaks.
* ``acp``  – an agent that speaks the Agent Client Protocol over stdio (Copilot CLI
  with ``--acp``). Permission requests are answered here from the deny list.
* ``demo`` – applies prepared changes; exists to try the chain without spending anything.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DENY = ["git push", "git commit", "git merge", "git rebase", "git reset --hard", "gh pr", "rm -rf /"]

BUILTIN: dict[str, dict] = {
    "copilot-vscode": {"kind": "cli", "label": "GitHub Copilot · modelo conectado en VS Code",
                       "argv": [sys.executable, "-m", "relevo.copilot.worker", "{brief}"],
                       "model_flag": "{model}"},
    "copilot": {
        "kind": "cli", "label": "GitHub Copilot (CLI)",
        "argv": ["copilot", "-p", "{prompt}", "-s", "--no-ask-user", "--allow-tool=write,read",
                 "--available-tools=view,glob,grep,edit,create,apply_patch", "--add-dir={brief_dir}"],
        "model_flag": "--model={model}",
    },
    "copilot-acp": {"kind": "acp", "label": "GitHub Copilot (ACP)", "argv": ["copilot", "--acp", "--stdio","--available-tools=view,glob,grep,edit,create,apply_patch"], "model_flag": "--model={model}"},
    "claude": {"kind": "cli", "label": "Claude Code",
               "argv": ["claude", "-p", "{prompt}", "--permission-mode", "acceptEdits", "--add-dir", "{brief_dir}",
                        "--allowedTools", "Read,Edit,Write,Glob,Grep,Bash(python:*),Bash(git status:*),Bash(git diff:*)"],
               "model_flag": "--model={model}"},
    "codex": {"kind": "cli", "label": "Codex", "argv": ["codex", "exec", "--full-auto", "{prompt}"], "model_flag": "--model={model}"},
    "demo": {"kind": "cli", "label": "Motor de demostración (cambios preparados)",
             "argv": [sys.executable, "-m", "relevo.agents.demo_agent", "{brief}"]},
}


class EngineError(Exception):
    pass


def catalog(profile_engines: dict | None) -> dict[str, dict]:
    out = {k: dict(v) for k, v in BUILTIN.items()}
    for name, cfg in (profile_engines or {}).items():
        out[name] = {**out.get(name, {}), **cfg}
    return out


def available(cfg: dict) -> bool:
    if "relevo.copilot.worker" in cfg["argv"]:
        from ..copilot.worker import connected
        return connected()
    exe = cfg["argv"][0]
    return exe == sys.executable or shutil.which(exe) is not None


def _command(argv: list[str]) -> list[str]:
    exe = shutil.which(argv[0]) or argv[0]
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", exe, *argv[1:]]              # npm shims are batch files
    if os.name == "nt" and exe.lower().endswith(".ps1"):
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *argv[1:]]
    return [exe, *argv[1:]]


def run(cfg: dict, brief: str, cwd: str, on_line=None, timeout: float = 1800, model: str = "", stop: threading.Event | None = None,
        env: dict | None = None) -> dict:
    """Runs one turn of the engine in ``cwd``. Returns {"ok", "exit", "output", "seconds"}."""
    on_line = on_line or (lambda s: None)
    if model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,159}",model):
        raise EngineError("El identificador del modelo contiene caracteres no admitidos.")
    tmp = Path(tempfile.mkdtemp(prefix="relevo-encargo-"))
    brief_file = tmp / "encargo.md"
    brief_file.write_text(brief, encoding="utf-8")
    prompt = f"Read the task brief in the file {brief_file} and carry it out in the current repository."
    fill = lambda a: a.format(prompt=prompt, brief=str(brief_file), brief_dir=str(tmp), cwd=cwd, model=model)
    argv = [fill(a) for a in cfg["argv"]]
    review = bool(re.search(r"^Station: (?:revisar|review)$",brief,re.M))
    if review and argv[0]=="copilot":
        argv = ["--available-tools=view,glob,grep" if a.startswith("--available-tools=") else a for a in argv]
    if model and cfg.get("model_flag"):
        argv.append(fill(cfg["model_flag"]))
    started = time.time()
    try:
        if cfg.get("kind") == "acp":
            out = _run_acp(_command(argv), brief, cwd, on_line, timeout, stop, env, cfg.get("deny") or DENY)
        else:
            out = _run_cli(_command(argv), cwd, on_line, timeout, stop, env)
    except FileNotFoundError:
        raise EngineError(f"No se encuentra «{cfg['argv'][0]}» en este puesto.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out["seconds"] = round(time.time() - started, 1)
    return out


def _spawn(argv, cwd, env, stdin=subprocess.DEVNULL):
    root = str(Path(__file__).resolve().parents[2])
    # Embedded Python ignores PYTHONPATH. Its two bundled workers are
    # standalone scripts and must still run in the card's Git worktree.
    if (sys.flags.isolated and len(argv) >= 3 and argv[:2] == [sys.executable, "-m"] and
            argv[2] in ("relevo.copilot.worker", "relevo.agents.demo_agent")):
        worker = Path(root, *argv[2].split(".")).with_suffix(".py")
        argv = [sys.executable, "-I", "-X", "utf8", "-B", str(worker), *argv[3:]]
    full = {**os.environ, **(env or {}), "PYTHONIOENCODING": "utf-8"}
    full["PYTHONPATH"] = root + os.pathsep + full.get("PYTHONPATH", "")
    return subprocess.Popen(argv, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=full,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _watchdog(proc, timeout, stop):
    def watch():
        end = time.time() + timeout
        while proc.poll() is None:
            if time.time() > end or (stop is not None and stop.is_set()):
                proc.kill()
                return
            time.sleep(0.3)
    threading.Thread(target=watch, daemon=True).start()


def _run_cli(argv, cwd, on_line, timeout, stop, env) -> dict:
    proc = _spawn(argv, cwd, env)
    _watchdog(proc, timeout, stop)
    tail = ""
    with proc.stdout as stream:
        for raw in iter(lambda: stream.readline(16000), b""):
            line = raw.decode("utf-8", "replace").rstrip()
            tail = (tail + line + "\n")[-12000:]
            on_line(line)
    code = proc.wait()
    return {"ok": code == 0, "exit": code, "output": tail.rstrip()}


def _run_acp(argv, brief, cwd, on_line, timeout, stop, env, deny) -> dict:
    proc = _spawn(argv, cwd, env, stdin=subprocess.PIPE)
    _watchdog(proc, timeout, stop)
    text: list[str] = []
    ids = iter(range(1, 10_000))

    def send(msg):
        proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def request(method, params):
        rid = next(ids)
        send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            raw = proc.stdout.readline()
            if not raw:
                raise EngineError("El agente cerró la conexión.")
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if msg.get("id") == rid and "method" not in msg:
                if "error" in msg:
                    raise EngineError(str(msg["error"].get("message", msg["error"]))[:300])
                return msg.get("result") or {}
            incoming(msg)

    def incoming(msg):
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "session/update":
            up = params.get("update") or {}
            kind = up.get("sessionUpdate")
            if kind == "agent_message_chunk" and (up.get("content") or {}).get("type") == "text":
                text.append(up["content"]["text"])
                for line in up["content"]["text"].splitlines():
                    if line.strip():
                        on_line(line)
            elif kind == "tool_call":
                on_line("· " + str(up.get("title") or up.get("kind") or "herramienta"))
        elif method == "session/request_permission":
            call = params.get("toolCall") or {}
            what = (str(call.get("title", "")) + " " + json.dumps(call.get("rawInput") or {})).lower()
            allowed_kinds = {"read","search"} if re.search(r"^Station: (?:revisar|review)$",brief,re.M) else {"read","search","edit"}
            refuse = call.get("kind") not in allowed_kinds or any(d in what for d in deny)
            want = ("reject_once", "reject_always") if refuse else ("allow_once", "allow_always")
            opt = next((o for o in params.get("options") or [] if o.get("kind") in want), None)
            if refuse:
                on_line("· denegado: " + str(call.get("title", ""))[:120])
            send({"jsonrpc": "2.0", "id": msg["id"],
                  "result": {"outcome": {"outcome": "selected", "optionId": opt["optionId"]} if opt else {"outcome": "cancelled"}}})
        elif "id" in msg and method:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}})

    try:
        request("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}}})
        session = request("session/new", {"cwd": cwd, "mcpServers": []})["sessionId"]
        result = request("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": brief}]})
        reason = result.get("stopReason", "")
        return {"ok": reason == "end_turn", "exit": 0 if reason == "end_turn" else 1, "output": "".join(text)[-12000:], "stop": reason}
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
