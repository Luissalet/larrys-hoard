import unittest
from datetime import date
from unittest.mock import patch
from tests import test_jornada as fixtures
from relevo.core.jornada import jornada, plan_ficha


class FilteredWorkTests(unittest.TestCase):
    def setUp(self):
        fixtures.JornadaTests.setUp(self)

    def rows(self, *items):
        records = [dict(title=t, details=d, ticket=k, owner="Ana", state="import", row=n,
                        assigned_on=date.today().isoformat(), assigned_by=sender)
                   for n,(t,d,k,sender) in enumerate(items,2)]
        self.s.planning_rows = lambda: {"rows":records}
        self.jira.mine.return_value = [dict(title=r["title"],details=r["details"],owner="Ana",
                                            status="Open",ticket=r["ticket"]) for r in records if r["ticket"]]
        self.jira.assigned_today.return_value = list(self.jira.mine.return_value)

    def test_person_and_component_filters_only_dispatch_verified_match(self):
        self.rows(("API estable","lib-uno","DEMO-51","José Beltrán"),
                  ("Actualizar función","fn-dos","DEMO-52","José Beltrán"),
                  ("Medir índice","lib-uno","DEMO-53","Elena"),
                  ("Otra mejora","lib-uno","DEMO-54",""))
        prompt="Revisa qué me ha asignado José y empieza sólo por las librerías"
        with patch.object(self.s._jornada_dispatch,"start") as start:
            result=jornada(self.s,prompt)
            start.assert_called_once()
        self.assertEqual(result["scope"],"daily")
        self.assertEqual(result["filters"],{"component":"Librería","assigned_by":"José Beltrán"})
        self.assertEqual({i["ticket"]:i["status"] for i in result["items"]},{"DEMO-51":"started","DEMO-54":"omitted"})
        self.assertEqual({i["ticket"] for i in result["filtered_items"]},{"DEMO-52","DEMO-53"})
        self.assertEqual(len(self.s._cards()),1)

    def test_ambiguous_sender_and_absent_sender_do_not_execute(self):
        command="Revisa qué me ha asignado José y empieza sólo por las librerías"
        for senders in [("José García","José Ruiz"),("","")]:
            self.rows(("A","lib-uno","DEMO-51",senders[0]),("B","lib-uno","DEMO-52",senders[1]))
            with patch.object(self.s._jornada_dispatch,"start") as start:
                result=jornada(self.s,command)
                start.assert_not_called()
            self.assertEqual([i["status"] for i in result["items"]],["omitted","omitted"])
        self.assertFalse(self.s._cards())
        with patch.object(self.s._jornada_dispatch,"start") as start:
            result=jornada(self.s,"Revisa mis encargos y empieza sólo por las librerías")
            self.assertEqual(start.call_count,2)
        self.assertEqual(result["scope"],"daily")

    def test_two_repo_proposal_is_source_linked_repeatable_and_never_dispatched(self):
        self.rows(("Publicar soporte y adoptarlo","Actualizar librería lib-uno y su consumidor fn-dos.","DEMO-51","José"))
        before=self.s.log.stamp()
        preview=jornada(self.s,"Consulta mi jornada")["items"][0]
        self.assertEqual(preview["status"],"plan")
        self.assertEqual(self.s.log.stamp(),before)
        self.assertEqual([(step["repo"],step["first_pr_base"],step["depends_on"]) for step in preview["plan"]["steps"]],
                         [("lib-uno","develop",""),("fn-dos","staging","lib-uno")])
        self.assertIn("Planning · fila 2",preview["plan"]["sources"])
        with patch.object(self.s._jornada_dispatch,"start") as start:
            item=jornada(self.s,"Empieza mi jornada")["items"][0]
            again=jornada(self.s,"Empieza mi jornada")["items"][0]
            start.assert_not_called()
        self.assertEqual(item["card"],again["card"])
        self.assertEqual(len(self.s._cards()),1)
        self.assertEqual(plan_ficha(self.s,item["card"]),again["plan"])
        self.assertEqual(sum(e["type"]=="jornada.plan" for e in self.s.log.all()),1)
        self.jira.create.assert_not_called()

    def test_mere_mentions_or_unknown_consumer_never_trigger_a_branch(self):
        self.rows(("Dos menciones","Revisar lib-uno y fn-dos.","DEMO-51",""),
                  ("Consumidor sin mapa","Cambiar la librería lib-uno y el consumidor fin-desconocido.","DEMO-52",""))
        with patch.object(self.s._jornada_dispatch,"start") as start:
            items=jornada(self.s,"Empieza mi jornada")["items"]
            start.assert_not_called()
        self.assertTrue(all(i["status"]=="omitted" for i in items))
        self.assertFalse(self.s._cards())

    def test_http_filters_from_native_planning_and_preview_button_keep_the_same_scope(self):
        import threading
        from relevo.excel.xlsx import write_simple
        from relevo.web.server import make_server
        from tests.test_server import call

        self.s.profile.data["planning"]["columns"]["assigned_by"] = "Asignado por"
        write_simple(self.s.me()["planning"], "Historias", [
            ["Título","Descripción","Responsable","ID JIRA","Fecha de asignación","Asignado por"],
            ["Soportar formato nuevo","lib-uno","Ana","DEMO-51",date.today().isoformat(),"José Beltrán"],
            ["Revisar evento","fn-dos","Ana","DEMO-52",date.today().isoformat(),"José Beltrán"]])
        self.s.jira = lambda: None
        srv=make_server(self.s,"127.0.0.1",0)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        text = "Revisa qué me ha asignado José y empieza sólo por las librerías"
        before = self.s.log.stamp()
        status, report = call(srv,"/api/jornada",{"command":"Vista previa: " + text})
        self.assertEqual((status,report["mode"]),(200,"preview"))
        self.assertEqual([v["ticket"] for v in report["items"]],["DEMO-51"])
        self.assertEqual(self.s.log.stamp(),before)
        with patch.object(self.s._jornada_dispatch,"start") as start:
            status, result = call(srv,"/api/say",{"text":text})
            start.assert_called_once()
        self.assertEqual((status,result["items"][0]["status"]),(200,"started"))
        self.assertEqual(report["filters"],result["filters"])
