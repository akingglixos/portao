"""Testes do núcleo (sem rede, sem Windows). Rodar:  python -m unittest discover -s tests -v"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from portao import ai_check, chess_check, osops  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import Store  # noqa: E402
from portao.guard import Guard, make_server  # noqa: E402

NOW = 1_800_000_000


def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def wr(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def pgn(moves):
    body = " ".join(f"{i}. e4 e5" for i in range(1, moves + 1))
    return f'[Event "x"]\n[Result "1-0"]\n\n{body} 1-0'


def game(url, end, me="kid", result="win", opp_result="resigned", moves=20, rated=True, tc="blitz", opp="rival"):
    return {
        "url": url, "end_time": end, "rated": rated, "time_class": tc, "rules": "chess", "pgn": pgn(moves),
        "white": {"username": me, "result": result}, "black": {"username": opp, "result": opp_result},
    }


class OsOps(unittest.TestCase):
    def test_clean_domain(self):
        self.assertEqual(osops.clean_domain("https://www.YouTube.com/watch?v=1"), "youtube.com")
        self.assertEqual(osops.clean_domain("reddit.com:443/r/x"), "reddit.com")
        for bad in ("", "localhost", "a b.com", "x@y.com", "no_dot", "-a.com"):
            self.assertEqual(osops.clean_domain(bad), "", bad)

    def test_clean_process_protects_system(self):
        self.assertEqual(osops.clean_process("Discord.EXE"), "discord.exe")
        for bad in ("explorer.exe", "python.exe", "svchost.exe", "a/b.exe", "..\\x.exe", ""):
            self.assertEqual(osops.clean_process(bad), "", bad)

    def test_hosts_roundtrip_keeps_user_lines(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "hosts")
        original = "127.0.0.1 localhost\n# minha linha\n10.0.0.5 nas\n"
        wr(p, original)
        self.assertTrue(osops.apply_hosts(["youtube.com"], p))
        txt = rd(p)
        self.assertIn("0.0.0.0 youtube.com", txt)
        self.assertIn("0.0.0.0 www.youtube.com", txt)
        self.assertIn("10.0.0.5 nas", txt)
        self.assertFalse(osops.apply_hosts(["youtube.com"], p), "idempotente")
        self.assertTrue(osops.apply_hosts(["twitch.tv"], p))
        self.assertNotIn("youtube.com", rd(p))
        self.assertTrue(osops.apply_hosts([], p))
        self.assertEqual(rd(p), original)
        self.assertFalse(osops.apply_hosts([], p))
        shutil.rmtree(d)

    def test_hosts_missing_end_marker_does_not_eat_user_lines(self):
        txt = "\n".join(["127.0.0.1 localhost", osops.BEGIN, "0.0.0.0 a.com", "10.1.1.1 meu-servidor", "# fim"])
        out = osops.strip_block(txt)
        self.assertIn("10.1.1.1 meu-servidor", out)
        self.assertIn("# fim", out)
        self.assertNotIn("0.0.0.0 a.com", out)

    def test_kill_blocked(self):
        d = tempfile.mkdtemp()
        exe = os.path.join(d, "portao_vitima")
        shutil.copy(shutil.which("sleep"), exe)
        proc = subprocess.Popen([exe, "60"])
        time.sleep(0.4)
        self.assertEqual(osops.kill_blocked(["portao_vitima"]), ["portao_vitima"])
        proc.wait(timeout=5)
        self.assertNotEqual(proc.returncode, None)
        self.assertEqual(osops.kill_blocked(["portao_vitima"]), [])
        shutil.rmtree(d)


class Core(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.s = Store(self.d)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_password(self):
        self.assertFalse(self.s.has_password())
        self.s.set_password("segredo123")
        self.assertTrue(self.s.check_password("segredo123"))
        self.assertFalse(self.s.check_password("errada"))
        self.assertTrue(Store(self.d).check_password("segredo123"), "persistiu")
        self.assertNotIn("segredo123", rd(os.path.join(self.d, "config.json")))

    def test_grant_accumulates_and_caps(self):
        self.s.config["max_unlock_minutes"] = 100
        self.assertEqual(self.s.grant(60, "t", now=NOW), 3600)
        self.assertEqual(self.s.grant(30, "t", now=NOW), 5400)
        self.assertEqual(self.s.grant(60, "t", now=NOW), 6000, "teto de 100 min")
        self.s.consume(5999)
        self.assertFalse(self.s.locked())
        self.s.consume(5)
        self.assertTrue(self.s.locked())
        self.assertEqual(self.s.remaining(), 0, "nunca fica negativo")

    def test_update_config_cleans_and_never_sets_password(self):
        self.s.set_password("abcdef")
        w = self.s.update_config({
            "password": "hack", "mode": "screen", "chess": {"minutes_per_win": "5", "username": "x y", "time_classes": ["blitz", "foo"]},
            "blocked_domains": ["https://www.Discord.com/app", "lixo"], "blocked_processes": "Steam\nexplorer.exe\nPython.exe",
            "evil": 1, "ai": {"provider": "nada", "base_url": "ftp://x"},
        })
        c = self.s.config
        self.assertTrue(self.s.check_password("abcdef"))
        self.assertEqual(c["mode"], "screen")
        self.assertEqual(c["chess"]["minutes_per_win"], 5)
        self.assertEqual(c["chess"]["time_classes"], ["blitz"])
        self.assertEqual(c["chess"]["username"], "")
        self.assertEqual(c["blocked_domains"], ["discord.com"])
        self.assertNotIn("explorer.exe", c["blocked_processes"])
        self.assertNotIn("evil", c)
        self.assertEqual(c["ai"]["provider"], "anthropic")
        self.assertTrue(len(w) >= 4, w)

    def test_text_reuse(self):
        self.s.mark_text_used("Dom Casmurro", "Bentinho e Capitu...", NOW)
        self.assertTrue(self.s.text_used("Outro", "bentinho e   CAPITU", 30, NOW))
        self.assertTrue(self.s.text_used("dom casmurro!", "texto novo", 30, NOW + 86400))
        self.assertFalse(self.s.text_used("dom casmurro", "texto novo", 30, NOW + 31 * 86400))
        self.assertFalse(self.s.text_used("Outro livro", "algo diferente", 30, NOW))


class Chess(unittest.TestCase):
    CFG = {"window_hours": 24, "time_classes": ["blitz", "rapid"], "rated_only": True, "min_moves": 10}

    def fetcher(self, games):
        def f(url):
            if url.endswith("/games/archives"):
                return {"archives": ["https://x/2026/11", "https://x/2026/12"]}
            return {"games": games if url.endswith("12") else []}
        return f

    def test_count_moves(self):
        self.assertEqual(chess_check.count_moves(pgn(25)), 25)
        self.assertEqual(chess_check.count_moves(pgn(0)), 0)
        self.assertEqual(chess_check.count_moves('[a "b"]\n\n1. e4 {[%clk 0:03:00]} 1... e5 {[%clk 0:03:00]} 2. Nf3 1-0'), 2)

    def test_filters(self):
        t = NOW - 3600
        games = [
            game("ok1", t), game("ok2", t - 10, me="Kid"),
            game("loss", t, result="resigned", opp_result="win"),
            game("abandon", t, opp_result="abandoned"),
            game("short", t, moves=4),
            game("casual", t, rated=False),
            game("bullet", t, tc="bullet"),
            game("old", NOW - 30 * 3600),
            game("used", t),
            game("other", t, me="alguem"),
        ]
        wins = chess_check.find_wins("KID", self.CFG, ["used"], NOW, self.fetcher(games))
        self.assertEqual([w["url"] for w in wins], ["ok2", "ok1", "abandon"])

    def test_black_side_and_bad_user(self):
        g = game("b", NOW - 100)
        g["white"], g["black"] = {"username": "rival", "result": "resigned"}, {"username": "kid", "result": "win"}
        self.assertEqual(len(chess_check.find_wins("kid", self.CFG, [], NOW, self.fetcher([g]))), 1)
        with self.assertRaises(chess_check.ChessError):
            chess_check.find_wins("a b", self.CFG, [], NOW, self.fetcher([]))


class FakeAI:
    """Substitui a IA nos testes do serviço."""
    def __init__(self):
        self.mode = "followup"
        self.calls = 0
        self.ages = []

    def configured(self, cfg):
        return True

    def judge_summary(self, cfg, kind, title, text, followup, age=10):
        self.calls += 1
        self.ages.append(age)
        if "rejeitar" in text:
            return {"decision": "reject", "feedback": "Vago.", "questions": []}
        if followup:
            return {"decision": "followup", "feedback": "", "questions": ["Quem é o vilão?", "Como termina?"]}
        return {"decision": "approve", "feedback": "Boa!", "questions": []}

    def judge_answers(self, cfg, kind, title, text, qa, age=10):
        self.calls += 1
        self.ages.append(age)
        ok = all("certo" in a for _, a in qa)
        return {"decision": "approve" if ok else "reject", "feedback": "ok" if ok else "não bateu"}

    def ask(self, cfg, system, user, max_tokens=0):
        return "OK"


class FakeOps:
    def __init__(self):
        self.killed_calls, self.hosts, self.disc = [], None, 0

    def kill_blocked(self, names):
        self.killed_calls.append(list(names))
        return names[:1]

    def apply_hosts(self, domains, path=None):
        changed = domains != self.hosts
        self.hosts = list(domains)
        return changed

    def flush_dns(self):
        pass

    def disconnect_active_session(self):
        self.disc += 1


class GuardApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.store = Store(cls.d)
        cls.store.set_password("senha-forte")
        cls.store.update_config({
            "chess": {"username": "kid", "minutes_per_win": 45},
            "summary": {"min_words": 10, "unlock_minutes": 30},
            "blocked_domains": ["youtube.com"], "blocked_processes": ["discord"],
            "ai": {"api_key": "x"},
            "daily_reset": {"enabled": False},  # a virada do dia tem testes próprios (test_daily.py), com horários fixos
        })
        cls.games = []
        cls.ai, cls.ops = FakeAI(), FakeOps()
        cls.guard = Guard(cls.store, fetch=cls.fetch, ai=cls.ai, ops=cls.ops)
        cls.server = make_server(cls.guard, 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.api = ApiClient(cls.port)

    @classmethod
    def fetch(cls, url):
        if url.endswith("/games/archives"):
            return {"archives": ["https://x/2026/12"]}
        if url.startswith("https://api.chess.com/pub/player/") and "/games" not in url:
            return {"username": "kid"}
        return {"games": cls.games}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.d)

    def setUp(self):
        self.guard.chess_last = 0
        self.guard.ai_calls = []
        self.guard.fail_times = []
        self.store.relock("teste")
        self.store.state["last_seen"] = 0
        self.store.state["consumed_games"] = []
        self.store.state["used_texts"] = []
        self.__class__.games = []

    # -- segurança da porta local
    def test_rejects_browser_like_requests(self):
        import http.client
        cases = ({}, {"X-Portao": "1", "Origin": "https://evil.com"}, {"X-Portao": "1", "Host": "evil.com"})
        for headers in cases:  # sem o cabeçalho do Portão / com Origin de site / com Host trocado
            c = http.client.HTTPConnection("127.0.0.1", self.port)
            c.request("GET", "/api/status", headers=headers)
            self.assertEqual(c.getresponse().status, 403, headers)
            c.close()
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", "/api/status", headers={"X-Portao": "1"})
        self.assertEqual(c.getresponse().status, 200)
        c.close()

    def test_status_hides_secrets(self):
        st = self.api.status()
        self.assertTrue(st["locked"] and st["ai_ready"])
        self.assertNotIn("api_key", str(st))
        self.assertNotIn("password", st)

    # -- xadrez
    def test_chess_flow(self):
        t = time.time() - 600
        r = self.api.call("/api/chess/check", {})
        self.assertFalse(r["ok"], "sem vitória, sem tempo")
        self.assertTrue(self.api.status()["locked"])
        self.guard.chess_last = 0
        self.__class__.games = [game("g1", t)]
        r = self.api.call("/api/chess/check", {})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["added"], 45)
        self.assertAlmostEqual(r["remaining"], 45 * 60, delta=5)
        self.assertFalse(self.api.status()["locked"])
        self.guard.chess_last = 0
        self.__class__.games = [game("g1", t), game("g2", t + 1), game("g3", t + 2)]
        r = self.api.call("/api/chess/check", {})
        self.assertEqual(r["added"], 90, "g1 já foi usada; g2 e g3 somam")
        self.assertAlmostEqual(r["remaining"], 135 * 60, delta=5)
        self.assertEqual(self.store.state["consumed_games"], ["g1", "g2", "g3"])
        self.guard.chess_last = 0
        self.assertFalse(self.api.call("/api/chess/check", {})["ok"], "cada vitória só vale uma vez")

    def test_chess_rate_limit(self):
        self.api.call("/api/chess/check", {})
        r = self.api.call("/api/chess/check", {})
        self.assertFalse(r["ok"])
        self.assertIn("Aguarde", r["message"])

    # -- resumo
    def words(self, n=15, extra=""):
        syl = ["ma", "ne", "ri", "to", "lu", "ba"]  # palavras diferentes entre si (o filtro local barra texto repetido)
        return " ".join(syl[i % 6] + syl[(i // 6) % 6] + syl[(i // 36) % 6] + "a" for i in range(n)) + " " + extra

    def test_summary_followup_flow(self):
        r = self.api.call("/api/summary/start", {"kind": "livro", "title": "Dom Casmurro", "text": self.words()})
        self.assertEqual(r["decision"], "followup", r)
        self.assertEqual(len(r["questions"]), 2)
        self.assertTrue(self.api.status()["locked"])
        bad = self.api.call("/api/summary/answer", {"session_id": r["session_id"], "answers": ["não sei bem", "talvez"]})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["decision"], "reject", bad)
        again = self.api.call("/api/summary/answer", {"session_id": r["session_id"], "answers": ["certo", "certo"]})
        self.assertFalse(again["ok"], "só uma tentativa por etapa")
        self.guard.ai_calls = []
        r = self.api.call("/api/summary/start", {"kind": "livro", "title": "Dom Casmurro", "text": self.words(extra="b")})
        ok = self.api.call("/api/summary/answer", {"session_id": r["session_id"], "answers": ["isso está certo A", "isso está certo B"]})
        self.assertTrue(ok["ok"], ok)
        self.assertFalse(self.api.status()["locked"])
        self.assertEqual(self.store.state["summaries"][-1]["title"], "Dom Casmurro")
        self.guard.ai_calls = []
        dup = self.api.call("/api/summary/start", {"kind": "livro", "title": "Dom Casmurro", "text": self.words(extra="c")})
        self.assertFalse(dup["ok"])
        self.assertIn("30 dias", dup["message"])

    def test_summary_validation_and_reject(self):
        r = self.api.call("/api/summary/start", {"kind": "livro", "title": "X1", "text": "curto"})
        self.assertIn("pelo menos 10", r["message"])
        r = self.api.call("/api/summary/start", {"kind": "jogo", "title": "X1", "text": self.words()})
        self.assertFalse(r["ok"])
        r = self.api.call("/api/summary/start", {"kind": "filme", "title": "Titanic", "text": self.words(extra="rejeitar")})
        self.assertEqual(r["decision"], "reject")
        self.assertTrue(self.api.status()["locked"])

    def test_summary_ai_throttle(self):
        calls = self.ai.calls
        self.api.call("/api/summary/start", {"kind": "filme", "title": "Matrix", "text": self.words(extra="rejeitar")})
        r = self.api.call("/api/summary/start", {"kind": "filme", "title": "Matrix 2", "text": self.words(extra="rejeitar 2")})
        self.assertIn("espere", r["message"])
        self.assertEqual(self.ai.calls, calls + 1)

    # -- responsável
    def test_admin_auth_and_lockout(self):
        r = self.api.call("/api/admin/config", {"password": "errada"})
        self.assertFalse(r["ok"])
        for _ in range(4):
            self.api.call("/api/admin/config", {"password": "errada"})
        r = self.api.call("/api/admin/config", {"password": "senha-forte"})
        self.assertFalse(r["ok"])
        self.assertIn("Muitas tentativas", r["message"])
        self.guard.fail_times = []
        r = self.api.call("/api/admin/config", {"password": "senha-forte"})
        self.assertTrue(r["ok"])
        self.assertNotIn("password", r["config"])
        self.assertEqual(r["config"]["ai"]["api_key"], "")
        self.assertTrue(r["config"]["ai"]["api_key_set"])

    def test_admin_save_keeps_key_and_grants(self):
        pw = "senha-forte"
        r = self.api.call("/api/admin/save", {"password": pw, "config": {"ai": {"api_key": "", "model": "m2"}, "chess": {"minutes_per_win": 4}}})
        self.assertTrue(r["ok"])
        self.assertEqual(self.store.config["ai"]["api_key"], "x")
        self.assertEqual(self.store.config["ai"]["model"], "m2")
        self.api.call("/api/admin/save", {"password": pw, "config": {"chess": {"minutes_per_win": 45}}})
        r = self.api.call("/api/admin/grant", {"password": pw, "minutes": 10})
        self.assertTrue(r["ok"])
        self.assertFalse(self.api.status()["locked"])
        self.api.call("/api/admin/lock", {"password": pw})
        self.assertTrue(self.api.status()["locked"])
        self.assertTrue(self.api.call("/api/admin/history", {"password": pw})["history"])
        self.assertTrue(self.api.call("/api/admin/test_ai", {"password": pw})["ok"])
        self.assertIn("Conta encontrada", self.api.call("/api/admin/test_chess", {"password": pw})["message"])
        self.assertFalse(self.api.call("/api/admin/password", {"password": pw, "new_password": "123"})["ok"])

    # -- vigilância
    def test_tick_enforces_and_releases(self):
        self.ops.killed_calls.clear()
        self.guard.tick()
        self.assertEqual(self.ops.hosts, ["youtube.com"])
        self.assertEqual(self.ops.killed_calls[-1], ["discord"])
        self.assertEqual(self.store.state["last_blocked"], "discord")
        self.store.grant(10, "t")
        self.guard.tick()
        self.assertEqual(self.ops.hosts, [])

    def test_clock_rollback_keeps_balance_and_closes_play_window(self):
        self.store.grant(120, "t", now=NOW)
        self.guard.tick(now=NOW + 3600)
        self.store.state["challenge_until"] = NOW + 3700
        self.guard.tick(now=NOW + 60)  # relógio voltou 1 h
        self.assertEqual(self.store.state["challenge_until"], 0)
        self.assertAlmostEqual(self.store.remaining(), 7200, delta=5, msg="o saldo não depende do relógio")

    def test_screen_mode_play_window_and_disconnect(self):
        self.store.update_config({"mode": "screen", "play_window_minutes": 30, "play_windows_per_day": 2})
        try:
            self.store.state["play_starts"] = []
            r = self.api.call("/api/play/start", {})
            self.assertTrue(r["ok"], r)
            st = self.api.status()
            self.assertTrue(st["locked"] and st["playing"])
            self.assertAlmostEqual(st["play_remaining"], 1800, delta=5)
            self.ops.disc = 0
            self.guard.last_ui = 0
            self.guard.last_disc = 0
            self.guard.tick()
            self.assertEqual(self.ops.disc, 0, "durante a janela de jogo não derruba a sessão")
            self.store.state["challenge_until"] = 0
            self.guard.tick()
            self.assertEqual(self.ops.disc, 1, "bloqueado e sem interface => sai da sessão")
            self.guard.tick()
            self.assertEqual(self.ops.disc, 1, "respeita a carência entre saídas")
            self.guard.last_ui = time.time()
            self.guard.last_disc = 0
            self.guard.tick()
            self.assertEqual(self.ops.disc, 1, "interface ativa => não derruba")
            self.api.call("/api/play/start", {})
            self.store.state["challenge_until"] = 0
            r = self.api.call("/api/play/start", {})
            self.assertFalse(r["ok"], "limite diário de janelas")
        finally:
            self.store.update_config({"mode": "programs"})


class AIParsing(unittest.TestCase):
    def test_parse_and_judge(self):
        self.assertEqual(ai_check.parse_json('texto {"a": 1} fim')["a"], 1)
        with self.assertRaises(ai_check.AIError):
            ai_check.parse_json("sem json")
        real_ask = ai_check.ask
        try:
            ai_check.ask = lambda *a, **k: '```json\n{"decision":"followup","feedback":"hm","questions":["a?","b?"]}\n```'
            r = ai_check.judge_summary({}, "livro", "T", "x", True)
            self.assertEqual(r["decision"], "followup")
            ai_check.ask = lambda *a, **k: '{"decision":"approve","feedback":"ok"}'
            self.assertEqual(ai_check.judge_summary({}, "livro", "T", "x", False)["decision"], "approve")
            with self.assertRaises(ai_check.AIError):  # com etapa de perguntas ligada, 'approve' sem perguntas não vale
                ai_check.judge_summary({}, "livro", "T", "x", True)
            ai_check.ask = lambda *a, **k: '{"decision":"talvez"}'
            with self.assertRaises(ai_check.AIError):
                ai_check.judge_answers({}, "livro", "T", "x", [("q", "a")])
        finally:
            ai_check.ask = real_ask


if __name__ == "__main__":
    unittest.main()
