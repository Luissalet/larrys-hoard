import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from relevo.core import rules
from relevo.core.knowledge import Knowledge
from relevo.core.search import search
from relevo.core.service import Service
from relevo.demo import seed_workstation
from relevo.mcp.server import Tools


class WorkstationIntegrationTest(unittest.TestCase):
    def test_only_explicit_stop_commands_interrupt_work(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Service(Path(folder) / "puesto", author="Ana")
            service.chain = Mock(runs={"ana-1": None, "ana-2": None})
            service.chain.running.side_effect = lambda cid: cid == "ana-1"
            for phrase in ("Prepara la revisión de DEMO-17", "Un resumen para Ana",
                           "No detengas las cadenas", "¿Para?", "stop DEMO-17"):
                self.assertNotEqual(service.say(phrase)["intent"], "parar")
            service.chain.stop.assert_not_called()
            for phrase in ("para", "¡Detén todas las cadenas!", "stop"):
                self.assertEqual(service.say(phrase)["intent"], "parar")
                service.chain.stop.assert_called_once_with("ana-1")
                service.chain.stop.reset_mock()

    def test_search_and_agent_context_use_shared_canonical_records(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            a = Service(tmp / "ana", tmp / "team", "Ana")
            b = Service(tmp / "bea", tmp / "team", "Bea")
            doc = Knowledge(a).create({"title": "Revisión del parser", "body": "Regresión del parser. " * 180})
            a.create({"title": "Cubrir la regresión del parser", "owner": "Ana"})
            team = rules.view(a)["scopes"][0]
            rules.save(a, {"scope": "team", "revision": team["revision"],
                           "values": {**team["values"], "instructions": "Comprueba la regresión del parser"}})
            hits = search(b, "regresion parser")
            self.assertEqual({hit["kind"] for hit in hits["items"]}, {"story", "document", "rule"})
            self.assertIn(doc["id"], Tools(b).relevo_buscar("parser"))
            self.assertIn("desde=2000", Tools(b).relevo_documento(doc["id"]))
            Knowledge(a).update(doc["id"], {"rev": doc["rev"], "archived": True})
            self.assertNotIn("document", [hit["kind"] for hit in search(b, "parser")["items"]])

    def test_demo_seed_preserves_edits_when_reopened(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            service = Service(tmp / "puesto", tmp / "team", "Bea")
            seed_workstation(service)
            books = Knowledge(service)
            doc = books.list({})["items"][0]
            books.update(doc["id"], {"title": "Nuestra revisión", "rev": doc["rev"]})
            seed_workstation(service)
            self.assertEqual(len(books.list({})["items"]), 4)
            self.assertEqual(books.get(doc["id"])["title"], "Nuestra revisión")
