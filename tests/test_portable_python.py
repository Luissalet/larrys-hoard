"""Windows launchers must work with an already-authorized interpreter outside PATH."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "Lanzadores de Windows")
class PortablePythonTests(unittest.TestCase):
    def setUp(self):
        import _winapi
        temp = tempfile.TemporaryDirectory(prefix="Larry's Hoard prueba portátil ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.product = Path(__file__).resolve().parents[1]
        for launcher in self.product.glob("*.cmd"):
            shutil.copy2(launcher, self.root)
        package = self.root / "relevo"
        package.mkdir()
        shutil.copy2(self.product / "relevo" / "arrancar.cmd", package)
        (package / "__init__.py").touch()
        capture = """import json, os, sys
from pathlib import Path
Path(os.environ['RELEVO_TEST_RESULT']).write_text(json.dumps([sys.argv[1:], sys.flags.isolated, sys.executable]), encoding='utf-8')
"""
        for name in ("__main__.py", "setup.py"):
            (package / name).write_text(capture, encoding="utf-8")
        self.python_home = self.root / "Python aprobado"
        _winapi.CreateJunction(str(Path(sys.executable).parent), str(self.python_home))
        self.addCleanup(self.python_home.rmdir)
        self.comspec = os.environ["ComSpec"]
        self.env = {**os.environ, "PATH": "", "LOCALAPPDATA": str(self.root),
                    "RELEVO_TEST_RESULT": str(self.root / "result.json")}
        self.env.pop("RELEVO_PYTHON", None)

    def launch(self, name, arguments="", *, success=True):
        marker = Path(self.env["RELEVO_TEST_RESULT"])
        marker.unlink(missing_ok=True)
        command = f'"{self.comspec}" /d /s /c ""{self.root / name}" {arguments}"'
        ran = subprocess.run(command, cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        if not success:
            self.assertNotEqual(ran.returncode, 0)
            self.assertFalse(marker.exists())
            return
        self.assertEqual(ran.returncode, 0, ran.stdout)
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        return json.loads(marker.read_text(encoding="utf-8"))

    def test_all_shortcuts_forward_spaces_in_isolated_python_without_path(self):
        self.env["RELEVO_PYTHON"] = str(self.python_home / "python.exe")
        data = self.root / "Datos de Ana"
        paths = [
            ("Abrir Larry's Hoard.cmd", "", ["--open-if-ready"]),
            ("Abrir Larry's Hoard.cmd", f'--data "{data}"', ["serve", "--open", "--data", str(data)]),
            ("Compartir en red.cmd", f'--data "{data}"', ["serve", "--share", "--open", "--data", str(data)]),
            ("Configurar este puesto.cmd", f'--data "{data}"', ["--data", str(data)]),
            ("Probar la demo.cmd", "--help", None),
        ]
        for name, args, expected in paths:
            with self.subTest(name=name, arguments=args):
                argv, isolated, exe = self.launch(name, args)
                self.assertEqual(isolated, 1)
                self.assertTrue(Path(exe).samefile(sys.executable))
                if expected is None:
                    self.assertEqual(argv[0], "demo")
                    self.assertIn("--dir", argv)
                    self.assertEqual(argv[-1], "--help")
                else:
                    self.assertEqual(argv, expected)

    def test_adjacent_python_and_invalid_explicit_override(self):
        import _winapi
        adjacent = self.root / "python"
        _winapi.CreateJunction(str(Path(sys.executable).parent), str(adjacent))
        self.addCleanup(adjacent.rmdir)
        argv, isolated, _ = self.launch("Configurar este puesto.cmd", "--help")
        self.assertEqual((argv, isolated), (["--help"], 1))
        self.env["RELEVO_PYTHON"] = str(self.root / "not present" / "python.exe")
        self.launch("Configurar este puesto.cmd", "--help", success=False)

    def test_existing_path_installations_still_launch(self):
        self.env["PATH"] = str(self.python_home)
        argv, isolated, _ = self.launch("Configurar este puesto.cmd", "--help")
        self.assertEqual((argv, isolated), (["--help"], 0))
        launcher = shutil.which("py")
        if launcher:
            self.env["PATH"] = str(Path(launcher).parent)
            argv, _, _ = self.launch("Configurar este puesto.cmd", "--help")
            self.assertEqual(argv, ["--help"])

    def test_isolated_real_product_and_bundled_worker(self):
        self.env["RELEVO_PYTHON"] = str(self.python_home / "python.exe")
        command = f'"{self.comspec}" /d /s /c ""{self.product / "Configurar este puesto.cmd"}" --help"'
        out = subprocess.run(command, env=self.env, cwd=self.root, capture_output=True, timeout=20, check=True)
        self.assertIn(b"--open-if-ready", out.stdout)
        git = shutil.which("git")
        if not git:
            self.skipTest("Git necesario para arrancar el worker de Copilot en un checkout")
        checkout = self.root / "checkout de prueba"
        subprocess.run([git, "init", "-q", str(checkout)], check=True)
        self.env["PATH"] = str(Path(git).parent)
        script = """import sys
sys.path.insert(0, sys.argv[1])
from relevo.agents import engines
for name, expected in [('demo','No prepared changes'),('copilot-vscode',"«Larry's Hoard: Conectar modelo")]:
    config=engines.catalog({})[name]
    result=engines.run(config,'Ticket: TEST-1',sys.argv[2])
    assert expected in result['output'], result
"""
        ran = subprocess.run([self.env["RELEVO_PYTHON"], "-I", "-B", "-c", script, str(self.product), str(checkout)],
                             cwd=self.root, env=self.env, capture_output=True, timeout=25)
        self.assertEqual(ran.returncode, 0, ran.stderr)
