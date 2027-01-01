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

from portao import chess_check, draughts_check, osops  # noqa: E402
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
                                  "draughts": {"enabled": True, "username": "Kid"},
                                  "daily_reset": {"enabled": False}})  # a virada do dia: test_daily.py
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

    def test_rival_leaving_is_a_win_but_not_a_short_game(self):
        self.assertEqual(len(self.wins([dgame(status="timeout")])), 1)
        self.assertEqual(self.wins([dgame(status="timeout", moves=8)]), [])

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


def cgame(url, result="resigned", opp_result="win", moves=25, lasted=600, end=None, rated=True, header=True):
    end = int(end or NOW - 60)
    start = time.gmtime(end - lasted)
    tags = time.strftime('[UTCDate "%Y.%m.%d"]\n[UTCTime "%H:%M:%S"]\n', start) if header else ""
    body = " ".join(f"{i}. e4 e5" for i in range(1, moves + 1))
    return {"url": url, "end_time": end, "rated": rated, "time_class": "rapid", "rules": "chess", "pgn": tags + "\n" + body,
            "white": {"username": "kid", "result": result}, "black": {"username": "rival", "result": opp_result}}


class PlayedRules(unittest.TestCase):
    CFG = dict(DEFAULT_CONFIG["chess"])

    def split(self, games, **cfg):
        fetch = lambda url: {"archives": ["x"]} if url.endswith("archives") else {"games": games}
        wins, played = chess_check.find_games("kid", {**self.CFG, **cfg}, [], NOW, fetch)
        return [w["url"] for w in wins], [p["url"] for p in played]

    def test_chess(self):
        games = [cgame("loss"), cgame("mate", result="checkmated"), cgame("draw", result="agreed", opp_result="agreed"),
                 cgame("flag", result="timeout"), cgame("rival-left", result="win", opp_result="abandoned"),
                 cgame("win", result="win", opp_result="resigned")]
        wins, played = self.split(games)
        self.assertEqual(sorted(wins), ["rival-left", "win"])
        self.assertEqual(sorted(played), ["draw", "flag", "loss", "mate"])

    def test_chess_losing_on_purpose_does_not_count(self):
        for name, g in {"poucos lances": cgame("a", moves=12), "rápida demais": cgame("a", lasted=100),
                        "largou a partida": cgame("a", result="abandoned"), "sem ranking": cgame("a", rated=False),
                        "duração desconhecida": cgame("a", header=False)}.items():
            self.assertEqual(self.split([g]), ([], []), name)

    def test_daily_game_uses_start_time(self):
        g = dict(cgame("a", header=False), start_time=int(NOW) - 4000)
        self.assertEqual(self.split([g]), ([], ["a"]))

    def test_draughts(self):
        def played(g):
            g.setdefault("createdAt", g["lastMoveAt"] - 600_000)
            return [p["url"][-1] for p in draughts_check.find_games("kid", DEFAULT_CONFIG["draughts"], [], NOW, lambda u: ndjson([g]))[1]]

        for g in (dgame(winner="black"), dgame(winner=None, status="draw"), dgame(winner="black", status="resign")):
            self.assertEqual(played(g), ["1"], g["status"])
        for name, g in {"saiu da partida": dgame(winner="black", status="timeout"), "abortada": dgame(winner=None, status="aborted"),
                        "em andamento": dgame(status="started"), "curta": dgame(winner="black", moves=20),
                        "sem ranking": dgame(winner="black", rated=False)}.items():
            self.assertEqual(played(g), [], name)
        quick = dict(dgame(winner="black"))
        quick["createdAt"] = quick["lastMoveAt"] - 100_000
        self.assertEqual(played(quick), [])


class PlayedTime(Base):
    def setUp(self):
        super().setUp()
        self.store.update_config({"chess": {"username": "kid"}})
        self.chess = []
        self.guard.fetch = lambda url: {"archives": ["x"]} if url.endswith("archives") else {"games": self.chess}

    def check(self, now=NOW):
        self.guard.chess_last = 0
        return self.guard.chess_check(now)

    def test_less_than_a_win_and_limited_per_day(self):
        self.chess = [cgame(f"l{i}", end=NOW - 500 + i) for i in range(5)]
        r = self.check()
        self.assertEqual((r["ok"], r["added"]), (True, 30), r)
        self.assertIn("3 partida(s) jogada(s)", r["message"])
        self.assertIn("limite de hoje", r["message"])
        self.assertEqual(len(self.store.state["consumed_games"]), 3)
        r = self.check()
        self.assertFalse(r["ok"])
        self.assertIn("Vitórias continuam somando", r["message"])
        self.chess.append(cgame("w", result="win", opp_result="resigned"))
        self.assertEqual(self.check()["added"], 30, "vitória não tem limite diário")
        self.assertGreater(self.check(NOW + 26 * 3600)["message"].find("Nenhuma"), -1)

    def test_limit_is_shared_with_draughts_and_resets_next_day(self):
        self.chess = [cgame("a"), cgame("b")]
        self.assertEqual(self.check()["added"], 20)
        self.games = [dict(dgame(g, winner="black"), createdAt=int((NOW - 900) * 1000)) for g in ("x", "y", "z")]
        r = self.guard.draughts_check(NOW)
        self.assertEqual(r["added"], 10, r)
        self.assertEqual(self.store.state["played_bonus"]["minutes"], 30)
        self.store.state["played_bonus"]["day"] = "2000-01-01"
        self.guard.draughts_last = 0
        self.assertEqual(self.guard.draughts_check(NOW)["added"], 5, "a que sobrou vale no dia seguinte")

    def test_win_and_played_together(self):
        self.chess = [cgame("l"), cgame("w", result="win", opp_result="checkmated")]
        r = self.check()
        self.assertEqual((r["added"], r["found"], r["played"]), (40, 1, 1), r)

    def test_can_be_turned_off(self):
        for patch in ({"chess": {"minutes_per_game": 0}}, {"chess": {"minutes_per_game": 10}, "max_played_minutes_per_day": 0}):
            self.store.update_config(patch)
            self.chess = [cgame("a")]
            r = self.check()
            self.assertFalse(r["ok"], patch)
            self.assertNotIn("sem vencer", r["message"])

    def test_never_worth_more_than_a_win(self):
        w = self.store.update_config({"chess": {"minutes_per_win": 8, "minutes_per_game": 50}})
        self.assertEqual(self.store.config["chess"]["minutes_per_game"], 8)
        self.assertTrue(w)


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
