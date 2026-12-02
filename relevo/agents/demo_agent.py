"""Stand-in engine: applies prepared changes so the chain can be tried without any model.

It reads the brief, finds the ticket and the station, and applies the next
prepared step for them from ``.relevo-demo.json`` at the root of the repository:

    {"DEMO-17": {"trabajo": [{"files": {"app.py": "..."}, "commit": "..."}], "arreglar": [...]}}

Each run consumes one step (the count lives in ``.git/relevo-demo-state.json``).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REVIEW_EXAMPLE = "Trata también el lote vacío"
EMPTY_INPUT_CASES = {
    "tests/test_count.py": ("from app import count_fields", "count_fields('')", "0"),
    "tests/test_codes.py": ("from demo_utils import normalized_codes", "normalized_codes('')", "[]"),
    "tests/test_batch.py": ("from batch import build_batch", "build_batch('')", "{'codes': []}"),
}


def review_empty_input(brief):
    request = json.loads(brief.splitlines()[-1])
    if request["comentario"].strip().rstrip(".!?").casefold() != REVIEW_EXAMPLE.casefold():
        print(f"Este motor de muestra admite la petición «{REVIEW_EXAMPLE}» en los ejemplos de lote.")
        return 1
    for marker, (imports, call, expected) in EMPTY_INPUT_CASES.items():
        if Path(marker).is_file():
            test = Path("tests/test_empty_input.py")
            if test.exists():
                print("Esta propuesta ya incluye un archivo tests/test_empty_input.py.")
                return 1
            test.write_text(f"import unittest\n{imports}\n\n\nclass EmptyInputTest(unittest.TestCase):\n"
                            f"    def test_empty_input(self):\n        self.assertEqual({call}, {expected})\n",
                            encoding="utf-8")
            print("Añadida una prueba de regresión para la entrada vacía.")
            return 0
    print("Esta ficha de demostración no incluye un ejercicio de lote vacío.")
    return 1


def main(brief_path: str) -> int:
    brief = Path(brief_path).read_text(encoding="utf-8")
    ticket = (re.search(r"^Ticket: (\S+)", brief, re.M) or [None, ""])[1]
    station = (re.search(r"^Station: (\S+)", brief, re.M) or [None, ""])[1]
    plan_file = Path(".relevo-demo.json")
    if not plan_file.exists():
        print("No prepared changes in this repository.")
        return 1
    plans = json.loads(plan_file.read_text(encoding="utf-8"))
    title = re.search(r"^You are working on ticket [^:]+: (.+)$", brief, re.M)
    plan = plans.get(ticket) or (plans.get(title.group(1)) if title else None) or {}
    steps = plan.get(station) or []
    if station == "corregir_revision" and not steps:
        return review_empty_input(brief)
    private = subprocess.check_output(["git","rev-parse","--absolute-git-dir"],text=True).strip()
    state_file = Path(private) / "relevo-demo-state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    key = f"{ticket}/{station}"
    n = state.get(key, 0)
    if station == "revisar":
        step = steps[min(n, len(steps) - 1)] if steps else {"say": "No defects found.", "verdict": "APPROVE"}
        print(step.get("say", ""))
        print("VERDICT: " + step.get("verdict", "APPROVE"))
        state[key] = n + 1
        state_file.write_text(json.dumps(state))
        return 0
    if n >= len(steps):
        print(f"Nothing left to do for {key}.")
        return 0
    step = steps[n]
    for name, text in (step.get("files") or {}).items():
        f = Path(name)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8", newline="\n")
        print(f"edited {name}")
    state[key] = n + 1
    state_file.write_text(json.dumps(state))
    print(step.get("say", "Done."))
    print("COMMIT: " + step.get("commit", "Apply the change"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
