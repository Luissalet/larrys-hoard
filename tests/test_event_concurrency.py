"""Real processes contend for journal sequence numbers, card IDs and ticket ownership."""
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest

from relevo.core.events import EventLog
from relevo.core.service import Service


def _same_author(root, slot, gate, output):
    service = Service(Path(root) / str(slot), Path(root) / "team", "Ana")
    gate.wait(20)
    ids = []
    for i in range(10):
        card = service.create({"title": f"Trabajo {slot}/{i}", "owner": "Ana"})
        ids.append(card["id"])
        service.note(card["id"], "Nota de su puesto")
    output.put(ids)


def _ticket_and_row(root, slot, gate, output):
    who = ("Ana", "Bea")[slot]
    service = Service(Path(root) / str(slot), Path(root) / "team", who)
    card = service.create({"title": f"Trabajo de {who}", "owner": who})
    results = []
    for operation in ("create", "planning", "assign"):
        gate.wait(20)
        try:
            if operation == "create":
                service.create({"title": "Misma historia", "ticket": "EQ-20", "owner": who})
            elif operation == "planning":
                service.create({"title": "Historia sin ticket", "owner": "Ana"},
                               planning={"row": 15, "title": "Historia sin ticket", "owner": "Ana"})
            else:
                service.save(card["id"], card["rev"], changes={"ticket": "EQ-21"})
        except ValueError:
            results.append(False)
        else:
            results.append(True)
    output.put(results)


def _ingest(root, slot, gate, output):
    store = EventLog(Path(root) / "team", f"Receptor {slot}")
    source = EventLog(Path(root) / "elsewhere", "Ana").by_author("ana")
    gate.wait(20)
    output.put(store.ingest("ana", source))


def _crash_under_lock(root):
    log = EventLog(root, "Ana")
    with log.exclusive("journal:ana"):
        with (log.dir / "ana.jsonl").open("ab") as f:
            f.write(b'{"type":"card.note","seq":2')
            f.flush()
            os.fsync(f.fileno())
        os._exit(23)


class EventConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ctx = multiprocessing.get_context("spawn")

    def pair(self, target):
        gate, output = self.ctx.Barrier(2), self.ctx.Queue()
        workers = [self.ctx.Process(target=target, args=(str(self.root), i, gate, output)) for i in range(2)]
        try:
            for p in workers:
                p.start()
            for p in workers:
                p.join(40)
                self.assertEqual(p.exitcode, 0)
            return [output.get(timeout=3), output.get(timeout=3)]
        finally:
            for p in workers:
                if p.is_alive():
                    p.terminate()
                    p.join(5)
                p.close()
            output.close()
            output.join_thread()

    def test_same_author_reserves_each_sequence_and_card_id_once(self):
        ids = sum(self.pair(_same_author), [])
        log = EventLog(self.root / "team", "Ana")
        events = log.by_author("ana")
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        self.assertEqual(len(set(e["id"] for e in events)), len(events))
        self.assertEqual(len(set(ids)), 20)
        opens = [e for e in events if e["type"] == "card.opened"]
        self.assertEqual(sorted(ids), sorted(e["ficha"] for e in opens))
        self.assertTrue(all(e["ficha"] == f"ana-{e['seq']}" for e in opens))
        self.assertEqual(len([e for e in events if e["type"] == "card.note"]), 20)

    def test_ticket_and_planning_row_are_unique_across_two_authors(self):
        outcomes = self.pair(_ticket_and_row)
        self.assertEqual([sum(pair) for pair in zip(*outcomes)], [1, 1, 1])
        service = Service(self.root / "read", self.root / "team", "Lector")
        cards = list(service._cards().values())
        self.assertEqual(len(cards), 4)
        self.assertEqual(sum(c["record"]["ticket"] == "EQ-20" for c in cards), 1)
        self.assertEqual(sum(c["record"]["ticket"] == "EQ-21" for c in cards), 1)

    def test_concurrent_ingest_accepts_one_copy_of_each_source_event(self):
        source = EventLog(self.root / "elsewhere", "Ana")
        for i in range(14):
            source.append("", "sample", {"i": i})
        self.assertEqual(sum(self.pair(_ingest)), 14)
        self.assertEqual(EventLog(self.root / "team", "Otro").by_author("ana"), source.by_author("ana"))

    def test_process_death_releases_lock_and_partial_last_line_does_not_eat_next_event(self):
        log = EventLog(self.root / "team", "Ana")
        log.append("", "sample")
        worker = self.ctx.Process(target=_crash_under_lock, args=(str(log.folder),))
        worker.start()
        worker.join(15)
        self.assertEqual(worker.exitcode, 23)
        worker.close()
        self.assertEqual(log.append(None, "card.opened")["ficha"], "ana-2")
        self.assertEqual([e["id"] for e in log.by_author("ana")], ["ana:1", "ana:2"])

