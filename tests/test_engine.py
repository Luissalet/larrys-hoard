import os, shutil, tempfile, threading, time, unittest
from pathlib import Path

from relevo.core.service import Conflict, Service
from relevo.excel import xlsx
from tests import helpers as H


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.team = self.tmp / "compartida"
        self.ana = Service(self.tmp / "ana", self.team, "Ana", str(H.PROFILE))
        self.bea = Service(self.tmp / "bea", self.team, "Bea", str(H.PROFILE))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def new(self, **over):
        rec = {"title": "Actualizar la dependencia de utilidades", "owner": "Ana", "ticket": "DEMO-17",
               "repo": "demo-utils", "component": "Librería"}
        rec.update(over)
        return self.ana.create(rec)

    # -- two people, one card --------------------------------------------------
    def test_other_person_sees_the_card(self):
        card = self.new()
        self.assertEqual(self.bea.card(card["id"])["record"]["ticket"], "DEMO-17")
        self.assertEqual({p["name"] for p in self.bea.people()}, {"Ana"})

    def test_different_fields_merge_and_same_field_conflicts(self):
        card = self.new()
        cid, rev = card["id"], card["rev"]
        stale = dict(card["record"])                      # Bea opened the card at this revision
        a = self.ana.save(cid, rev, {**card["record"], "owner": "Bea"})
        self.assertEqual(a["rev"], rev + 1)
        # Bea, still on the old revision, adds evidence: different field, merges
        b = self.bea.save(cid, rev, {**stale, "evidence": "Ejecución de muestra 81"})
        self.assertEqual(b["rev"], rev + 2)
        self.assertEqual(b["record"]["owner"], "Bea")
        self.assertEqual(b["record"]["evidence"], "Ejecución de muestra 81")
        # Bea, on the old revision, changes the owner too: same field, rejected with her draft intact
        with self.assertRaises(Conflict) as ctx:
            self.bea.save(cid, rev, {**stale, "owner": "Carlos"})
        self.assertEqual(ctx.exception.fields, ["owner"])
        self.assertEqual(ctx.exception.card["record"]["owner"], "Bea")
        # a third reader gets exactly the same card
        carlos = Service(self.tmp / "carlos", self.team, "Carlos", str(H.PROFILE))
        self.assertEqual(carlos.card(cid)["record"], self.ana.card(cid)["record"])
        self.assertIn("Bea", carlos.texts(cid)["handoff"])

    def test_concurrent_saves_from_two_machines_resolve_the_same_everywhere(self):
        card = self.new()
        cid = card["id"]
        # both accepted locally (neither had seen the other): written straight to the log
        self.ana.log.append(cid, "card.updated", {"changes": {"blocker": "Falta acceso"}}, base_rev=1)
        self.bea.log.append(cid, "card.updated", {"changes": {"blocker": "Falta revisor"}}, base_rev=1)
        a, b = self.ana.card(cid), self.bea.card(cid)
        self.assertEqual(a["record"], b["record"])
        self.assertEqual(a["record"]["blocker"], "Falta acceso")
        self.assertEqual([n["for"] for n in a["notices"]], ["Bea"])
        self.assertIn("Falta revisor", a["notices"][0]["text"])

    def test_ticket_before_branch(self):
        with self.assertRaises(ValueError):
            self.ana.create({"title": "x", "owner": "Ana", "branch": "feature/x"})
        with self.assertRaises(ValueError):
            self.new(); self.bea.create({"title": "otra", "owner": "Bea", "ticket": "DEMO-17"})

    # -- observed, not declared --------------------------------------------------
    def test_git_is_observed_and_the_scan_blocks_until_fixed(self):
        repo = H.make_repo(self.tmp / "demo-utils")
        H.commit(repo, "Base report", {"reports/scan.sarif": H.sarif(("PY100", "warning", "Uso de assert", "app.py", 1))})
        self.ana.set_me({"repos": {"demo-utils": str(repo)}})
        card = self.new()
        cid = card["id"]
        v = self.ana.plan(cid)
        step = next(s for s in v["steps"] if s["kind"] == "git.branch")
        self.assertEqual(step["mode"], "live")
        self.ana.set_baseline(cid)
        v = self.ana.apply_step(step["id"])
        self.assertTrue(v["observed"]["git"]["exists"])
        self.assertEqual(v["sources"]["branch"]["origin"], "observado")
        self.assertEqual(v["effective"]["branch"], "feature/DEMO-17")
        self.assertTrue(next(s for s in v["flow"]["steps"] if s["id"] == "branch")["done"])
        # a commit that brings a new high finding and a hard-coded credential
        H.commit(repo, "DEMO-17 use new parser", {
            "app.py": "def run():\n    password = 'S3cr3t-Value-91'\n    return 2\n",
            "reports/scan.sarif": H.sarif(("PY100", "warning", "Uso de assert", "app.py", 1),
                                          ("PY900", "error", "Deserialización insegura", "app.py", 3))})
        v = self.ana.observe(cid)
        self.assertEqual(v["flow"]["status"], "Bloqueada")
        self.assertIn("Fix 2 new security finding(s)", self.ana.texts(cid)["agent"])
        self.assertEqual({f["rule"] for f in v["observed"]["scan"]["blocking"]}, {"PY900", "credencial-en-claro"})
        self.assertEqual(v["observed"]["scan"]["inherited"], 1)      # the old finding is not the branch's fault
        rel = next(s for s in v["flow"]["steps"] if s["id"] == "release")
        self.assertFalse(rel["done"])
        # Bea sees the block without having the repository
        self.assertEqual(self.bea.card(cid)["flow"]["status"], "Bloqueada")
        # fix, bump version and changelog
        H.commit(repo, "DEMO-17 fix findings", {
            "app.py": "def run():\n    return 2\n",
            "pyproject.toml": '[tool.poetry]\nname = "demo-utils"\nversion = "1.5.0"\n',
            "CHANGELOG.md": "# Changelog\n\n## 1.5.0\n- Parser\n\n## 1.4.0\n- Base\n",
            "reports/scan.sarif": H.sarif(("PY100", "warning", "Uso de assert", "app.py", 1))})
        v = self.ana.observe(cid)
        self.assertNotEqual(v["flow"]["status"], "Bloqueada")
        self.assertTrue(next(s for s in v["flow"]["steps"] if s["id"] == "release")["done"])
        self.assertEqual(v["flow"]["steps"][[s["id"] for s in v["flow"]["steps"]].index("analysis")]["done"], True)
        self.assertEqual(self.ana.texts(cid)["agent"], "Continue DEMO-17. Open the pull request into develop.")
        # the PR text is ready without a model
        v = self.ana.plan(cid)
        pr = next(s for s in v["steps"] if s["kind"] == "pr.open")
        self.assertIn("Base: develop", pr["preview"])
        self.assertIn("DEMO-17 Actualizar la dependencia", pr["preview"])
        # declared data that contradicts git shows up as drift
        v = self.ana.save(cid, v["rev"], changes={"head": "0000000"})
        self.assertTrue(any(d["id"] == "mismatch-head" for d in v["drift"]))

    def test_service_component_needs_the_integration_branch_merged(self):
        repo = H.make_repo(self.tmp / "demo-proc", integration="staging")
        H.git(repo, "checkout", "-q", "staging"); H.commit(repo, "Integration only", {"only.txt": "x"}); H.git(repo, "checkout", "-q", "develop")
        self.ana.set_me({"repos": {"demo-proc": str(repo)}})
        card = self.new(repo="demo-proc", component="Proceso", ticket="DEMO-48")
        v = self.ana.observe(card["id"])
        self.assertEqual(v["effective"]["integration"], "staging")   # found in the repository, nobody typed it
        self.assertEqual(v["flow"]["target"], "staging")
        v = self.ana.plan(card["id"])
        step = next(s for s in v["steps"] if s["kind"] == "git.branch")
        self.assertIn("git merge origin/staging", step["preview"])
        v = self.ana.apply_step(step["id"])
        self.assertFalse(next(s for s in v["flow"]["steps"] if s["id"] == "merged_first")["done"])
        H.git(repo, "merge", "-q", "--no-edit", "staging")
        v = self.ana.observe(card["id"])
        self.assertTrue(next(s for s in v["flow"]["steps"] if s["id"] == "merged_first")["done"])

    # -- the planning workbook ---------------------------------------------------
    def test_own_correction_made_offline_survives_someone_elses_edit_of_another_field(self):
        # Two workstations that cannot see each other: each has its own copy of the team folder.
        ana = Service(self.tmp / "a", self.tmp / "copia-ana", "Ana", str(H.PROFILE))
        cid = ana.create({"title": "Historia", "owner": "Ana", "ticket": "DEMO-31", "repo": "demo-utils", "component": "Librería"})["id"]
        shutil.copytree(self.tmp / "copia-ana", self.tmp / "copia-bea")
        bea = Service(self.tmp / "b", self.tmp / "copia-bea", "Bea", str(H.PROFILE))
        time.sleep(0.02)
        ana.save(cid, 1, changes={"blocker": "Falta acceso"})                    # her rev 2
        time.sleep(0.02)
        v = bea.save(cid, 1, changes={"evidence": "Captura 1"})                   # also rev 2, on her copy
        bea.save(cid, v["rev"], changes={"evidence": "Captura 2"})                # corrects her own field
        # the copies meet: every event reaches both sides
        for src, dst in (("copia-ana", "copia-bea"), ("copia-bea", "copia-ana")):
            for f in (self.tmp / src).rglob("*.jsonl"):
                target = self.tmp / dst / f.relative_to(self.tmp / src)
                if not target.exists() or target.stat().st_size < f.stat().st_size:   # a log only grows, and only its author writes it
                    shutil.copy(f, target)
        a, b = ana.card(cid), bea.card(cid)
        self.assertEqual(a["record"], b["record"])
        self.assertEqual((a["record"]["blocker"], a["record"]["evidence"]), ("Falta acceso", "Captura 2"))
        self.assertEqual(a["notices"], [])

    def test_two_workstations_write_the_same_planning_without_losing_either(self):
        book = self.tmp / "planning.xlsx"
        xlsx.write_simple(book, "Historias", [["Título", "Descripción", "Esfuerzo", "Responsable", "Crear historia", "ID JIRA"],
                                              ["Medir el tiempo del informe", "", 3, "Ana", "", ""],
                                              ["Revisar la validación de entrada", "", 2, "Bea", "", "DEMO-71"],
                                              ["Actualizar el índice de documentos", "", 3, "Ana", "", ""]])
        steps = {}
        self.ana.set_me({"planning": str(book)})
        made = self.ana.planning_import([2, 4])["created"]
        for s, cid, ticket in ((self.ana, made[0], "DEMO-90"), (self.bea, made[1], "DEMO-91")):
            s.set_me({"planning": str(book)})
            s.save(cid, s.card(cid)["rev"], changes={"ticket": ticket})
            s.observe(cid)
            steps[s] = next(x for x in s.plan(cid)["steps"] if x["kind"] == "planning.write")["id"]
        # both press «Aplicar» in the same instant, many times over to give the race a chance
        original = xlsx.patch_cells
        def slow(*a, **k):
            time.sleep(0.15)
            return original(*a, **k)
        xlsx.patch_cells = slow
        try:
            threads = [threading.Thread(target=s.apply_step, args=(sid,)) for s, sid in steps.items()]
            [t.start() for t in threads]; [t.join() for t in threads]
        finally:
            xlsx.patch_cells = original
        cells = xlsx.read_sheet(book, "Historias")["cells"]
        self.assertEqual((cells["F2"], cells["F4"]), ("DEMO-90", "DEMO-91"))
        self.assertFalse(list(self.tmp.glob("*.relevo-escribiendo")))

    def test_a_workstation_that_slept_through_its_turn_cannot_overwrite_the_planning(self):
        book = self.tmp / "planning.xlsx"
        xlsx.write_simple(book, "Historias", [["Título", "Descripción", "Esfuerzo", "Responsable", "Crear historia", "ID JIRA"],
                                              ["Medir el tiempo del informe", "", 3, "Ana", "", ""],
                                              ["Revisar la validación de entrada", "", 2, "Bea", "", "DEMO-71"],
                                              ["Actualizar el índice de documentos", "", 3, "Ana", "", ""]])
        self.ana.set_me({"planning": str(book)})
        made = self.ana.planning_import([2, 4])["created"]
        steps = {}
        for s, cid, ticket in ((self.ana, made[0], "DEMO-90"), (self.bea, made[1], "DEMO-91")):
            s.set_me({"planning": str(book)})
            s.save(cid, s.card(cid)["rev"], changes={"ticket": ticket})
            s.observe(cid)
            steps[s] = next(x for x in s.plan(cid)["steps"] if x["kind"] == "planning.write")["id"]
        # Ana's laptop goes to sleep with her copy of the book half prepared: no heartbeat, and the
        # pause is longer than the threshold. Bea comes in meanwhile, writes F4 and finishes.
        original, stale, beat = xlsx._force_recalc, xlsx.STALE, xlsx.BEAT
        asleep, bea_done = threading.Event(), threading.Event()
        def sleepy(xml):
            if threading.current_thread().name == "ana":      # the nap happens while her copy of the book is being built
                asleep.set(); bea_done.wait(10)
            return original(xml)
        xlsx._force_recalc, xlsx.STALE, xlsx.BEAT = sleepy, 0.3, 3600
        try:
            ana = threading.Thread(target=self.ana.apply_step, args=(steps[self.ana],), name="ana"); ana.start()
            self.assertTrue(asleep.wait(10)); time.sleep(0.5)                       # past the threshold
            v = self.bea.apply_step(steps[self.bea])
            self.assertEqual(next(x for x in v["steps"] if x["id"] == steps[self.bea])["state"], "applied")
        finally:
            bea_done.set(); ana.join()
            xlsx._force_recalc, xlsx.STALE, xlsx.BEAT = original, stale, beat
        cells = xlsx.read_sheet(book, "Historias")["cells"]
        self.assertEqual((cells.get("F2", ""), cells.get("F4", "")), ("", "DEMO-91"))       # Bea's write survived, Ana wrote nothing
        mine = next(x for x in self.ana.card(made[0])["steps"] if x["id"] == steps[self.ana])
        self.assertEqual(mine["state"], "failed"); self.assertIn("perdió su turno", mine["detail"])
        self.assertFalse(list(self.tmp.glob("*.relevo-escribiendo")))
        v = self.ana.apply_step(steps[self.ana])                                    # she tries again: both values are there
        self.assertEqual(next(x for x in v["steps"] if x["id"] == steps[self.ana])["state"], "applied")
        cells = xlsx.read_sheet(book, "Historias")["cells"]
        self.assertEqual((cells["F2"], cells["F4"]), ("DEMO-90", "DEMO-91"))

    def test_same_planning_cell_wanted_by_two_keeps_the_first_and_tells_the_second(self):
        book = H.make_planning(self.tmp / "planning.xlsx")
        self.ana.set_me({"planning": str(book)}); self.bea.set_me({"planning": str(book)})
        cid = self.ana.planning_import([2])["created"][0]
        self.ana.save(cid, self.ana.card(cid)["rev"], changes={"ticket": "DEMO-90"})
        self.ana.observe(cid)
        step = next(x for x in self.ana.plan(cid)["steps"] if x["kind"] == "planning.write")
        xlsx.patch_cells(book, "Historias", {"F2": "DEMO-77"})                    # someone got there first
        v = self.ana.apply_step(step["id"])
        failed = next(x for x in v["steps"] if x["id"] == step["id"])
        self.assertEqual(failed["state"], "failed"); self.assertIn("DEMO-77", failed["detail"])
        self.assertEqual(xlsx.read_sheet(book, "Historias")["cells"]["F2"], "DEMO-77")
        # a marker left by a crashed workstation only blocks for a while
        marker = book.with_name(book.name + ".relevo-escribiendo"); marker.write_text("Bea|1|2|3", encoding="utf-8")
        with self.assertRaises(xlsx.ExcelLocked) as ctx:
            with xlsx.exclusive(book, "Ana", wait=0.2):
                pass
        self.assertIn("Bea", str(ctx.exception))
        with xlsx.exclusive(book, "Ana", wait=0.2, stale=0):
            pass
        self.assertFalse(marker.exists())

    def test_planning_rows_become_cards_and_the_ticket_is_written_back(self):
        book = H.make_planning(self.tmp / "planning.xlsx")
        self.ana.set_me({"planning": str(book)})
        rows = self.ana.planning_rows()["rows"]
        self.assertEqual([(r["row"], r["state"]) for r in rows], [(2, "import"), (4, "import")])
        created = self.ana.planning_import([2, 4])["created"]
        self.assertEqual(len(created), 2)
        self.assertEqual([r["state"] for r in self.ana.planning_rows()["rows"]], ["card", "card"])
        cid = created[0]
        v = self.ana.card(cid)
        self.assertEqual(v["flow"]["status"], "Por preparar")
        v = self.ana.save(cid, v["rev"], changes={"ticket": "DEMO-90"})
        v = self.ana.observe(cid)
        self.assertTrue(any(d["id"] == "planning-ticket" for d in v["drift"]))
        v = self.ana.plan(cid)
        step = next(s for s in v["steps"] if s["kind"] == "planning.write")
        self.assertIn("F2", step["preview"])
        before = xlsx.read_sheet(book, "Historias")["cells"]
        # the workbook is open by someone else: the step waits and says who
        lock = book.with_name("~$" + book.name); lock.write_bytes(bytes([3]) + b"Bea" + b" " * 40)
        v = self.ana.apply_step(step["id"])
        failed = next(s for s in v["steps"] if s["id"] == step["id"])
        self.assertEqual(failed["state"], "failed"); self.assertIn("Bea", failed["detail"])
        lock.rename(lock.with_name("gone.tmp"))
        v = self.ana.apply_step(step["id"])
        self.assertEqual(next(s for s in v["steps"] if s["id"] == step["id"])["state"], "applied")
        after = xlsx.read_sheet(book, "Historias")["cells"]
        self.assertEqual({k for k in set(before) | set(after) if before.get(k) != after.get(k)}, {"F2"})
        self.assertEqual(after["F2"], "DEMO-90")
        self.assertFalse(any(d["id"] == "planning-ticket" for d in v["drift"]))

    # -- handoff and daily ---------------------------------------------------------
    def test_handoff_and_daily(self):
        card = self.new()
        v = self.ana.handoff(card["id"], card["rev"], "Bea", "Falta registrar el resultado de CI.")
        self.assertEqual(v["record"]["owner"], "Bea")
        self.assertIn("Siguiente paso", v["handoff"]["packet"])
        d = self.bea.daily("Bea")
        self.assertEqual(len(d["next"]), 1)
        self.assertIn("relevo: Ana → Bea", self.ana.daily("Ana")["text"])


if __name__ == "__main__":
    unittest.main()


class JiraExportTest(unittest.TestCase):
    def test_export_suggests_the_ticket_and_flags_status(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            ana = Service(tmp / "ana", tmp / "team", "Ana", str(H.PROFILE))
            csv = tmp / "jira.csv"
            csv.write_text("Issue key;Summary;Status;Assignee\nDEMO-90;Medir el tiempo del informe;Done;Bea\n", encoding="utf-8")
            ana.set_me({"jira_export": str(csv)})
            card = ana.create({"title": "Medir el tiempo del informe", "owner": "Ana"})
            v = ana.plan(card["id"])
            step = next(s for s in v["steps"] if s["kind"] == "card.ticket")
            v = ana.apply_step(step["id"])
            self.assertEqual(v["record"]["ticket"], "DEMO-90")
            self.assertEqual({d["id"] for d in v["drift"]}, {"jira-owner", "jira-status"})
            v = ana.plan(card["id"])
            self.assertTrue(any(s["kind"] == "ticket.transition" for s in v["steps"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
