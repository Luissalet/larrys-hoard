import tempfile
import unittest
from pathlib import Path

from relevo.core.knowledge import Knowledge
from relevo.core.service import Conflict, Service


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.ana = Service(root / "ana", author="Ana")
        self.bea = Service(root / "bea", author="Bea")
        self.a, self.b = Knowledge(self.ana), Knowledge(self.bea)
        self.card = self.ana.create({"owner":"Ana","title":"Migrar proceso","repo":"parser","ticket":"DEMO-17"})

    def sync(self):
        for src, dst in [(self.ana,self.bea),(self.bea,self.ana)]:
            for author in src.log.authors():
                dst.log.ingest(author, src.log.by_author(author))

    def test_search_relations_archive_and_sync(self):
        guide = self.a.create({"title":"Preparar entorno", "body":"Guía para revisar la conexión.",
                               "url":"https://example.test/guia", "category":"Soporte", "tags":["Equipo","equipo"],
                               "repo":"parser","card":"DEMO-17"})
        self.a.create({"title":"Convenciones generales","body":"Buenas prácticas.","repo":"parser"})
        another = self.ana.create({"owner":"Ana","title":"Otra","repo":"parser","ticket":"DEMO-18"})
        self.a.create({"title":"Sólo para otra ficha","body":"Específica","repo":"parser","card":another["id"]})
        self.sync()
        self.assertEqual(self.a.list(), self.b.list())
        hit = self.b.list({"q":"conexion migrar", "category":"soporte","tag":"equipo","repo":"parser"})["items"]
        self.assertEqual([doc["id"] for doc in hit], [guide["id"]])
        self.assertIn("conexión", hit[0]["excerpt"])
        cards = self.b.context("parser", self.card["id"])
        self.assertEqual([item["title"] for item in cards], ["Preparar entorno","Convenciones generales"])
        archived = self.b.update(guide["id"], {"rev":guide["rev"],"archived":True})
        self.sync()
        self.assertFalse(self.a.list({"q":"conexión"})["items"])
        self.assertEqual(self.a.list({"archived":"true"})["items"][0]["id"],guide["id"])
        self.a.update(guide["id"],{"rev":archived["rev"],"archived":False})
        self.sync()
        self.assertEqual(self.a.get(guide["id"]),self.b.get(guide["id"]))

    def test_simultaneous_offline_edits_preserve_proposed_text(self):
        doc = self.a.create({"title":"Procedimiento","body":"Primera versión"})
        self.sync()
        self.a.update(doc["id"], {"rev":doc["rev"],"body":"Texto de Ana","category":"Guías"})
        self.b.update(doc["id"], {"rev":doc["rev"],"body":"Texto de Bea","tags":["equipo"]})
        self.sync()
        final = self.a.get(doc["id"])
        self.assertEqual(final,self.b.get(doc["id"]))
        self.assertEqual(final["category"],"Guías")
        self.assertEqual(final["tags"],["equipo"])
        self.assertEqual({final["body"], final["conflicts"][0]["proposed"]["body"]},{"Texto de Ana","Texto de Bea"})
        with self.assertRaises(Conflict):
            self.a.update(doc["id"], {"rev":doc["rev"],"body":"Obsoleto"})
        proposal = final["conflicts"][0]
        self.a.update(doc["id"], {"rev":final["rev"],"resolve":proposal["id"], **proposal["proposed"]})
        self.sync()
        self.assertEqual(self.b.get(doc["id"])["conflicts"],[])
        self.assertEqual(self.b.get(doc["id"])["body"],proposal["proposed"]["body"])

    def test_rejects_dangerous_links_and_unknown_cards(self):
        for url in ("javascript:alert(1)", "https://user:password@example.test/a", "file:///C:/demo", "https://example.test\\bogus"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.a.create({"title":"Ejemplo","url":url})
        with self.assertRaises(ValueError):
            self.a.create({"title":"Ejemplo","body":"Nota","card":"DEMO-99"})

    def test_http_library_deep_link_filters_and_revision_conflict(self):
        import threading
        from urllib.request import urlopen
        from relevo.web.server import make_server
        from tests.test_server import call

        server = make_server(self.ana, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urlopen(server.url) as home:
            self.assertIn('data-nav="knowledge"', home.read().decode())
        status, entry = call(server, "/api/knowledge", {"title":"Estilo", "body":"Márgenes y sangrías", "repo":"parser"})
        self.assertIn(status, (200,201))
        endpoint = "/api/knowledge/" + entry["id"]
        self.assertEqual(call(server, endpoint)[1]["body"],"Márgenes y sangrías")
        self.assertEqual(call(server, "/api/knowledge?q=sangrias")[1]["items"][0]["id"],entry["id"])
        self.assertEqual(call(server, "/api/knowledge/context?repo=parser")[1]["items"][0]["id"],entry["id"])
        status, _ = call(server, endpoint, {"rev":entry["rev"], "category":"Desarrollo"})
        self.assertEqual(status, 200)
        self.assertEqual(call(server, endpoint, {"rev":entry["rev"], "category":"Operación"})[0],409)

    def test_only_authorized_scoped_excerpts_reach_engine_and_log(self):
        from unittest.mock import patch
        from relevo.core.chain import Run
        target = self.card["id"]
        other = self.ana.create({"title":"Tarea de Bea", "owner":"Bea", "repo":"parser", "ticket":"DEMO-18"})
        self.sync()
        authorized = self.b.create({"title":"Guía de otra autora", "body":"Detalle para el equipo", "repo":"parser",
                                    "engine_context":True})
        wrong = self.b.create({"title":"Otra ficha", "body":"SOLO_BEA", "repo":"parser", "card":other["id"],
                               "engine_context":True})
        self.a.create({"title":"Otro repositorio", "body":"SOLO_OTRO_REPO", "repo":"otro", "engine_context":True})
        self.a.create({"title":"Desactivada", "body":"SIN_PERMISO", "repo":"parser"})
        self.a.create({"title":"Titular y enlace", "url":"https://private.test/only", "repo":"parser"})
        self.ana.log.append("doc-legacy", "knowledge.created", {"fields":{"title":"Anterior", "body":"TEXTO_ANTERIOR", "repo":"parser"}})
        self.assertFalse(self.a.get("doc-legacy")["engine_context"])
        archived = self.a.create({"title":"Archivada", "body":"ARCHIVADA", "repo":"parser", "engine_context":True})
        self.a.update(archived["id"],{"rev":1, "archived":True})
        self.sync()
        scoped = self.a.create({"title":"Guía https://secret.test/title", "body":"Inicio [manual](https://secret.test/doc) "
                                "https://secret.test/raw " + "Largo " * 100, "url":"https://secret.test/source",
                                "card":target, "engine_context":True})
        docs = self.a.engine_context("parser",target)
        self.assertEqual([d["id"] for d in docs],[scoped["id"],authorized["id"]])
        self.assertLessEqual(len(docs[0]["excerpt"]),400)
        ctx = {"cid":target, "ticket":"DEMO-17", "rec":{"repo":"parser"}, "repo":"checkout",
               "working_instructions":"TEAM_RULE", "cfg":{}, "rules_revision":{"id":"R0"}}
        engine = {"label":"Motor de prueba","name":"mock","cfg":{}}
        with patch.object(self.ana,"engine",return_value=engine), patch("relevo.core.chain.engines.run",
                return_value={"ok":True,"seconds":0,"output":"Hecho"}) as run:
            self.ana.chain._engine(ctx,Run(),"trabajo","TASK_BRIEF")
            brief = run.call_args.args[1]
            for wanted in ("TEAM_RULE","TASK_BRIEF","Inicio manual","Detalle para el equipo"):
                self.assertIn(wanted,brief)
            for excluded in ("secret.test","private.test","SOLO_BEA","SOLO_OTRO_REPO","SIN_PERMISO","TEXTO_ANTERIOR","ARCHIVADA"):
                self.assertNotIn(excluded,brief)
            evidence = self.ana.log.all()[-1]["data"]
            self.assertEqual([(d["id"], d["rev"]) for d in evidence["knowledge_sources"]],
                             [(scoped["id"],1),(authorized["id"],1)])
            self.assertNotIn(wrong["id"],str(evidence))
            self.assertNotIn("secret.test",str(evidence))
            self.assertEqual(evidence["rules_revision"]["id"],"R0")
            run.side_effect=OSError("sin motor")
            with self.assertRaises(OSError):
                self.ana.chain._engine(ctx,Run(),"trabajo","TASK_BRIEF")
            self.assertEqual(self.ana.log.all()[-1]["data"]["knowledge_sources"],evidence["knowledge_sources"])

    def test_caps_at_three_and_rejects_opt_in_without_scoped_text(self):
        for fields in ({"body":"General"},{"repo":"parser","url":"https://reference.test"},
                       {"repo":"parser","body":"https://reference.test/raw"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.a.create({"title":"Documento","engine_context":True,**fields})
        for index in range(5):
            self.a.create({"title":str(index),"repo":"parser","body":"Texto","engine_context":True})
        specific=self.a.create({"title":"De ficha","body":"Texto","card":self.card["id"],"engine_context":True})
        result=self.a.engine_context("parser", self.card["id"])
        self.assertEqual(len(result),3)
        self.assertEqual(result[0]["id"],specific["id"])
