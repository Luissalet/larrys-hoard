"""Ownership and recovery of a card, independent of the HTTP process lifetime."""
from __future__ import annotations

import errno
import hashlib
import os
import socket

from . import cards, gitobs


class Busy(ValueError):
    pass


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class CardLock:
    """The kernel releases this non-blocking lock when its process exits."""
    def __init__(self, team, cid):
        folder = team / ".relevo-locks"
        folder.mkdir(exist_ok=True)
        self.file = (folder / (digest(cid) + ".lock")).open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise Busy("Otro proceso está trabajando en esta ficha.") from exc
            raise

    def close(self):
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class RunLease:
    def __init__(self, recovery, cid, lock, claim):
        self.recovery, self.cid, self.lock, self.claim = recovery, cid, lock, claim

    def close(self):
        try:
            self.recovery.record(self.cid, {**self.claim, "active": False})
        finally:
            self.lock.close()


class Recovery:
    def __init__(self, service):
        self.s = service
        host = socket.gethostname().casefold()
        team_path = os.path.normcase(str(service.team.resolve()))
        self.realm = digest(team_path if team_path.startswith("\\\\") else host + "|" + team_path)
        self.station = digest(host + "|" + os.path.normcase(str(service.data.resolve())))

    def stations(self):
        known = {}
        for event in self.s.log.all():
            if event["type"] in ("station.available", "chain.workstation"):
                key = event.get("data", {}).get("station")
                if key:
                    known[key] = event["author"]
        return known

    def announce(self):
        if self.stations().get(self.station) != self.s.author:
            self.s.log.append("", "station.available", {"station": self.station})
        return {"station": self.station, "stations": self.stations()}

    def record(self, cid, claim):
        self.s.log.append(cid, "chain.workstation", claim)

    def _busy(self, cid):
        try:
            with CardLock(self.s.team, cid):
                return False
        except Busy:
            return True

    def describe(self, card):
        cid, ch = card["id"], card["chain"]
        claim = card.get("workstation") or {}
        last = ch["steps"][-1] if ch["steps"] else {}
        common = {"actor": claim.get("actor") or last.get("by", ""), "station": last.get("station", ""),
                  "until": claim.get("until") or ch.get("until") or "pr"}
        if ch.get("closed"):
            return {**common, "state": "closed"}
        if claim.get("to"):
            return {**common, "state": "offered", "to": claim["to"], "mine": self.is_recipient(claim)}
        local = claim.get("station") == self.station
        foreign = bool(claim and not local)
        shared_lock = claim.get("realm") == self.realm
        if self.s.chain.running(cid) or (shared_lock and claim.get("active") and self._busy(cid)):
            return {**common, "state": "running", "mine": local}
        interrupted = bool(claim.get("active") or last.get("state") == "running")
        if foreign:
            movable = interrupted and shared_lock and (self._early(card) or bool(self._published_receipt(card)))
            return {**common, "state": "takeover" if movable else "other", "mine": False}
        if interrupted or (card.get("dispatched") and not last and not claim and
                           cid not in self.s._jornada_dispatch.pending):
            return {**common, "state": "interrupted", "mine": local or self._legacy_owner(card)}
        return {**common, "state": "idle", "mine": local}

    @staticmethod
    def _early(card):
        pending = card["chain"].get("pending_operation") or {}
        return not (card["chain"].get("model_operation") or (pending and pending.get("station") != "ticket")
                    or any(s["station"] not in ("ticket", "rama") for s in card["chain"]["steps"]))

    @staticmethod
    def _published_receipt(card):
        ch = card["chain"]
        receipt = ch.get("pending_operation") or {}
        if (not ch.get("model_operation") and not ch.get("hop") and receipt.get("station") in ("subir", "pr")
                and receipt.get("sha") and receipt.get("branch")):
            return receipt
        return {}

    def _restore_published(self, cid, receipt):
        from .operation_recovery import forge_identity, origin_identity
        source = self.s.chain._repo_of(cid)
        branch, sha = receipt["branch"], receipt["sha"]
        record = cards.effective(self.s._card(cid))
        expected_branch = record["branch"] or self.s.profile.branch_hint(record)
        if (record["repo"], record["ticket"], expected_branch, origin_identity(source)) != (
                receipt.get("repo"), receipt.get("ticket"), branch, receipt.get("origin")):
            raise ValueError("El repositorio, origin, ticket o rama del receptor no coinciden con el recibo publicado.")
        if receipt["station"] == "pr":
            forge = self.s.forge(record["repo"])
            if not forge or forge_identity(forge) != receipt.get("forge"):
                raise ValueError("Conecta la forja y el repositorio de la PR antes de tomar el trabajo.")
        if gitobs.remote_tip(source, branch) != sha:
            raise ValueError("Origin no confirma el commit registrado. Retoma la ejecución en el puesto original.")
        if gitobs.branch_exists(source, branch) and gitobs.tip(source, "refs/heads/" + branch) != sha:
            raise ValueError("La rama local del receptor tiene cambios distintos. Se ha conservado.")
        if gitobs.task_bases(source, branch, "")[branch] != sha:
            raise ValueError("Origin cambió durante la verificación. Revisa la rama antes de tomar el trabajo.")
        repo = gitobs.prepare_task_tree(self.s.data, cid, source, branch, sha, pinned=True)
        if gitobs.tip(repo) != sha or gitobs.dirty(repo):
            raise ValueError("El worktree receptor contiene otras ediciones. Comprueba su estado antes de continuar.")

    def _legacy_owner(self, card):
        steps = card["chain"]["steps"]
        owner = (steps[-1].get("by") if steps else "") or cards.effective(card).get("owner", "")
        return owner.casefold() == self.s.author.casefold()

    def is_recipient(self, claim):
        return (claim.get("destination") == self.station and
                claim.get("to", "").casefold() == self.s.author.casefold())

    def _check(self, card, *, take=False):
        if card.get("dependency_plan"):
            raise ValueError("Consulta la secuencia de repositorios en la ficha antes de ejecutar cada entrega.")
        claim = card.get("workstation") or {}
        if claim.get("to"):
            raise ValueError("Hay un traslado pendiente de recibir en el puesto de " + claim["to"] + ".")
        if claim and claim.get("station") != self.station:
            if take and claim.get("realm") == self.realm and claim.get("active") and (self._early(card) or self._published_receipt(card)):
                return
            raise ValueError("El trabajo pertenece al puesto de " + claim.get("actor", "") +
                             ". Abre allí la ficha y usa «Entregar trabajo» para trasladar su rama y sus cambios.")
        if not claim and card["chain"]["steps"] and not self._legacy_owner(card):
            raise ValueError("La ficha antigua tiene trabajo de otra persona. Prepara el traslado desde el puesto original.")
        if not claim and card["chain"]["steps"] and not self._early(card):
            src = self.s.chain._repo_of(card["id"])
            if not gitobs.existing_task_tree(self.s.data, card["id"], src):
                raise ValueError("Falta el worktree de la ejecución anterior. Abre la ficha desde su puesto original.")

    def acquire(self, cid, until, review_changes):
        if until not in ("paso", "pr", "final"):
            raise ValueError("Destino de cadena desconocido.")
        lock = CardLock(self.s.team, cid)
        try:
            card = self.s._card(cid)
            self._check(card)
            claim = {"station": self.station, "realm": self.realm, "until": until, "active": True,
                     "review": bool(review_changes or (card.get("workstation") or {}).get("review"))}
            self.record(cid, claim)
            return RunLease(self, cid, lock, claim)
        except BaseException:
            lock.close()
            raise

    def resume(self, cid, *, take=False):
        with CardLock(self.s.team, cid):
            card = self.s._card(cid)
            self._check(card, take=take)
            if not self.s.chain._repo_of(cid):
                raise ValueError("Enlaza el checkout de esta ficha en tu puesto.")
            previous = card.get("workstation") or {}
            until = previous.get("until") or card["chain"].get("until") or "pr"
            if take:
                receipt = self._published_receipt(card)
                if receipt:
                    self._restore_published(cid, receipt)
                self.record(cid, {"station": self.station, "realm": self.realm, "until": until,
                                  "active": False, "review": True})
        return self.s.resume_chain(cid, until)

    def reset(self, cid):
        with CardLock(self.s.team, cid):
            card = self.s._card(cid)
            self._check(card)
            ch = card["chain"]
            if ch.get("pending_operation") or ch.get("model_operation"):
                raise ValueError("Retoma la operación interrumpida antes de reiniciar la cadena.")
            self.s.chain.reviews.reset_discarded(cid)
            self.s.log.append(cid, "chain.reset", {})

    def offer(self, cid, destination):
        from . import transfer
        with CardLock(self.s.team, cid):
            card = self.s._card(cid)
            self._check(card)
            people = self.stations()
            if destination == self.station or destination not in people:
                raise ValueError("Selecciona otro puesto abierto en este equipo.")
            if card["chain"].get("closed") or cid in self.s._jornada_dispatch.pending:
                raise ValueError("La ficha está cerrada o aún está en la cola del puesto.")
            parcel = transfer.prepare(self.s, card)
            claim = card.get("workstation") or {}
            self.record(cid, {"station": self.station, "realm": self.realm, "active": False,
                              "until": claim.get("until") or card["chain"].get("until") or "pr",
                              "to": people[destination], "destination": destination, "parcel": parcel})
            self.s.note(cid, "Entregó la ejecución a " + people[destination] + ".")
        return self.s.card(cid)

    def accept(self, cid):
        from . import transfer
        with CardLock(self.s.team, cid):
            card = self.s._card(cid)
            claim = card.get("workstation") or {}
            if not self.is_recipient(claim):
                raise ValueError("Este traslado no está dirigido a este puesto.")
            transfer.receive(self.s, card, claim["parcel"])
            self.record(cid, {"station": self.station, "realm": self.realm, "active": False,
                              "review": True, "until": claim.get("until", "pr")})
            self.s.note(cid, "Recibió la ejecución y comprobó el contenido del traslado.")
        return self.s.card(cid)
