"""python -m relevo serve | demo"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser
from pathlib import Path

from .core.service import Service
from .web.server import Watcher, make_server


def _home() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Relevo"


def _private_ip() -> str:
    import ipaddress
    import socket
    for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
        a = ipaddress.ip_address(ip)
        if a.is_private and not a.is_loopback:
            return ip
    return ""


def serve(a) -> None:
    service = Service(a.data or _home() / "puesto", a.team or None, a.name or "", a.profile or "")
    host = "127.0.0.1"
    if a.share:
        host = a.bind or _private_ip()
        if not host:
            sys.exit("No se encontró una IP de red privada. Indícala con --bind.")
    public = make_server(service, host, a.port, True, persist_invites=True) if a.share else None
    try:
        local = make_server(service, "127.0.0.1", 0 if public else a.port)
    except Exception:
        if public:
            public.server_close()
        raise
    local.public_listener = public
    if public:
        threading.Thread(target=public.serve_forever,daemon=True).start()
    Watcher(service).start()
    if a.peer == "prompt":
        from getpass import getpass
        invitation = getpass("Invitación de sincronización (#sync=): ")
    else:
        invitation = a.peer or service.secrets.get("peer_pairing") or service.me().get("peer")
    if invitation:
        try:
            local.connect_peer(invitation, persist=bool(a.peer))
        except ValueError as exc:
            print(f"Sincronización pendiente. {exc}", flush=True)
    print(f"Puesto personal de {service.author}: {local.url}", flush=True)
    if public:
        print(f"Invitación de lectura: {public.invite}", flush=True)
        print("Para vincular otro puesto, abre Compartir equipo en tu puesto personal.", flush=True)
    print(f"Carpeta del equipo: {service.team}", flush=True)
    if a.open:
        webbrowser.open(local.url)
    try:
        local.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if local.peer_worker:
            local.peer_worker.stop()
        local.server_close()
        if public:
            public.shutdown()
            public.server_close()


def demo(a) -> None:
    import json
    from datetime import date
    from urllib.request import urlopen

    from . import demo as D
    from .forge import fake
    root = (Path(a.dir) if a.dir else _home() / "jornadas-demo" / date.today().isoformat()).resolve()
    marker = root / "demo-relevo.json"
    if root.exists() and any(root.iterdir()) and not marker.is_file():
        sys.exit("La carpeta ya tiene datos. Indica una carpeta nueva con --dir para esta demo.")
    if marker.is_file():
        saved = json.loads(marker.read_text(encoding="utf-8"))
        if saved.get("port") != a.port:
            sys.exit("Esta demo utiliza el puerto " + str(saved.get("port")) + ".")
        url = f"http://127.0.0.1:{a.port}/"
        try:
            with urlopen(url+"api/me",timeout=.5) as res:
                same = Path(json.load(res)["team"]).resolve() == root/"carpeta-compartida"
        except (OSError,ValueError,KeyError):
            same = False
        if same:
            if a.open:
                webbrowser.open(url)
            return
    forge = fake.make_server(root / "forja", a.port + 5)
    threading.Thread(target=forge.serve_forever, daemon=True).start()
    if marker.is_file():
        info = {"team":root/"carpeta-compartida","ana":root/"puesto-ana"/"datos","bea":root/"puesto-bea"/"datos"}
    else:
        info = D.build(root, forge)
        marker.write_text(json.dumps({"port":a.port,"demo":1}),encoding="utf-8")
    D.seed_workstation(Service(info["bea"], info["team"], "Bea"))
    servers = []
    for name, key, port in (("Ana", "ana", a.port), ("Bea", "bea", a.port + 1)):
        service = Service(info[key], info["team"], name)
        srv = make_server(service, "127.0.0.1", port)
        Watcher(service, 5).start()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        print(f"{name}: {srv.url}", flush=True)
    print(f"Jira y forja de pruebas: {forge.url}", flush=True)
    print(f"Datos de la demo: {root}", flush=True)
    if a.open:
        webbrowser.open(servers[0].url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="relevo")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="abre Larry's Hoard en este puesto")
    s.add_argument("--as", dest="name", help="tu nombre tal como aparece en el planning")
    s.add_argument("--data", help="carpeta local de este puesto")
    s.add_argument("--team", help="carpeta compartida del equipo")
    s.add_argument("--profile", help="perfil del equipo (por defecto, perfil.json de la carpeta compartida)")
    s.add_argument("--port", type=int, default=8840)
    s.add_argument("--share", action="store_true", help="aceptar a compañeros por la red privada")
    s.add_argument("--bind", help="IP privada concreta para --share")
    s.add_argument("--peer", nargs="?", const="prompt", help="vincular un puesto a la invitación de sincronización #sync= (sin valor, la solicita en privado)")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=serve)
    d = sub.add_parser("demo", help="equipo inventado con dos personas para probar")
    d.add_argument("--dir")
    d.add_argument("--port", type=int, default=8840)
    d.add_argument("--open", action="store_true")
    d.set_defaults(fn=demo)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
