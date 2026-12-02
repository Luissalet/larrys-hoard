"""MCP server over stdio for coding agents. No dependencies.

Answers are a few lines on purpose: an agent asks what is next on a story and
gets the step and the exact text to use, instead of reading the ticket, the
planning and the repository to work it out.

    python -m relevo.mcp.server --data <carpeta local> --team <carpeta compartida> --as "<nombre>"
"""
from __future__ import annotations

import argparse
import json
import sys

from ..core.service import NotFound, Service

TOOLS = [
    ("relevo_mis_historias", "Historias de una persona con su estado y el siguiente paso de cada una.",
     {"persona": {"type": "string", "description": "Por defecto, quien ejecuta el servidor."}}, []),
    ("relevo_ficha", "Estado de una historia: pasos hechos y pendientes, avisos de lo que no cuadra y hallazgos que bloquean.",
     {"ticket": {"type": "string"}}, ["ticket"]),
    ("relevo_textos", "Texto listo para usar, generado sin modelo: rama, commit, pr, ticket o relevo.",
     {"ticket": {"type": "string"}, "tipo": {"type": "string", "enum": ["rama", "commit", "pr", "ticket", "relevo"]}}, ["ticket", "tipo"]),
    ("relevo_poner_al_dia", "Lee git, el informe y el planning de este puesto y devuelve lo que queda por escribir fuera.",
     {"ticket": {"type": "string"}}, ["ticket"]),
    ("relevo_daily", "Resumen de daily de una persona a partir del registro del equipo.",
     {"persona": {"type": "string"}}, []),
    ("relevo_buscar", "Busca texto en la biblioteca, las reglas y las historias. Devuelve un máximo de ocho coincidencias.",
     {"consulta": {"type": "string"}}, ["consulta"]),
    ("relevo_documento", "Lee un fragmento de una nota compartida, sin abrir su enlace externo.",
     {"id": {"type": "string"}, "desde": {"type": "integer", "minimum": 0}}, ["id"]),
]


class Tools:
    def __init__(self, service: Service):
        self.s = service

    def _find(self, ticket: str) -> dict:
        ticket = (ticket or "").strip().upper()
        for v in self.s.state()["cards"]:
            if v["effective"]["ticket"] == ticket or v["id"] == ticket.lower():
                return v
        raise NotFound(f"No hay ficha para {ticket}.")

    def relevo_mis_historias(self, persona: str = "") -> str:
        who = (persona or self.s.author).casefold()
        rows = [f"{v['effective']['ticket'] or '(sin ticket)'} · {v['flow']['status']} · {v['effective']['title']} → {v['flow']['action']}"
                for v in self.s.state()["cards"] if v["effective"]["owner"].casefold() == who and v["flow"]["status"] != "Completada"]
        return "\n".join(rows) or "Sin historias abiertas."

    def relevo_ficha(self, ticket: str) -> str:
        v = self._find(ticket)
        r, f = v["effective"], v["flow"]
        lines = [f"{r['ticket'] or '(sin ticket)'} · {r['title']} · {f['status']} · {r['owner']} · rev {v['rev']}",
                 f"Repositorio: {r['repo'] or '?'} ({r['component']}) · rama: {r['branch'] or f['branchHint'] or '?'} · base de la PR: {f['target'] or '?'}",
                 "Pasos: " + ", ".join(("✓ " if s["done"] else "· ") + s["label"] for s in f["steps"]),
                 f"Siguiente: {f['action']}"]
        lines += [f"Aviso: {d['text']}" for d in v["drift"]]
        for b in (v["observed"].get("scan") or {}).get("blocking", [])[:5]:
            lines.append(f"Bloquea: {b['title']} ({b['file']}:{b['line']}) [{b['rule']}]")
        return "\n".join(lines)

    def relevo_textos(self, ticket: str, tipo: str) -> str:
        v = self._find(ticket)
        t = self.s.texts(v["id"])
        return {"rama": t["branch"], "commit": t["commit"], "pr": t["pr_title"] + "\n\n" + t["pr_body"],
                "ticket": t["ticket_comment"], "relevo": t["handoff"]}[tipo]

    def relevo_poner_al_dia(self, ticket: str) -> str:
        v = self.s.plan(self._find(ticket)["id"])
        todo = [s for s in v["steps"] if s["state"] in ("pending", "manual", "failed")]
        head = f"{v['flow']['status']} · siguiente: {v['flow']['action']}"
        return "\n".join([head] + [f"- {s['title']} ({'a mano' if s['mode'] == 'manual' else 'automático'}): {s['preview'].splitlines()[0]}" for s in todo]) \
            if todo else head + "\nNada pendiente de escribir fuera."

    def relevo_daily(self, persona: str = "") -> str:
        return self.s.daily(persona)["text"]

    def relevo_buscar(self, consulta: str) -> str:
        from ..core.search import search
        result = search(self.s, consulta)
        return "\n".join(f"{hit['kind']} {hit['id']} · {hit['title']} · {hit['detail'][:140]}"
                         for hit in result["items"][:8]) or "Sin resultados."

    def relevo_documento(self, id: str, desde: int = 0) -> str:
        from ..core.knowledge import Knowledge
        if type(desde) is not int or desde < 0:
            raise ValueError("Indica una posición entera desde cero.")
        doc = Knowledge(self.s).get(id)
        body = doc["body"]
        end = min(desde + 2000, len(body))
        parts = [doc["title"], doc["url"], body[desde:end]]
        if end < len(body):
            parts.append(f"Continúa con desde={end}.")
        return "\n".join(part for part in parts if part)


def handle(tools: Tools, msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                  "serverInfo": {"name": "relevo", "version": "0.1"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r}}
                            for n, d, p, r in TOOLS]}
    elif method == "tools/call":
        name = params.get("name", "")
        try:
            if name not in {t[0] for t in TOOLS}:
                raise ValueError(f"Herramienta desconocida: {name}")
            text, err = getattr(tools, name)(**(params.get("arguments") or {})), False
        except (NotFound, ValueError, KeyError, TypeError) as e:
            text, err = str(e), True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif mid is None:
        return None                                    # notifications need no answer
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Método desconocido: {method}"}}
    return None if mid is None else {"jsonrpc": "2.0", "id": mid, "result": result}


def main(argv=None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", required=True)
    p.add_argument("--team")
    p.add_argument("--as", dest="name", default="")
    a = p.parse_args(argv)
    tools = Tools(Service(a.data, a.team, a.name))
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            out = handle(tools, json.loads(line.decode("utf-8")))
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON no válido"}}
        if out is not None:
            sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
