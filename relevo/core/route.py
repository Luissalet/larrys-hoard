"""The route of a card: which steps it has and which are done.

Pure function over the record and the team profile. A package ``relevo.rules``
exposing ``ruta(record, perfil)`` replaces it when present.
"""
from __future__ import annotations

from .profile import Profile


def route(r: dict, profile: Profile) -> dict:
    comp = profile.component(r["component"])
    target = profile.target(r)
    needs_integration = bool(comp) and "@integration" in (comp["first_pr_base"], comp.get("merge_first", ""))
    vuln = r["kind"] == "Vulnerabilidad"
    where = target or "la rama de integración confirmada"
    steps = [
        ("ticket", "Ticket", "Busca la historia en el planning o en Jira. Si falta, créala y registra el ID.", bool(r["ticket"])),
        ("component", "Ruta del componente", "Confirma repositorio y tipo de componente.", bool(r["repo"] and comp)),
    ]
    if needs_integration:
        steps.append(("integration", "Rama de integración", "Comprueba en el remoto el nombre exacto de la rama de integración.", bool(r["integration"])))
    if vuln:
        steps.append(("alert", "Alerta identificada", "Registra la alerta y la dependencia o el archivo afectado.", bool(r["alert"] and r["package"])))
    base = profile["branch"]["base"]
    branch_hint = f"Crea la rama desde {base} actualizado" + (f" e incorpora {where}." if comp and comp.get("merge_first") else ".")
    chain = profile.promotion(r)
    promo = ("Valida en " + chain[0] + " y promueve a " + " y después a ".join(chain[1:]) + "." if len(chain) > 1 else "Sigue el circuito de release.") + " Anota la evidencia."
    steps.extend([
        ("branch", "Rama de trabajo", branch_hint, profile.ticket_in_branch(r["ticket"], r["branch"])),
        ("pr", "Primera PR", f"Abre la PR con base {where} y comprueba la base.", bool(r["pr"] and target and r["base"] == target)),
        ("ci", "Validación", "Comprueba revisiones y checks y vincula el resultado al commit actual de la PR.",
         r["ci"] == "En verde" and bool(r["evidence"] and r["head"]) and r["head"] == r["tested"]),
        ("promotion", "Promoción", promo, bool(r["promotion"])),
    ])
    if vuln:
        steps.append(("scan", "Cierre de alerta", "Comprueba el cierre de la alerta tras el escaneo de la rama por defecto y registra la evidencia.", bool(r["scan"])))
    pending = next((s for s in steps if not s[3]), None)
    wrong_base = bool(r["pr"] and target and r["base"] and r["base"] != target)
    blocked = bool(r["blocker"] or r["ci"] == "Fallidos" or wrong_base)
    if blocked:
        status = "Bloqueada"
        action = r["blocker"] or (f"Revisa la base observada y encauza la PR hacia {target}." if wrong_base else "Revisa el check fallido y registra su resultado.")
    elif not pending:
        status, action = "Completada", "Actualiza la historia y comparte el cierre con el equipo."
    else:
        status = "Por preparar" if pending[0] in ("ticket", "component", "integration", "alert") else "En curso"
        action = pending[2]
    return {"status": status, "action": action, "target": target, "steps": steps,
            "branchHint": profile.branch_hint(r) if (r["repo"] and target) else ""}


def resolve():
    try:
        from relevo.rules import ruta  # type: ignore
        return lambda r, p: ruta(r, p.data)
    except Exception:
        return route
