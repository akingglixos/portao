"""Testes dos lançadores (supervisor do serviço e interface) com versões de mentira, rodando de verdade em subprocessos."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

PROJECT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# O "serviço" de mentira: registra quem rodou e age conforme os arquivos 'modo' na pasta da versão.
FAKE_MAIN = '''
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
VDIR = os.path.dirname(HERE)
MARK = os.environ["PORTAO_MARK"]
def note(text):
    with open(MARK, "a") as f:
        f.write(text + "\\n")
def mode():
    try:
        return open(os.path.join(VDIR, "modo")).read().strip()
    except OSError:
        return "ok"
def main(argv):
    from portao import __version__ as v
    note(f"{argv[0]} {v} root={os.environ.get('PORTAO_ROOT') == os.path.dirname(os.path.dirname(VDIR))}")
    m = mode()
    if m == "crash":
        raise SystemExit(1) if argv[0] == "guard" else RuntimeError("falhou ao abrir")
    if m == "reinicia-uma-vez":
        flag = os.path.join(VDIR, "ja-reiniciou")
        if not os.path.exists(flag):
            open(flag, "w").close()
            raise SystemExit(75)
    if m == "porta":
        raise SystemExit(3)
    if argv[0] == "guard":
        while True:
            time.sleep(0.2)
if __name__ == "__main__":
    main(sys.argv[1:])
'''


class Tree:
    """Uma 'instalação' de mentira com os lançadores de verdade copiados para dentro."""

    def __init__(self, versions, current, previous=None):
        self.root = tempfile.mkdtemp(prefix="portao-launch-")
        self.data = os.path.join(self.root, "dados")
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.data)
        os.makedirs(self.home)
        self.mark = os.path.join(self.data, "marcas.txt")
        for name in ("portao_guard.pyw", "portao_ui.pyw"):
            shutil.copy(os.path.join(PROJECT, name), self.root)
        for v, mode in versions.items():
            pkg = os.path.join(self.root, "versions", v, "portao")
            os.makedirs(pkg)
            with open(os.path.join(pkg, "__init__.py"), "w") as f:
                f.write(f'__version__ = "{v}"\n')
            with open(os.path.join(pkg, "__main__.py"), "w") as f:
                f.write(FAKE_MAIN)
            if mode:
                with open(os.path.join(self.root, "versions", v, "modo"), "w") as f:
                    f.write(mode)
        self.ptr("current", current)
        if previous:
            self.ptr("previous", previous)
        self.procs = []

    def ptr(self, name, v=None):
        path = os.path.join(self.root, name + ".txt")
        if v is None:
            try:
                return read(path).strip()
            except OSError:
                return ""
        with open(path, "w") as f:
            f.write(v + "\n")

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("PORTAO_", "PYTHON"))}
        e.update(PORTAO_DIR=self.data, PORTAO_MARK=self.mark, HOME=self.home, USERPROFILE=self.home,
                 PORTAO_SUP_SLEEP="0.1", PORTAO_SUP_BUSY_SLEEP="0.2", PORTAO_SUP_EARLY="30")
        e.update(extra)
        return e

    def start(self, script, **extra):
        p = subprocess.Popen([sys.executable, "-I", os.path.join(self.root, script)], env=self.env(**extra), cwd=self.root,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.procs.append(p)
        return p

    def marks(self):
        try:
            return read(self.mark).splitlines()
        except OSError:
            return []

    def wait_for(self, cond, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def log(self, name):
        try:
            return read(os.path.join(self.data, name))
        except OSError:
            return ""

    def cleanup(self):
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            p.wait()
        # filhos soltos (a interface "de volta" se reinicia fora do grupo): procura pelo caminho da raiz
        try:
            subprocess.run(["pkill", "-9", "-f", self.root], check=False)
        except FileNotFoundError:
            pass
        shutil.rmtree(self.root, ignore_errors=True)


class Supervisor(unittest.TestCase):
    def tree(self, *a, **k):
        t = Tree(*a, **k)
        self.addCleanup(t.cleanup)
        return t

    def test_runs_active_version_with_root_set(self):
        t = self.tree({"1.0.0": "", "2.0.0": ""}, "2.0.0", "1.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: t.marks()))
        self.assertEqual(t.marks()[0], "guard 2.0.0 root=True")

    def test_new_version_that_crashes_twice_is_rolled_back(self):
        t = self.tree({"1.0.0": "", "2.0.0": "crash"}, "2.0.0", "1.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: "guard 1.0.0 root=True" in t.marks()), t.marks())
        self.assertEqual((t.ptr("current"), t.ptr("previous")), ("1.0.0", "2.0.0"))
        self.assertEqual(t.marks().count("guard 2.0.0 root=True"), 2, "tentou a nova duas vezes, não mais")
        self.assertIn("VOLTANDO da versão 2.0.0 para a 1.0.0", t.log("supervisor.log"))

    def test_crash_without_previous_keeps_trying_current(self):
        t = self.tree({"2.0.0": "crash"}, "2.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: len(t.marks()) >= 4))
        self.assertEqual(t.ptr("current"), "2.0.0")
        self.assertNotIn("VOLTANDO", t.log("supervisor.log"))

    def test_restart_request_is_not_a_crash(self):
        t = self.tree({"1.0.0": "", "2.0.0": "reinicia-uma-vez"}, "2.0.0", "1.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: t.marks().count("guard 2.0.0 root=True") >= 2), t.marks())
        time.sleep(0.5)
        self.assertEqual(t.ptr("current"), "2.0.0")
        self.assertEqual(t.marks().count("guard 2.0.0 root=True"), 2)
        self.assertIn("reinício pedido", t.log("supervisor.log"))

    def test_port_busy_waits_and_never_rolls_back(self):
        t = self.tree({"1.0.0": "", "2.0.0": "porta"}, "2.0.0", "1.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: len(t.marks()) >= 5), t.marks())
        self.assertEqual(t.ptr("current"), "2.0.0")
        self.assertEqual(set(t.marks()), {"guard 2.0.0 root=True"})

    def test_missing_active_version_falls_back_to_previous(self):
        t = self.tree({"1.0.0": ""}, "9.9.9", "1.0.0")  # current aponta para uma versão que não existe
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: "guard 1.0.0 root=True" in t.marks()), t.marks())
        self.assertEqual(t.ptr("current"), "1.0.0")

    def test_garbage_pointer_is_ignored(self):
        t = self.tree({"1.0.0": ""}, "../../etc", "1.0.0")
        t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: "guard 1.0.0 root=True" in t.marks()), t.marks())

    def test_waits_when_nothing_is_installed_and_survives(self):
        t = self.tree({}, "1.0.0")
        p = t.start("portao_guard.pyw")
        self.assertTrue(t.wait_for(lambda: "nenhuma versão" in t.log("supervisor.log")))
        self.assertIsNone(p.poll(), "o supervisor continua vivo")


class UiLauncher(unittest.TestCase):
    def tree(self, *a, **k):
        t = Tree(*a, **k)
        self.addCleanup(t.cleanup)
        return t

    def test_opens_active_version(self):
        t = self.tree({"1.0.0": "", "2.0.0": "ui-ok"}, "2.0.0", "1.0.0")
        with open(os.path.join(t.root, "versions", "2.0.0", "modo"), "w") as f:
            f.write("ok")
        # a "interface" de mentira roda o ramo 'não é guard' e termina logo
        t.start("portao_ui.pyw")
        self.assertTrue(t.wait_for(lambda: t.marks()))
        self.assertEqual(t.marks()[0], "ui 2.0.0 root=True")

    def test_ui_that_fails_on_start_falls_back_to_previous(self):
        t = self.tree({"1.0.0": "", "2.0.0": "crash"}, "2.0.0", "1.0.0")
        t.start("portao_ui.pyw")
        self.assertTrue(t.wait_for(lambda: "ui 1.0.0 root=True" in t.marks()), t.marks())
        self.assertEqual(t.marks()[:2], ["ui 2.0.0 root=True", "ui 1.0.0 root=True"])
        self.assertIn("a interface da versão 2.0.0 falhou", read(os.path.join(t.home, ".portao_ui.log")))
        # a versão ativa NÃO muda sozinha por causa da interface (quem decide isso é o serviço/responsável)
        self.assertEqual(t.ptr("current"), "2.0.0")

    def test_fallback_does_not_loop_when_previous_also_fails(self):
        t = self.tree({"1.0.0": "crash", "2.0.0": "crash"}, "2.0.0", "1.0.0")
        t.start("portao_ui.pyw")
        self.assertTrue(t.wait_for(lambda: len(t.marks()) >= 2))
        time.sleep(1.0)
        self.assertEqual(t.marks(), ["ui 2.0.0 root=True", "ui 1.0.0 root=True"], "tenta uma vez a anterior e para")

    def test_without_any_version_just_logs(self):
        t = self.tree({}, "1.0.0")
        p = t.start("portao_ui.pyw")
        p.wait(timeout=10)
        self.assertIn("nenhuma versão", read(os.path.join(t.home, ".portao_ui.log")))


class SelfTest(unittest.TestCase):
    def test_selftest_passes_on_real_code(self):
        r = subprocess.run([sys.executable, "-B", "-m", "portao", "selftest"], cwd=PROJECT, capture_output=True, text=True,
                           timeout=120, env={k: v for k, v in os.environ.items() if not k.startswith("PORTAO_")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("AUTOTESTE OK", r.stdout)

    def test_selftest_fails_on_wrong_expected_version(self):
        r = subprocess.run([sys.executable, "-B", "-c", "import sys; from portao import selftest; sys.exit(selftest.run('0.0.1'))"],
                           cwd=PROJECT, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FALHOU", r.stdout)


if __name__ == "__main__":
    unittest.main()
