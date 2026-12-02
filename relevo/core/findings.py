"""Security findings in one normalized shape, compared against a baseline.

A finding is a dict: id, tool, rule, severity, title, file, line, package, fix.
``id`` is a fingerprint that survives line shifts, so the same problem in the
base branch and in the work branch compares equal and only what the branch
introduces is shown.
"""
from __future__ import annotations

import hashlib
import re
import time

SEVERITIES = ["critical", "high", "medium", "low", "info"]
_ALIASES = {
    "blocker": "critical", "critical": "critical", "error": "high", "major": "high", "high": "high",
    "warning": "medium", "moderate": "medium", "medium": "medium", "minor": "low", "low": "low",
    "note": "info", "info": "info", "none": "info",
}


def severity(value) -> str:
    return _ALIASES.get(str(value or "").strip().lower(), "medium")


def fingerprint(tool: str, rule: str, file: str = "", anchor: str = "") -> str:
    raw = "|".join([tool or "", rule or "", (file or "").replace("\\", "/"), re.sub(r"\s+", " ", anchor or "").strip()])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def make(tool: str, rule: str, sev: str, title: str, file: str = "", line: int = 0,
         package: str = "", fix: str = "", anchor: str = "") -> dict:
    return {
        "id": fingerprint(tool, rule, file, anchor or package or title),
        "tool": tool, "rule": rule, "severity": severity(sev), "title": title,
        "file": (file or "").replace("\\", "/"), "line": int(line or 0), "package": package, "fix": fix,
    }


def compare(head: list[dict], base: list[dict] | None) -> dict:
    """Split head findings into new (introduced) and inherited (already in base)."""
    base_ids = {f["id"] for f in (base or [])}
    head_ids = {f["id"] for f in head}
    new = [f for f in head if f["id"] not in base_ids]
    inherited = [f for f in head if f["id"] in base_ids]
    fixed = [f for f in (base or []) if f["id"] not in head_ids]
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    new.sort(key=lambda f: (rank.get(f["severity"], 9), f["file"], f["line"]))
    return {"new": new, "inherited": inherited, "fixed": fixed, "has_base": base is not None}


def gate(new: list[dict], block_on: list[str], exceptions: dict | None = None, now: float | None = None) -> dict:
    """Which new findings block promotion. Exceptions expire."""
    now = now or time.time()
    exceptions = exceptions or {}
    blocking, excepted = [], []
    for f in new:
        if f["severity"] not in block_on:
            continue
        ex = exceptions.get(f["id"])
        if ex and (not ex.get("until") or ex["until"] > now):
            excepted.append(f)
        else:
            blocking.append(f)
    return {"blocked": bool(blocking), "blocking": blocking, "excepted": excepted}


def summary_line(cmp: dict, g: dict) -> str:
    counts: dict[str, int] = {}
    for f in cmp["new"]:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    if not cmp["new"]:
        text = "Sin hallazgos nuevos respecto a la base."
    else:
        names = {"critical": "críticos", "high": "altos", "medium": "medios", "low": "bajos", "info": "informativos"}
        parts = [f"{counts[s]} {names[s]}" for s in SEVERITIES if counts.get(s)]
        text = "Hallazgos nuevos de esta rama: " + ", ".join(parts) + "."
    if cmp["fixed"]:
        text += f" Corregidos de la base: {len(cmp['fixed'])}."
    if g["excepted"]:
        text += f" Con excepción vigente: {len(g['excepted'])}."
    if not cmp["has_base"]:
        text += " (Sin informe de la base: todo cuenta como nuevo.)"
    return text


# -- local secret detector ---------------------------------------------------
_SECRET_RULES = [
    ("clave-privada", "critical", "Clave privada en el código", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("aws-access-key", "critical", "Clave de acceso de AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token-github", "critical", "Token de GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("token-slack", "high", "Token de Slack", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("jwt", "high", "Token JWT en el código", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("credencial-en-claro", "high", "Credencial escrita en claro",
     re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token|contrasena)\b\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]")),
]
_PLACEHOLDER = re.compile(r"(?i)(example|changeme|placeholder|xxxx|\*\*\*|<.*>|\$\{.*\}|your[_-]|dummy|test)")


def scan_added_lines(added: list[tuple[str, int, str]]) -> list[dict]:
    """``added`` is (file, line number, text) for every line the branch adds."""
    out = []
    for file, line, text in added:
        for rule, sev, title, rx in _SECRET_RULES:
            m = rx.search(text)
            if not m:
                continue
            value = m.group(1) if m.groups() else m.group(0)
            if rule == "credencial-en-claro" and _PLACEHOLDER.search(value):
                continue
            out.append(make("secretos", rule, sev, title, file, line,
                            fix="Sacar el valor a la configuración o al gestor de secretos y rotarlo.",
                            anchor=hashlib.sha1(value.encode()).hexdigest()[:10]))
            break
    return out
