import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

from relevo.core import rules
from relevo.core.chain import Run, Wait
from relevo.core.service import Service
from tests.helpers import make_repo


def scope(service, key="team"):
    return next(item for item in rules.view(service)["scopes"] if item["id"]==key)


def update(service, item, resolve=(), **changes):
    return rules.save(service,{"scope":item["id"],"revision":item["revision"],
                               "values":{**item["values"],**changes},"resolve":list(resolve)})


class TeamRulesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.shared=self.root/"team"
        self.ana=Service(self.root/"ana",self.shared,"Ana")
        self.bea=Service(self.root/"bea",self.shared,"Bea")
        self.repo=make_repo(self.root/"library")
        for service in (self.ana,self.bea):
            service.set_me({"repos":{"library":str(self.repo),"other":str(self.repo)}})

    def test_engine_receives_effective_policy_and_records_revision(self):
        update(self.ana,scope(self.ana),instructions="Usa unidades enteras en céntimos.",approvals=2,max_fix=4,pause_push=True)
        update(self.ana,scope(self.ana,"repo:library"),instructions="Añade pruebas de saldo cero.",max_fix=1)
        update(self.ana,scope(self.ana,"repo:other"),instructions="Solo para el servicio vecino.")
        service=Service(self.bea.data,self.shared,"Bea")
        received=self.root/"received.txt"
        probe=self.root/"probe.py"
        probe.write_text("import sys,shutil\nshutil.copyfile(sys.argv[1],sys.argv[2])\nprint('received')",encoding="utf-8")
        service.profile.data["engines"]["probe"]={"kind":"cli","argv":[sys.executable,str(probe),"{brief}",str(received)]}
        service.set_me({"engine":"probe"})
        card=service.create({"title":"Cálculo de suma","owner":"Bea","repo":"library","ticket":"DEMO-91","component":"Librería"})
        ctx=service.chain.context(card["id"])
        self.assertEqual(ctx["cfg"]["max_fix"],1)
        self.assertEqual(ctx["cfg"]["approvals"],2)
        self.assertIn("subir",ctx["cfg"]["gates"])
        subprocess.run(["git","-C",str(self.repo),"remote","add","origin",str(self.root/"local.git")],check=True)
        with self.assertRaisesRegex(Wait,"Parada antes de subir"):
            service.chain._subir(ctx, Run(), "subir" in ctx["cfg"]["gates"])
        service.chain._engine(ctx,Run(),"revisar","Review the sum.")
        prompt=received.read_text(encoding="utf-8")
        self.assertIn("Usa unidades enteras en céntimos.",prompt)
        self.assertIn("Añade pruebas de saldo cero.",prompt)
        self.assertNotIn("servicio vecino",prompt)
        self.assertTrue(prompt.endswith("Review the sum."))
        last=service.log.all()[-1]["data"]
        self.assertEqual(last["rules_revision"],ctx["rules_revision"])
        self.assertIn(ctx["rules_revision"]["id"],last["text"])

    def test_concurrent_edits_merge_disjoint_fields_and_preserve_overlapping_draft(self):
        old=scope(self.ana)
        update(self.ana,old,max_fix=0)
        update(self.bea,old,approvals=3)
        with self.assertRaises(rules.RulesConflict) as err:
            update(self.bea,old,max_fix=2)
        current=next(s for s in err.exception.current["scopes"] if s["id"]=="team")
        self.assertEqual((current["values"]["max_fix"],current["values"]["approvals"]),(0,3))
        update(self.bea,current,max_fix=2)
        self.assertEqual(scope(self.ana)["values"]["max_fix"],2)

    def test_offline_conflict_replicates_and_can_be_resolved(self):
        independent=Service(self.root/"other",self.root/"other-team","Bea")
        update(self.ana,scope(self.ana),instructions="Usar decimales.")
        update(independent,scope(independent),instructions="Usar enteros.")
        independent.log.ingest("ana",self.ana.log.by_author("ana"))
        self.ana.log.ingest("bea",independent.log.by_author("bea"))
        first=scope(self.ana);second=scope(independent)
        self.assertEqual(first["values"],second["values"])
        self.assertEqual(first["conflicts"],second["conflicts"])
        conflict=first["conflicts"][0]
        self.assertEqual(conflict["changes"]["instructions"],"Usar enteros.")
        update(self.ana,first,resolve=[conflict["id"]],**conflict["changes"])
        independent.log.ingest("ana",self.ana.log.by_author("ana"))
        self.assertEqual(scope(independent)["values"]["instructions"],"Usar enteros.")
        self.assertEqual(scope(independent)["conflicts"],[])

    def test_invalid_values_do_not_append(self):
        item=scope(self.ana)
        for change in ({"max_fix":False},{"approvals":21},{"review":"yes"},{"instructions":"x"*4001}):
            with self.assertRaises(ValueError):
                update(self.ana,item,**change)
        self.assertEqual(self.ana.log.all(),[])

