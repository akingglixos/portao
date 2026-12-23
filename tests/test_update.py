"""Testes da atualização: checar, instalar (com autoteste), voltar, aviso e senha. Sem rede: usa um GitHub falso."""
import copy
import os
import shutil
import socket
import ssl
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import FakeGitHub, make_root, package_zip, stage_dirs  # noqa: E402
from test_all import FakeAI, FakeOps  # noqa: E402

from portao import __version__, updater  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import DEFAULT_STATE, Store  # noqa: E402
from portao.guard import Guard, make_server  # noqa: E402

REPO = "dono/portao"


class Versions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertGreater(updater.parse_version("1.10.0"), updater.parse_version("1.9.9"))
        for bad in ("", "1.2", "x.y.z", "1.2.3-beta", "../1.2.3", None):
            self.assertIsNone(updater.parse_version(bad), bad)
        self.assertEqual(updater.canon("v1.2.3"), "1.2.3")


class Updater(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.root = make_root("1.1.0", "1.0.0")
        self.addCleanup(shutil.rmtree, self.root, True)

    def cur(self):
        return updater.read_pointer("current", self.root), updater.read_pointer("previous", self.root)

    def info(self, **kw):
        self.gh.publish("9.9.9", **kw)
        return updater.check(REPO, get=self.gh.get)

    # -- checar
    def test_check_ok(self):
        info = self.info(notes="Corrige X")
        self.assertEqual((info["version"], info["notes"], info["installer_level"]), ("9.9.9", "Corrige X", 1))

    def test_check_rejects_bad_input(self):
        with self.assertRaises(updater.UpdateError):
            updater.check("sem-barra", get=self.gh.get)
        with self.assertRaises(updater.UpdateError):  # nenhuma versão publicada
            updater.check(REPO, get=self.gh.get)
        self.gh.publish("9.9.9", tag="nightly")
        with self.assertRaises(updater.UpdateError):
            updater.check(REPO, get=self.gh.get)

    def test_check_rejects_assets_from_other_places(self):
        self.gh.publish("9.9.9")
        for a in self.gh.release["assets"]:
            a["browser_download_url"] = a["browser_download_url"].replace("github.com/dono", "evil.example/dono")
        with self.assertRaises(updater.UpdateError):
            updater.check(REPO, get=self.gh.get)

    def test_check_rejects_bad_manifest(self):
        self.gh.publish("9.9.9", sha="não-é-hash")
        with self.assertRaises(updater.UpdateError):
            updater.check(REPO, get=self.gh.get)

    # -- instalar
    def test_install_success_switches_and_prunes(self):
        new = updater.install(self.info(), get=self.gh.get, r=self.root)
        self.assertEqual(new, "9.9.9")
        self.assertEqual(self.cur(), ("9.9.9", "1.1.0"))
        self.assertTrue(updater.has_version("9.9.9", self.root))
        self.assertFalse(os.path.exists(os.path.join(self.root, "versions", "1.0.0")), "a mais antiga é apagada")
        self.assertEqual(stage_dirs(self.root), [])
        with open(os.path.join(self.root, "versions", "9.9.9", "portao", "__init__.py"), encoding="utf-8") as f:
            self.assertIn('__version__ = "9.9.9"', f.read())

    def assert_untouched(self):
        self.assertEqual(self.cur(), ("1.1.0", "1.0.0"))
        self.assertEqual(stage_dirs(self.root), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "versions", "9.9.9")))

    def test_install_refuses_corrupt_download(self):
        info = self.info()
        self.gh.files[info["zip_url"]] += b"x"
        with self.assertRaises(updater.UpdateError) as cm:
            updater.install(info, get=self.gh.get, r=self.root)
        self.assertIn("não confere", str(cm.exception))
        self.assert_untouched()

    def test_install_refuses_dangerous_packages(self):
        cases = {
            "caminho com ..": {"portao/../../evil.py": "x"},
            "caminho absoluto": {"/etc/evil.py": "x"},
            "executável": {"portao/tool.exe": "x"},
            "fora de portao/": {"outra/coisa.py": "x"},
            "barra invertida": {"portao\\evil.py": "x"},
        }
        for name, extra in cases.items():
            with self.subTest(name):
                self.gh.publish("9.9.9", zip_bytes=package_zip("9.9.9", extra=extra))
                info = updater.check(REPO, get=self.gh.get)
                with self.assertRaises(updater.UpdateError):
                    updater.install(info, get=self.gh.get, r=self.root)
                self.assert_untouched()
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.py")))

    def test_install_refuses_incomplete_or_not_zip(self):
        self.gh.publish("9.9.9", zip_bytes=package_zip("9.9.9", drop=("__main__.py",)))
        with self.assertRaises(updater.UpdateError):
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.gh.publish("9.9.9", zip_bytes=b"isto nao e um zip")
        with self.assertRaises(updater.UpdateError):
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.assert_untouched()

    def test_install_refuses_broken_code_via_selftest(self):
        broken = {"core.py": lambda t: t + "\nthis is not python (\n"}
        self.gh.publish("9.9.9", zip_bytes=package_zip("9.9.9", mutate=broken))
        with self.assertRaises(updater.UpdateError) as cm:
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.assertIn("autoteste", str(cm.exception))
        self.assert_untouched()

    def test_install_refuses_wrong_version_inside_package(self):
        # o zip diz 9.9.9 no manifesto, mas o código dentro se declara 8.8.8
        self.gh.publish("9.9.9", zip_bytes=package_zip("8.8.8"))
        with self.assertRaises(updater.UpdateError) as cm:
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.assertIn("autoteste", str(cm.exception))
        self.assert_untouched()

    def test_install_refuses_old_same_or_installer_level(self):
        self.gh.publish("1.1.0")
        with self.assertRaises(updater.UpdateError):
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.gh.publish("9.9.9", level=99)
        with self.assertRaises(updater.UpdateError) as cm:
            updater.install(updater.check(REPO, get=self.gh.get), get=self.gh.get, r=self.root)
        self.assertIn("instalar.ps1", str(cm.exception))
        self.assert_untouched()

    def test_install_refuses_huge_download(self):
        info = self.info()
        real = updater.MAX_ZIP
        updater.MAX_ZIP = 100
        try:
            with self.assertRaises(updater.UpdateError):
                updater.install(info, get=self.gh.get, r=self.root)
        finally:
            updater.MAX_ZIP = real
        self.assert_untouched()

    # -- voltar
    def test_rollback_swaps_and_can_undo(self):
        self.assertEqual(updater.rollback(self.root), ("1.0.0", "1.1.0"))
        self.assertEqual(self.cur(), ("1.0.0", "1.1.0"))
        updater.rollback(self.root)
        self.assertEqual(self.cur(), ("1.1.0", "1.0.0"))

    def test_rollback_without_previous(self):
        r = make_root("1.1.0")
        self.addCleanup(shutil.rmtree, r, True)
        with self.assertRaises(updater.UpdateError):
            updater.rollback(r)

    def test_rollback_refuses_missing_previous_dir(self):
        shutil.rmtree(os.path.join(self.root, "versions", "1.0.0"))
        with self.assertRaises(updater.UpdateError):
            updater.rollback(self.root)

    def test_prune_never_deletes_when_current_unknown(self):
        os.remove(os.path.join(self.root, "current.txt"))
        updater.prune(self.root)
        self.assertTrue(os.path.isdir(os.path.join(self.root, "versions", "1.1.0")))


class GuardUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.store = Store(cls.d)
        cls.store.set_password("senha-forte")
        cls.store.update_config({"update": {"repo": REPO, "enabled": True}})
        cls.gh = FakeGitHub()
        cls.restarted = threading.Event()
        cls.guard = Guard(cls.store, ai=FakeAI(), ops=FakeOps(), get=cls.gh.get, restart=cls.restarted.set)
        cls.server = make_server(cls.guard, 0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.api = ApiClient(cls.server.server_address[1])
        cls.old_root = os.environ.get("PORTAO_ROOT")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.d)
        if cls.old_root is None:
            os.environ.pop("PORTAO_ROOT", None)
        else:
            os.environ["PORTAO_ROOT"] = cls.old_root

    def setUp(self):
        self.root = make_root("1.1.0", "1.0.0")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.environ["PORTAO_ROOT"] = self.root
        st = self.store.state
        st["update"] = copy.deepcopy(DEFAULT_STATE["update"])
        st["skip_update"] = ""
        st["history"] = []
        self.restarted.clear()
        self.guard.fail_times = []
        self.guard._upd_try = 0
        self.gh.release, self.gh.files = None, {}
        self.pw = {"password": "senha-forte"}

    def call(self, path, **extra):
        return self.api.call(path, {**self.pw, **extra})

    def ptrs(self):
        return updater.read_pointer("current", self.root), updater.read_pointer("previous", self.root)

    def test_notice_is_public_but_actions_need_password(self):
        self.gh.publish("9.9.9", notes="Corrige o bug X")
        r = self.call("/api/admin/update_check")
        self.assertTrue(r["ok"] and r["available"], r)
        st = self.api.status()  # o aviso aparece para a interface (sem senha)...
        self.assertEqual(st["update"], {"available": True, "version": "9.9.9", "needs_reinstall": False})
        self.assertEqual(st["version"], __version__)
        self.assertNotIn("Corrige", str(st))  # ...mas as notas só aparecem para o responsável
        info = self.call("/api/admin/update_info")
        self.assertEqual((info["latest"], info["notes"], info["previous"]), ("9.9.9", "Corrige o bug X", "1.0.0"))
        for path in ("update_check", "update_install", "update_rollback", "update_info"):
            r = self.api.call("/api/admin/" + path, {"password": "errada"})
            self.assertFalse(r["ok"], path)
            self.assertEqual(r["message"], "Senha incorreta.")
        self.assertEqual(self.ptrs(), ("1.1.0", "1.0.0"))
        self.assertFalse(self.restarted.is_set())

    def test_install_with_password_switches_and_restarts(self):
        self.gh.publish("9.9.9")
        self.call("/api/admin/update_check")
        r = self.call("/api/admin/update_install")
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.restarted.wait(5), "pediu reinício do serviço")
        self.assertEqual(self.ptrs(), ("9.9.9", "1.1.0"))
        hist = self.call("/api/admin/history")["history"]
        self.assertTrue(any(h["kind"] == "update" and h["ok"] and "9.9.9" in h["detail"] for h in hist), hist)

    def test_failed_install_changes_nothing_and_is_logged(self):
        self.gh.publish("9.9.9", sha="0" * 64)
        self.call("/api/admin/update_check")
        r = self.call("/api/admin/update_install")
        self.assertFalse(r["ok"])
        self.assertIn("não confere", r["message"])
        self.assertEqual(self.ptrs(), ("1.1.0", "1.0.0"))
        self.assertEqual(stage_dirs(self.root), [])
        self.assertFalse(self.restarted.wait(0.3))
        hist = self.call("/api/admin/history")["history"]
        self.assertTrue(any(h["kind"] == "update" and not h["ok"] for h in hist))

    def test_install_without_available_update(self):
        r = self.call("/api/admin/update_install")
        self.assertFalse(r["ok"])
        self.assertIn("Não há atualização", r["message"])

    def test_needs_reinstall_is_flagged_and_refused(self):
        self.gh.publish("9.9.9", level=5)
        self.call("/api/admin/update_check")
        self.assertTrue(self.api.status()["update"]["needs_reinstall"])
        r = self.call("/api/admin/update_install")
        self.assertFalse(r["ok"])
        self.assertIn("instalar.ps1", r["message"])

    def test_rollback_and_no_more_nagging_about_that_version(self):
        self.gh.publish("9.9.9")
        self.call("/api/admin/update_check")
        self.assertTrue(self.api.status()["update"]["available"])
        updater.write_pointer("current", "9.9.9", self.root)  # como se a 9.9.9 estivesse ativa...
        os.makedirs(os.path.join(self.root, "versions", "9.9.9", "portao"))
        with open(os.path.join(self.root, "versions", "9.9.9", "portao", "__init__.py"), "w") as f:
            f.write('__version__ = "9.9.9"\n')
        updater.write_pointer("previous", "1.1.0", self.root)
        r = self.call("/api/admin/update_rollback")  # ...e o responsável voltasse
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.restarted.wait(5))
        self.assertEqual(self.ptrs(), ("1.1.0", "9.9.9"))
        self.assertFalse(self.api.status()["update"]["available"], "não avisa de novo da versão que acabou de ser abandonada")
        self.gh.publish("9.9.10")
        self.call("/api/admin/update_check")
        self.assertEqual(self.api.status()["update"]["version"], "9.9.10", "mas avisa de uma ainda mais nova")

    def test_rollback_without_previous_version(self):
        os.remove(os.path.join(self.root, "previous.txt"))
        r = self.call("/api/admin/update_rollback")
        self.assertFalse(r["ok"])
        self.assertIn("anterior", r["message"])
        self.assertFalse(self.restarted.is_set())

    def test_check_errors_are_reported(self):
        r = self.call("/api/admin/update_check")  # nenhuma versão publicada
        self.assertFalse(r["ok"])
        info = self.call("/api/admin/update_info")
        self.assertIn("Não achei versões", info["error"])
        self.store.update_config({"update": {"repo": ""}})
        try:
            self.assertIn("Informe o repositório", self.call("/api/admin/update_check")["message"])
        finally:
            self.store.update_config({"update": {"repo": REPO}})

    def test_background_check_runs_by_itself(self):
        self.gh.publish("9.9.9")
        self.guard.maybe_check_updates(time.time())
        end = time.time() + 5
        while time.time() < end and self.store.state["update"]["latest"] != "9.9.9":
            time.sleep(0.05)
        self.assertEqual(self.store.state["update"]["latest"], "9.9.9")
        calls = len(self.gh.calls)
        self.guard.maybe_check_updates(time.time())  # recém checado: não repete
        time.sleep(0.2)
        self.assertEqual(len(self.gh.calls), calls)

    def test_background_check_off_when_disabled_or_no_repo(self):
        self.gh.publish("9.9.9")
        self.store.update_config({"update": {"enabled": False}})
        try:
            self.guard.maybe_check_updates(time.time())
            time.sleep(0.2)
            self.assertEqual(self.gh.calls, [])
        finally:
            self.store.update_config({"update": {"enabled": True}})

    def test_invalid_repo_is_rejected_when_saving(self):
        r = self.call("/api/admin/save", config={"update": {"repo": "https://evil.example/x y"}})
        self.assertTrue(r["ok"])
        self.assertTrue(any("Repositório" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(self.store.config["update"]["repo"], REPO)

    def test_going_back_automatically_is_noticed_at_startup(self):
        self.store.state["last_version"] = "9.0.0"  # na última vez rodava a 9.0.0; agora sobe a atual (menor)
        g = Guard(self.store, ai=FakeAI(), ops=FakeOps(), get=self.gh.get, restart=lambda: None)
        self.assertEqual(self.store.state["skip_update"], "9.0.0")
        self.assertEqual(self.store.state["last_version"], __version__)
        self.assertTrue(any(h["kind"] == "update" and not h["ok"] and "voltou" in h["detail"] for h in self.store.state["history"]))
        self.assertFalse(g.update_available())


class Network(unittest.TestCase):
    """Erros de rede: o motivo real aparece e, no Windows, o curl do sistema é a segunda via."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.args = os.path.join(self.d, "args.txt")

    def fake_curl(self, body):
        path = os.path.join(self.d, "curl")
        with open(path, "w") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"" + self.args + "\"\n" + body + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def get(self, exc, curl=None, **kw):
        with mock.patch("urllib.request.urlopen", side_effect=exc), mock.patch.object(updater, "curl_path", return_value=curl):
            return updater.http_get("https://api.github.com/repos/dono/portao/releases/latest", **{"limit": 1000, **kw})

    def message_of(self, exc, curl=None):
        with self.assertRaises(updater.UpdateError) as cm:
            self.get(exc, curl)
        return str(cm.exception)

    def test_reasons_are_explained(self):
        cases = [
            (urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")), "certificado"),
            (urllib.error.URLError(ssl.SSLError(1, "handshake")), "conexão segura"),
            (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "DNS"),
            (TimeoutError("timed out"), "demorou demais"),
            (urllib.error.URLError(ConnectionRefusedError(10061, "recusada")), "bloqueada"),
            (urllib.error.URLError(PermissionError(13, "proibido")), "bloqueada"),
            (urllib.error.URLError(ConnectionResetError(10054, "reset")), "interrompida"),
            (urllib.error.URLError(OSError("algo estranho")), "falha de rede"),
        ]
        for exc, word in cases:
            with self.subTest(word):
                msg = self.message_of(exc)
                self.assertIn("Não consegui falar com o GitHub", msg)
                self.assertIn(word, msg)
                self.assertIn("[", msg)  # o motivo técnico não fica escondido

    def test_http_errors_keep_their_own_messages_and_skip_curl(self):
        curl = self.fake_curl("echo nao deveria rodar")
        for code, word in ((404, "Não achei versões"), (403, "limitou"), (500, "HTTP 500")):
            with self.subTest(code):
                exc = urllib.error.HTTPError("https://x", code, "m", {}, None)
                self.assertIn(word, self.message_of(exc, curl))
        self.assertFalse(os.path.exists(self.args), "com resposta do GitHub não há segunda via")

    def test_curl_is_the_second_way(self):
        curl = self.fake_curl("printf 'conteudo do github'")
        data = self.get(urllib.error.URLError(ssl.SSLCertVerificationError(1, "x")), curl)
        self.assertEqual(data, b"conteudo do github")
        with open(self.args) as f:
            args = f.read().split("\n")
        for must in ("--fail", "--silent", "--proto", "=https", "--proto-redir", "--max-filesize", "1000"):
            self.assertIn(must, args)
        self.assertEqual(args[args.index("--") + 1], "https://api.github.com/repos/dono/portao/releases/latest")

    def test_curl_result_keeps_the_limit_and_the_status_messages(self):
        curl = self.fake_curl("head -c 2000 /dev/zero")
        with self.assertRaises(updater.UpdateError) as cm:
            self.get(urllib.error.URLError(OSError("x")), curl)
        self.assertIn("grande demais", str(cm.exception))
        curl = self.fake_curl("echo 'curl: (22) The requested URL returned error: 404' >&2; exit 22")
        self.assertIn("Não achei versões", self.message_of(urllib.error.URLError(OSError("x")), curl))

    def test_both_ways_failing_tells_both_reasons(self):
        curl = self.fake_curl("echo 'curl: (6) Could not resolve host' >&2; exit 6")
        msg = self.message_of(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), curl)
        self.assertIn("DNS", msg)
        self.assertIn("curl do Windows também falhou", msg)
        self.assertIn("Could not resolve host", msg)

    def test_missing_or_broken_curl_does_not_hide_the_first_error(self):
        msg = self.message_of(urllib.error.URLError(socket.gaierror(1, "x")), os.path.join(self.d, "nao-existe"))
        self.assertIn("DNS", msg)
        self.assertIn("curl do Windows também falhou", msg)

    def test_curl_path_only_on_windows(self):
        if os.name != "nt":
            self.assertIsNone(updater.curl_path())

    def test_guard_shows_the_real_reason_in_the_panel(self):
        exc = urllib.error.URLError(ssl.SSLCertVerificationError(1, "unable to get local issuer certificate"))
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        store = Store(d)
        store.set_password("senha-forte")
        store.update_config({"update": {"repo": REPO, "enabled": True}})
        with mock.patch("urllib.request.urlopen", side_effect=exc), mock.patch.object(updater, "curl_path", return_value=None):
            g = Guard(store, ai=FakeAI(), ops=FakeOps(), restart=lambda: None)
            with self.assertRaises(Exception):
                g.update_check()
        self.assertIn("certificado", store.state["update"]["error"])
        self.assertIn("unable to get local issuer certificate", store.state["update"]["error"])


if __name__ == "__main__":
    unittest.main()
