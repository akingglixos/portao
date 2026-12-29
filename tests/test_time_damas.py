"""Saldo de tempo (gasto só no uso), pausa, conversão do modelo antigo e damas no Lidraughts."""
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from portao import draughts_check, osops  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import DEFAULT_CONFIG, Store  # noqa: E402
from portao.guard import MAX_STEP, Guard, make_server  # noqa: E402
from test_all import FakeAI, FakeOps  # noqa: E402

NOW = time.time()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Ops(FakeOps):
    away = False

    def session_away(self):
        return self.away


def dgame(gid="d1", color="white", winner="white", status="mate", opp="rival", ai=None, rated=True, variant="brazilian",
          moves=40, end=None, fen=None, me="kid"):
    other = "black" if color == "white" else "white"
    them = {"aiLevel": ai} if ai is not None else ({"user": {"id": opp.lower(), "name": opp}} if opp else {})
    g = {"id": gid, "variant": variant, "rated": rated and ai is None, "status": status, "winner": winner,
         "lastMoveAt": int((end or NOW - 60) * 1000), "moves": " ".join(["32-28"] * moves),
         "players": {color: {"user": {"id": me, "name": me.upper()}}, other: them}}
    if fen:
        g["initialFen"] = fen
    return g


def ndjson(games):
    return "".join(json.dumps(g) + "\n" for g in games)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.store = Store(self.d)
        self.store.set_password("senha-forte")
        self.store.update_config({"blocked_domains": ["youtube.com"], "blocked_processes": ["discord"],
                                  "draughts": {"enabled": True, "username": "Kid"}})
        self.clock, self.ops, self.games = Clock(), Ops(), []
        self.guard = Guard(self.store, ops=self.ops, ai=FakeAI(), mono=self.clock, damas=self.damas)

    def damas(self, url):
        if "/api/games/" not in url:
            return json.dumps({"username": "Kid"})
        self.url = url
        return ndjson(self.games)

    def run_for(self, seconds, step=3):
        for _ in range(int(seconds // step)):
            self.clock.t += step
            self.guard.tick()


class Balance(Base):
    def test_spent_only_while_in_use(self):
        self.store.grant(10, "t")
        self.run_for(60)
        self.assertEqual(self.store.remaining(), 540)
        self.assertEqual(self.ops.hosts, [])
        self.ops.away = True  # Win+L ou tela de login
        self.run_for(600)
        self.assertEqual(self.store.remaining(), 540)
        self.assertFalse(self.guard.status()["counting"])
        self.ops.away = False
        self.run_for(30)
        self.assertEqual(self.store.remaining(), 510)

    def test_suspended_or_powered_off_costs_nothing_much(self):
        self.store.grant(10, "t")
        self.clock.t += 8 * 3600  # o PC ficou suspenso
        self.guard.tick()
        self.assertEqual(self.store.remaining(), 600 - MAX_STEP)

    def test_runs_out_locks_and_persists(self):
        self.store.grant(1, "t")
        self.run_for(30)
        self.assertLessEqual(Store(self.d).remaining(), 30 + 12, "o saldo vai para o disco durante o uso")
        self.run_for(60)
        self.assertTrue(self.store.locked())
        self.assertEqual(self.ops.hosts, ["youtube.com"])
        self.assertEqual(Store(self.d).remaining(), 0)

    def test_away_check_failing_counts_time(self):
        self.ops.session_away = lambda: 1 / 0
        self.store.grant(1, "t")
        self.run_for(30)
        self.assertEqual(self.store.remaining(), 30)


class PauseApi(Base):
    def setUp(self):
        super().setUp()
        server = make_server(self.guard, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.api = ApiClient(server.server_address[1])

    def test_pause_keeps_time_and_blocks(self):
        self.assertFalse(self.api.call("/api/pause", {})["ok"], "sem tempo não há o que pausar")
        self.store.grant(10, "t")
        self.clock.t += 6
        self.assertTrue(self.api.call("/api/pause", {})["ok"])
        self.assertEqual(self.store.remaining(), 594, "o uso até a pausa é descontado")
        self.assertEqual(self.ops.hosts, ["youtube.com"], "bloqueia na hora")
        st = self.api.status()
        self.assertTrue(st["paused"] and st["locked"] and not st["counting"])
        self.run_for(300)
        self.assertEqual(self.store.remaining(), 594)
        self.assertTrue(Store(self.d).state["paused"], "a pausa sobrevive a reiniciar o PC")
        self.clock.t += 900
        self.assertTrue(self.api.call("/api/resume", {})["ok"])
        self.assertEqual(self.store.remaining(), 594, "o tempo pausado não conta")
        self.assertEqual(self.ops.hosts, [])
        self.assertFalse(self.api.status()["locked"])

    def test_admin_grant_unpauses_and_lock_zeroes(self):
        self.store.grant(10, "t")
        self.api.call("/api/pause", {})
        r = self.api.call("/api/admin/grant", {"password": "senha-forte", "minutes": 5})
        self.assertTrue(r["ok"], r)
        self.assertFalse(self.store.state["paused"])
        self.assertEqual(self.store.remaining(), 900)
        self.api.call("/api/pause", {})
        self.api.call("/api/admin/lock", {"password": "senha-forte"})
        self.assertEqual((self.store.remaining(), self.store.state["paused"]), (0, False))

    def test_no_play_window_while_paused(self):
        self.store.update_config({"mode": "screen"})
        self.store.grant(10, "t")
        self.api.call("/api/pause", {})
        r = self.api.call("/api/play/start", {})
        self.assertFalse(r["ok"])
        self.assertIn("Retomar", r["message"])

    def test_draughts_adds_time_per_win(self):
        r = self.api.call("/api/draughts/check", {})
        self.assertFalse(r["ok"])
        self.guard.draughts_last = 0
        self.games = [dgame("a"), dgame("b")]
        r = self.api.call("/api/draughts/check", {})
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["added"], r["remaining"]), (40, 2400))
        self.assertIn("since=", self.url)
        self.guard.draughts_last = 0
        self.assertFalse(self.api.call("/api/draughts/check", {})["ok"], "cada vitória só vale uma vez")
        self.assertIn("Aguarde", self.api.call("/api/draughts/check", {})["message"])

    def test_wins_above_the_cap_are_kept_for_later(self):
        self.store.update_config({"max_unlock_minutes": 50})
        self.games = [dgame("a"), dgame("b"), dgame("c")]
        r = self.api.call("/api/draughts/check", {})
        self.assertEqual(r["added"], 40)
        self.assertIn("guardada", r["message"])
        self.assertEqual(self.store.state["consumed_games"], ["https://lidraughts.org/a", "https://lidraughts.org/b"])
        self.guard.draughts_last = 0
        r = self.api.call("/api/draughts/check", {})
        self.assertFalse(r["ok"], "não cabe: a vitória não é gasta")
        self.assertEqual(len(self.store.state["consumed_games"]), 2)

    def test_one_win_bigger_than_the_cap_still_counts(self):
        self.store.update_config({"max_unlock_minutes": 10})
        self.games = [dgame("a")]
        r = self.api.call("/api/draughts/check", {})
        self.assertEqual((r["added"], r["remaining"]), (10, 600))

    def test_admin_test_draughts(self):
        self.games = [dgame("a")]
        r = self.api.call("/api/admin/test_draughts", {"password": "senha-forte"})
        self.assertIn("Vitórias válidas nas últimas 24 h: 1", r["message"])
        self.assertEqual(self.store.state["consumed_games"], [], "testar não gasta a vitória")
        self.assertFalse(self.api.call("/api/admin/test_draughts", {"password": "x"})["ok"])

    def test_disabled_and_status_read_by_old_interface(self):
        self.store.update_config({"draughts": {"enabled": False}})
        self.assertIn("desligado", self.api.call("/api/draughts/check", {})["message"])
        st = self.api.status()
        for k in ("enabled", "username", "min_wins", "window_hours", "min_moves", "unlock_minutes", "rated_only"):
            self.assertIn(k, st["chess"], "a janela da 1.2.x precisa disso até se reabrir")


class DraughtsRules(unittest.TestCase):
    CFG = dict(DEFAULT_CONFIG["draughts"])

    def wins(self, games, consumed=(), **cfg):
        return draughts_check.find_wins("Kid", {**self.CFG, **cfg}, list(consumed), NOW, lambda url: ndjson(games))

    def test_valid_wins(self):
        games = [dgame("a"), dgame("b", color="black", winner="black", variant="standard", status="resign"),
                 dgame("c", ai=3, rated=False, variant="standard", status="outoftime")]
        self.assertEqual([w["url"][-1] for w in self.wins(games)], ["a", "b", "c"])

    def test_rejected(self):
        for name, g in {
            "perdeu": dgame(winner="black"),
            "empate": dgame(winner=None, status="draw"),
            "em andamento": dgame(status="started"),
            "rival saiu": dgame(status="timeout"),
            "rival não começou": dgame(status="noStart"),
            "variante": dgame(variant="antidraughts"),
            "posição montada": dgame(fen="W:W1:B2"),
            "curta": dgame(moves=8),
            "sem ranking": dgame(rated=False),
            "rival anônimo": dgame(opp="", rated=False),
            "contra si mesmo": dgame(opp="kid"),
            "de outra pessoa": dgame(me="outro"),
            "velha": dgame(end=NOW - 25 * 3600),
            "computador fraco": dgame(ai=2),
        }.items():
            self.assertEqual(self.wins([g]), [], name)

    def test_options(self):
        self.assertEqual(len(self.wins([dgame(rated=False)], rated_only=False)), 1)
        self.assertEqual(self.wins([dgame(opp="", rated=False)], rated_only=False), [], "anônimo nunca vale")
        self.assertEqual(self.wins([dgame(ai=8)], allow_computer=False), [])
        self.assertEqual(self.wins([dgame("a")], consumed=["https://lidraughts.org/a"]), [])

    def test_bad_input(self):
        for user in ("", "a", "x y", "../admin", "-abc"):
            with self.assertRaises(draughts_check.DraughtsError):
                draughts_check.find_wins(user, self.CFG, [], NOW, lambda url: "")
        with self.assertRaises(draughts_check.DraughtsError):
            draughts_check.find_wins("kid", self.CFG, [], NOW, lambda url: "<html>erro</html>")

    def test_protected_domain(self):
        self.assertTrue(osops.is_protected_domain("lidraughts.org"))


class Away(unittest.TestCase):
    def info(self, flags, sid=1, level=1):
        return struct.pack("<IIIII", level, 0, sid, 0, flags) + b"\0" * 40

    def test_only_certain_answers(self):
        user = "crianca\0".encode("utf-16-le")
        nobody = "\0".encode("utf-16-le")
        f = osops.away_from_info
        self.assertTrue(f(1, user, self.info(0)), "sessão bloqueada")
        self.assertFalse(f(1, user, self.info(1)), "em uso")
        self.assertTrue(f(1, nobody, None), "tela de login")
        for args in ((0xFFFFFFFF, None, None), (1, None, None), (1, user, None), (1, user, b"\0" * 8),
                     (1, user, self.info(0, sid=2)), (1, user, self.info(0, level=0)), (1, user, self.info(0xFFFFFFFF))):
            self.assertFalse(f(*args), args)


class Migration(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def write(self, name, data):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def boot(self):
        s = Store(self.d)
        Guard(s, ops=Ops())
        return s

    def test_from_1_2_1(self):
        self.write("config.json", {"chess": {"min_wins": 3, "unlock_minutes": 120, "username": "kid"}})
        self.write("state.json", {"unlocked_until": time.time() + 1800, "last_version": "1.2.1", "consumed_games": ["x"]})
        s = self.boot()
        self.assertEqual(s.config["chess"]["minutes_per_win"], 40)
        self.assertAlmostEqual(s.remaining(), 1800, delta=5)
        self.assertEqual((s.state["unlocked_until"], s.state["consumed_games"]), (0, ["x"]))
        self.assertAlmostEqual(Store(self.d).remaining(), 1800, delta=5)
        self.assertAlmostEqual(self.boot().remaining(), 1800, delta=5, msg="reiniciar não zera nem duplica")

    def test_back_from_a_fallback_does_not_revive_old_balance(self):
        self.write("state.json", {"balance": 5000, "unlocked_until": 0, "last_version": "1.2.1"})
        self.assertEqual(self.boot().remaining(), 0)


if __name__ == "__main__":
    unittest.main()
