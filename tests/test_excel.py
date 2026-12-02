import multiprocessing
import os
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from relevo.excel import xlsx


def try_expired_turn(book, result):
    try:
        with xlsx.exclusive(book, "Bea", wait=.2, stale=.01, beat=60) as turn:
            xlsx.patch_cells(book, "Planning", {"C3":"Hecho"}, turn)
    except xlsx.ExcelLocked:
        result.put("busy")
    else:
        result.put("published")


class ExcelTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "plan.xlsx"
        xlsx.write_simple(self.path, "Planning", [
            ["Ticket", "Responsable", "Estado", "Rama", "PR"],
            ["DEMO-17", "Ana", "Pendiente", "", ""],
            ["DEMO-18", "Bea", "Pendiente", "", ""],
        ])

    def tearDown(self):
        self.dir.cleanup()

    def test_table(self):
        t = xlsx.table(self.path, "Planning")
        self.assertEqual(t["headers"]["Estado"], "C")
        self.assertEqual(t["rows"][0]["Responsable"], "Ana")
        self.assertEqual(t["rows"][0]["_row"], 2)

    def test_takeover_cannot_interleave_with_verified_replace(self):
        before_replace, resume = threading.Event(), threading.Event()
        replace = os.replace
        def suspend_at_replace(src, dst):
            if Path(dst) == self.path:
                before_replace.set()
                if not resume.wait(10):
                    raise AssertionError("La segunda estación no terminó la comprobación")
            return replace(src, dst)

        def publish():
            with xlsx.exclusive(self.path, "Ana", beat=3600) as turn:
                os.utime(turn.marker, (1, 1))
                xlsx.patch_cells(self.path, "Planning", {"C2":"Revisado"}, turn)

        ctx = multiprocessing.get_context("spawn")
        result = ctx.Queue()
        try:
            with patch.object(xlsx.os, "replace", suspend_at_replace), ThreadPoolExecutor(1) as worker:
                job = worker.submit(publish)
                try:
                    self.assertTrue(before_replace.wait(5))
                    competitor = ctx.Process(target=try_expired_turn, args=(self.path, result))
                    competitor.start()
                    competitor.join(8)
                    self.assertEqual(competitor.exitcode, 0)
                    self.assertEqual(result.get(timeout=2), "busy")
                finally:
                    resume.set()
                job.result(timeout=5)
            try_expired_turn(self.path, result)
            self.assertEqual(result.get(timeout=2), "published")
        finally:
            result.close()
            result.join_thread()
        cells = xlsx.read_sheet(self.path, "Planning")["cells"]
        self.assertEqual((cells["C2"], cells["C3"]), ("Revisado", "Hecho"))

    def test_patch_only_touches_requested_cells(self):
        before = xlsx.read_sheet(self.path, "Planning")["cells"]
        with zipfile.ZipFile(self.path) as z:
            other = {n: z.read(n) for n in z.namelist() if n not in ("xl/worksheets/sheet1.xml", "xl/workbook.xml")}
        xlsx.patch_cells(self.path, "Planning", {"C2": "En curso", "D2": "feature/DEMO-17-x & <y>", "G5": 3})
        after = xlsx.read_sheet(self.path, "Planning")["cells"]
        self.assertEqual(after["C2"], "En curso")
        self.assertEqual(after["D2"], "feature/DEMO-17-x & <y>")
        self.assertEqual(after["G5"], 3)
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        self.assertEqual(changed, {"C2", "D2", "G5"})
        with zipfile.ZipFile(self.path) as z:
            self.assertIsNone(z.testzip())
            for n, data in other.items():
                self.assertEqual(z.read(n), data)

    def test_header_style_survives(self):
        xlsx.patch_cells(self.path, "Planning", {"A1": "Clave"})
        with zipfile.ZipFile(self.path) as z:
            xml = z.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn('<c r="A1" s="1" t="inlineStr">', xml)

    def test_formula_is_refused(self):
        with zipfile.ZipFile(self.path) as z:
            items = {n: z.read(n) for n in z.namelist()}
        xml = items["xl/worksheets/sheet1.xml"].decode().replace("</row></sheetData>", '<c r="F3"><f>1+1</f><v>2</v></c></row></sheetData>')
        items["xl/worksheets/sheet1.xml"] = xml.encode()
        with zipfile.ZipFile(self.path, "w") as z:
            for n, d in items.items():
                z.writestr(n, d)
        with self.assertRaises(xlsx.ExcelError):
            xlsx.patch_cells(self.path, "Planning", {"F3": 5})

    def test_lock_file_blocks(self):
        lock = self.path.with_name("~$plan.xlsx")
        lock.write_bytes(bytes([3]) + b"Bea" + b" " * 50)
        self.assertEqual(xlsx.locked_by(self.path), "Bea")
        with self.assertRaises(xlsx.ExcelLocked):
            xlsx.patch_cells(self.path, "Planning", {"C2": "x"})


if __name__ == "__main__":
    unittest.main()
