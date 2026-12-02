import shutil, tempfile, time, unittest
from pathlib import Path

from relevo.core import metrics
from relevo.core.service import Service
from tests import helpers as H

H1 = 3600.0


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", str(H.PROFILE))
        self.now = time.time()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def story(self, ticket, opened_h, steps, owner="Ana"):
        """steps: (hours ago, station, state, extra)"""
        cid = self.s.create({"title": "Historia " + ticket, "owner": owner, "ticket": ticket, "repo": "demo-utils", "component": "Librería"})["id"]
        first = next(e for e in self.s.log.all() if e["ficha"] == cid)
        self._move(first["id"], self.now - opened_h * H1)
        for ago, station, state, extra in steps:
            self.s.log.append(cid, "chain.step", {"station": station, "state": state, "hop": 0, **extra}, ts=self.now - ago * H1)
        return cid

    def _move(self, event_id, ts):
        import json
        for f in (self.tmp / "equipo").rglob("*.jsonl"):
            lines = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
            for l in lines:
                if l["id"] == event_id:
                    l["ts"] = ts
            f.write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
        self.s._cache = ("", {})

    def test_figures_come_from_what_the_log_says(self):
        a = self.story("DEMO-1", 50, [(48, "trabajo", "ok", {"seconds": 300}), (47, "pr", "ok", {}), (40, "fusionar", "ok", {}), (39, "cierre", "ok", {})])
        b = self.story("DEMO-2", 30, [(29, "trabajo", "ok", {"seconds": 120}), (28.5, "comprobar", "ok", {"set": {"fix": 1}}),
                                      (28, "pr", "ok", {}), (20, "fusionar", "waiting", {"detail": "Falta 1 aprobación"})], owner="Bea")
        self.s.log.append(a, "step.result", {"id": "x:1", "state": "applied"})
        self.s.log.append(a, "step.result", {"id": "x:2", "state": "applied"})
        self.s.log.append(b, "step.result", {"id": "x:3", "state": "manual"})
        m = metrics.summary(self.s, 30, now=self.now)
        self.assertEqual((m["team"]["stories"], m["team"]["done"]), (2, 1))
        self.assertEqual(m["team"]["lead_hours"], 11.0)            # opened 50 h ago, closed 39 h ago
        self.assertEqual(m["team"]["to_pr_hours"], 1.0)            # both took one hour from the first step to the pull request
        self.assertEqual(m["team"]["review_hours"], 7.0)           # only the merged one counts
        self.assertEqual(m["first_pass"], 50)
        self.assertEqual((m["automation"], m["outside_writes"]), (67, {"applied": 2, "by_hand": 1}))
        self.assertEqual(m["engine_minutes"], 7.0)
        self.assertEqual([(p["name"], p["stories"], p["done"]) for p in m["people"]], [("Ana", 1, 1), ("Bea", 1, 0)])
        self.assertEqual([(w["ticket"], w["station"], w["hours"]) for w in m["waiting"]], [("DEMO-2", "fusionar", 20.0)])
        self.assertEqual(sum(w["done"] for w in m["weeks"]), 1)

    def test_an_empty_team_has_no_numbers_instead_of_zeros_that_look_like_results(self):
        m = metrics.summary(self.s, 30, now=self.now)
        self.assertEqual((m["team"]["stories"], m["team"]["lead_hours"], m["first_pass"], m["automation"]), (0, None, None, None))


if __name__ == "__main__":
    unittest.main()
