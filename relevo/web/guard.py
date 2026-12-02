"""HTTP capabilities of the local workstation, read-only browser and trusted sync peer."""
import secrets

SYNC_ROUTES = {("GET","/api/sync/authors"), ("GET","/api/sync/events"), ("POST","/api/sync/events")}
PUBLIC_ASSETS = {"/", "/index.html", "/shared-reader.js", "/shared-reader.css"}


def _same(value, expected):
    return bool(expected and isinstance(value, str) and secrets.compare_digest(value.encode(), expected.encode()))


def check_request(headers, allowed_hosts, *, shared=False, key="", sync_key="", api=True, path="/api/state", method="GET"):
    host = headers.get("Host","")
    if host not in allowed_hosts:
        return 403,"Dirección del servidor desconocida."
    origin = headers.get("Origin")
    if origin and origin != "http://" + host:
        return 403,"Origen de solicitud desconocido."
    if not shared:
        return None
    if not api and method == "GET" and path in PUBLIC_ASSETS:
        return None
    reader = _same(headers.get("X-Relevo-Key",""), key)
    peer = _same(headers.get("X-Relevo-Sync-Key",""), sync_key)
    if reader and method == "GET" and path == "/api/state":
        return None
    if peer and (method, path) in SYNC_ROUTES:
        return None
    if reader or peer:
        return 403,"Esta invitación no concede esa operación. Trabaja desde tu propio puesto."
    if not api:
        return 403,"Este recurso pertenece al puesto local."
    return 401,"Se necesita una invitación válida para esta operación."
