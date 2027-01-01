"""Acesso remoto, lado do PC: conectar, enviar situação, executar comandos. O site aqui é de mentira."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from test_all import FakeAI, FakeOps  # noqa: E402

from portao import remote  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import Store  # noqa: E402
from portao.guard import Guard, make_server  # noqa: E402

TOKEN = "ab" * 32
URL = "https://portao.exemplo.workers.dev"


class FakeSite:
    def __init__(self):
        self.calls, self.commands, self.fail, self.watching, self.need_full = [], [], None, False, False

    def __call__(self, url, body, token=None):
        self.calls.append((url, json.loads(json.dumps(body)), token))
        if self.fail:
            raise self.fail
        if url.endswith("/pair"):
            return {"ok": True, "token": TOKEN}
        if url.endswith("/sync"):
            done = {r["id"] for r in body["results"]}
            self.commands = [c for c in self.commands if c["id"] not in done]
            return {"ok": True, "commands": list(self.commands), "watching": self.watching, "need_full": self.need_full}
        return {"ok": True}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.store = Store(self.d)
        self.store.set_password("senha-forte")
        self.store.update_config({"ai": {"api_key": "sk-segredo-da-ia"}, "update": {"repo": "dono/portao"}})
        self.guard = Guard(self.store, ops=FakeOps(), ai=FakeAI(), hosts_path=os.path.join(self.d, "hosts"))
        self.site = FakeSite()
        self.link = self.guard.link
        self.link.send = self.site

    def connect(self):
        self.link.pair(URL, "codigo-1234", "senha-do-site-boa")

    def command(self, ident, kind, **args):
        self.site.commands.append({"id": ident, "kind": kind, "args": args})

    def sent(self):
        return self.site.calls[-1][1]


class Pairing(Base):
    def test_password_never_leaves_and_token_is_kept(self):
        self.connect()
        url, body, token = self.site.calls[0]
        self.assertEqual((url, token), (URL + "/api/pc/pair", None))
        self.assertNotIn("senha-do-site-boa", json.dumps(body))
        expected = hashlib.pbkdf2_hmac("sha256", b"senha-do-site-boa", bytes.fromhex(body["salt"]), body["iterations"]).hex()
        self.assertEqual(body["verifier"], expected)
        self.assertGreaterEqual(body["iterations"], 600_000)
        self.assertEqual(Store(self.d).config["remote"], {"enabled": True, "url": URL, "token": TOKEN, "send_summaries": True})
        public = self.guard.public_config()
        self.assertEqual(public["remote"]["token"], "")

    def test_bad_input_does_not_call_the_site(self):
        for args in (("http://exemplo.com", "codigo", "senha-do-site-boa"), (URL, "", "senha-do-site-boa"),
                     (URL, "codigo", "curta"), ("https://a:b@exemplo.com", "codigo", "senha-do-site-boa")):
            with self.assertRaises(remote.RemoteError, msg=args):
                self.link.pair(*args)
        self.assertEqual(self.site.calls, [])

    def test_clean_url(self):
        self.assertEqual(remote.clean_url(" Portao.Exemplo.workers.dev/painel?x=1 "), "https://portao.exemplo.workers.dev")
        self.assertEqual(remote.clean_url("http://127.0.0.1:8787/"), "http://127.0.0.1:8787")

    def test_saving_panel_settings_cannot_touch_the_link(self):
        self.connect()
        self.guard.admin_save({"config": {"remote": {"url": "https://outro.com", "token": "", "enabled": False}, "mode": "screen"}})
        self.assertEqual(self.store.config["remote"]["url"], URL)
        self.assertEqual(self.store.config["remote"]["token"], TOKEN)

    def test_site_host_cannot_be_blocked(self):
        self.connect()
        warnings = self.store.update_config({"blocked_domains": ["portao.exemplo.workers.dev", "youtube.com"]})
        self.assertEqual(self.store.config["blocked_domains"], ["youtube.com"])
        self.assertEqual(len(warnings), 1)
        self.store.state["remote_block"]["sites"] = ["portao.exemplo.workers.dev"]
        self.assertEqual(self.guard.effective_blocks()[1], ["youtube.com"])

    def test_unpair(self):
        self.connect()
        self.assertTrue(self.link.unpair())
        self.assertEqual(self.site.calls[-1][::2], (URL + "/api/pc/unpair", TOKEN))
        self.assertEqual(self.store.config["remote"]["token"], "")
        self.connect()
        self.site.fail = remote.RemoteError("sem internet")
        self.assertFalse(self.link.unpair(), "avisa que o site ficou com os dados")
        self.assertEqual(self.store.config["remote"]["token"], "")


class Sync(Base):
    def setUp(self):
        super().setUp()
        self.connect()

    def test_nothing_secret_is_sent(self):
        self.store.keep_summary("livro", "Título", "texto do resumo", [("pergunta", "resposta")])
        self.link.sync()
        self.assertIn("texto do resumo", json.dumps(self.sent()), "os resumos vão por padrão")
        self.link.set_send_summaries(False)
        self.link.sync()
        raw = json.dumps(self.sent())
        for secret in ("sk-segredo-da-ia", TOKEN, self.store.config["password"]["hash"], "dono/portao", "texto do resumo"):
            self.assertNotIn(secret, raw)
        self.assertEqual(set(self.sent()["config"]), set(remote.SHARED))
        self.assertEqual(self.sent()["summaries"], [])
        self.link.set_send_summaries(True)
        self.link.sync()
        self.assertIn("texto do resumo", json.dumps(self.sent()))

    def test_long_summaries_fit_in_one_request(self):
        for i in range(30):
            self.store.keep_summary("livro", f"Livro {i}", "ã" * 5000, [("p" * 900, "r" * 3000)])
        self.link.set_send_summaries(True)
        self.link.sync()
        self.assertLess(len(json.dumps(self.sent(), ensure_ascii=False).encode("utf-8")), 250_000)
        self.assertEqual(self.sent()["summaries"][0]["title"], "Livro 29", "ficam os mais novos")

    def test_history_only_when_it_changes(self):
        self.link.sync()
        self.assertIn("history", self.sent())
        self.link.sync()
        self.assertNotIn("history", self.sent())
        self.store.log("lock", True, "novidade")
        self.link.sync()
        self.assertEqual(self.sent()["history"][0]["detail"], "novidade")
        self.site.need_full = True
        self.assertEqual(self.link.sync(), 1)
        self.site.need_full = False
        self.link.sync()
        self.assertIn("history", self.sent())

    def test_grant_pause_resume_lock(self):
        self.command("1", "grant", minutes=30)
        self.assertEqual(self.link.sync(), 1, "volta logo para contar o resultado")
        self.assertEqual(self.store.remaining(), 1800)
        self.link.sync()
        self.assertEqual(self.sent()["results"][0]["id"], "1")
        self.assertTrue(self.sent()["results"][0]["ok"])
        self.command("2", "pause")
        self.link.sync()
        self.assertTrue(self.store.state["paused"])
        self.command("3", "resume")
        self.link.sync()
        self.assertFalse(self.store.locked())
        self.command("4", "lock")
        self.link.sync()
        self.assertTrue(self.store.locked())
        self.assertEqual(self.store.remaining(), 0)

    def test_same_command_never_runs_twice(self):
        self.command("1", "grant", minutes=10)
        self.link.sync()
        self.site.fail = remote.RemoteError("caiu")
        self.assertGreaterEqual(self.link.step(), remote.IDLE)
        self.assertEqual(self.link.error, "caiu")
        self.site.fail = None
        self.link.sync()
        self.assertEqual(self.store.remaining(), 600)
        # o serviço reiniciou antes de entregar o resultado: o site manda de novo
        guard = Guard(Store(self.d), ops=FakeOps(), ai=FakeAI())
        site = FakeSite()
        site.commands = [{"id": "1", "kind": "grant", "args": {"minutes": 10}}]
        guard.link.send = site
        guard.link.sync()
        guard.link.sync()
        self.assertEqual(guard.store.remaining(), 600)
        self.assertTrue(site.calls[-1][1]["results"][0]["ok"])

    def test_options_from_site(self):
        self.command("1", "config", config={
            "blocked_domains": ["youtube.com", "isso não é site"], "chess": {"minutes_per_win": 15},
            "ai": {"api_key": "roubada", "base_url": "http://mal.exemplo"}, "password": {"hash": "x"},
            "update": {"repo": "mal/repo"}, "remote": {"url": "https://mal.exemplo"},
        })
        self.link.sync()
        c = self.store.config
        self.assertEqual((c["blocked_domains"], c["chess"]["minutes_per_win"]), (["youtube.com"], 15))
        self.assertEqual((c["ai"]["api_key"], c["update"]["repo"], c["remote"]["url"]), ("sk-segredo-da-ia", "dono/portao", URL))
        self.assertTrue(self.store.check_password("senha-forte"))
        self.link.sync()
        self.assertIn("ignorado", self.sent()["results"][0]["message"])

    def test_bad_commands_fail_without_stopping_the_queue(self):
        self.command("1", "formatar")
        self.command("2", "grant", minutes="muitos")
        self.command("3", "pause")  # sem tempo: não há o que pausar
        self.command("4", "grant", minutes=5)
        self.link.sync()
        self.link.sync()
        self.assertEqual([r["ok"] for r in self.sent()["results"]], [False, False, False, True])
        self.assertEqual(self.store.remaining(), 300)

    def test_waiting_times(self):
        self.assertEqual(self.link.sync(), remote.IDLE)
        self.site.watching = True
        self.assertEqual(self.link.sync(), remote.WATCHING)
        self.site.fail = remote.RemoteError("fora do ar")
        waits = [self.link.step() for _ in range(10)]
        self.assertEqual(waits, sorted(waits))
        self.assertEqual(waits[-1], remote.MAX_WAIT)
        self.site.fail = None
        self.link.step()
        self.assertEqual((self.link.error, self.link.failures), ("", 0))


class Routes(Base):
    def test_admin_routes_need_password(self):
        server = make_server(self.guard, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = ApiClient(server.server_address[1])
        body = {"url": URL, "code": "codigo-1234", "site_password": "senha-do-site-boa"}
        self.assertFalse(api.call("/api/admin/remote_pair", body)["ok"])
        self.assertEqual(self.site.calls, [])
        pw = {"password": "senha-forte"}
        self.assertTrue(api.call("/api/admin/remote_pair", {**body, **pw})["ok"])
        info = api.call("/api/admin/remote_info", pw)
        self.assertEqual((info["enabled"], info["url"]), (True, URL))
        self.assertNotIn(TOKEN, json.dumps(info))
        self.assertTrue(api.call("/api/admin/remote_unpair", pw)["ok"])
        self.assertFalse(api.call("/api/admin/remote_info", pw)["enabled"])


class Transport(unittest.TestCase):
    """O envio de verdade, contra um servidor local."""

    def serve(self, code, reply, headers=()):
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen.append((self.path, self.headers.get("Authorization"), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(reply)

        server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}", seen

    def test_windows_curl_keeps_the_token_off_the_command_line(self):
        seen = {}

        def run(cmd, input=None, **kw):
            seen["cmd"], seen["conf"] = cmd, input.decode()
            path = seen["conf"].split('data-binary = "@')[1].split('"')[0]
            with open(path, "rb") as f:
                seen["body"], seen["path"] = f.read(), path
            return subprocess.CompletedProcess(cmd, 0, b'{"ok": true, "n": 2}\n200', b"")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PORTAO_DIR": d}), \
                mock.patch.object(remote.subprocess, "run", run):
            self.assertEqual(remote._curl_post("curl.exe", URL + "/api/pc/sync", b'{"a":1}', TOKEN)["n"], 2)
            self.assertFalse(os.path.exists(seen["path"]), "o arquivo temporário é apagado")
        self.assertNotIn(TOKEN, " ".join(seen["cmd"]))
        self.assertIn(f"Authorization: Bearer {TOKEN}", seen["conf"])
        self.assertEqual(seen["body"], b'{"a":1}')
        self.assertNotIn("--location", seen["cmd"])

    def test_ok_and_error_messages(self):
        url, seen = self.serve(200, b'{"ok": true, "x": 1}')
        self.assertEqual(remote.post(url + "/api/pc/sync", {"a": "é"}, TOKEN)["x"], 1)
        self.assertEqual(seen[0][:2], ("/api/pc/sync", f"Bearer {TOKEN}"))
        url, _ = self.serve(403, '{"ok": false, "message": "Código errado."}'.encode())
        with self.assertRaisesRegex(remote.RemoteError, "Código errado") as ctx:
            remote.post(url, {})
        self.assertEqual(ctx.exception.code, 403)
        url, _ = self.serve(200, b"<html>outra coisa</html>")
        with self.assertRaisesRegex(remote.RemoteError, "não respondeu como o site"):
            remote.post(url, {})

    def test_never_follows_redirect_with_the_token(self):
        other, stolen = self.serve(200, b'{"ok": true}')
        url, _ = self.serve(307, b"", [("Location", other + "/x")])
        with self.assertRaises(remote.RemoteError):
            remote.post(url, {}, TOKEN)
        self.assertEqual(stolen, [])


if __name__ == "__main__":
    unittest.main()
