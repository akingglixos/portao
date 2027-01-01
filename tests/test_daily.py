"""Virada do dia (o tempo que sobra é zerado) e o registro de atividade. Horários fixos, no relógio local."""
import datetime
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from test_all import FakeAI, FakeOps, game  # noqa: E402

from portao import chess_check  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import Store, describe_changes  # noqa: E402
from portao.guard import Guard, make_server  # noqa: E402


def at(day, hour, minute=0):
    """Março de 2027, no fuso do computador que roda o teste."""
    return datetime.datetime(2027, 3, day, hour, minute).timestamp()


class Ops(FakeOps):
    away = False

    def session_away(self):
        return self.away


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.store = Store(self.d)
        self.store.set_password("senha-forte")
        self.store.state["balance_day"] = "2027-03-10"
        self.store.update_config({"chess": {"username": "kid"}, "blocked_processes": ["discord"]})
        self.store.state["balance_day"] = "2027-03-10"
        self.clock, self.ops, self.games = [1000.0], Ops(), []
        self.guard = Guard(self.store, ops=self.ops, ai=FakeAI(), mono=lambda: self.clock[0], fetch=self.fetch,
                           hosts_path=os.path.join(self.d, "hosts"))

    def fetch(self, url):
        return {"archives": ["x"]} if url.endswith("archives") else {"games": self.games}

    def history(self, kind=None):
        return [h["detail"] for h in self.store.state["history"] if kind in (None, h["kind"])]


class Rollover(Base):
    def test_time_lasts_until_three_in_the_morning(self):
        self.store.grant(60, "t", now=at(10, 20))
        self.guard.tick(now=at(10, 23, 59))
        self.guard.tick(now=at(11, 2, 59))
        self.assertEqual(self.store.remaining(), 3600, "de madrugada, antes das 3h, ainda é o mesmo dia")
        self.guard.tick(now=at(11, 3, 0))
        self.assertEqual(self.store.remaining(), 0)
        self.assertIn("virada do dia: 60 min que sobraram foram zerados", self.history("lock"))

    def test_pc_off_overnight_resets_on_start_and_pause_goes_too(self):
        self.store.grant(30, "t", now=at(10, 20))
        self.store.set_paused(True, at(10, 20))
        guard = Guard(Store(self.d), ops=self.ops)
        guard.tick(now=at(12, 9))
        self.assertEqual((guard.store.remaining(), guard.store.state["paused"]), (0, False))

    def test_time_given_in_the_morning_survives_the_first_tick(self):
        self.store.grant(30, "t", now=at(10, 20))
        self.guard.admin_grant(15, "responsável", "teste")  # usa o relógio de verdade, adiante ou atrás
        self.store.state["balance_day"] = "2027-03-10"
        self.store.grant(15, "t", now=at(11, 8))
        self.guard.tick(now=at(11, 8, 1))
        self.assertEqual(self.store.remaining(), 900, "só o de hoje")

    def test_turned_off_keeps_time(self):
        self.store.update_config({"daily_reset": {"enabled": False}})
        self.store.state["balance_day"] = "2027-03-10"
        self.store.grant(30, "t", now=at(10, 20))
        self.guard.tick(now=at(15, 12))
        self.assertEqual(self.store.remaining(), 1800)

    def test_other_hour_and_limits(self):
        self.store.update_config({"daily_reset": {"hour": 99}})
        self.assertEqual(self.store.config["daily_reset"]["hour"], 23)
        self.store.update_config({"daily_reset": {"hour": 0}})
        self.assertEqual(self.store.day_of(at(11, 0, 1)), "2027-03-11")

    def test_clock_going_back_one_day_does_not_reset_twice(self):
        self.guard.tick(now=at(11, 12))
        self.store.grant(30, "t", now=at(11, 12))
        self.guard.tick(now=at(10, 12))
        self.guard.tick(now=at(11, 12, 5))
        self.assertEqual(self.store.remaining(), 1800)

    def test_games_from_before_the_reset_do_not_count(self):
        self.games = [game("ontem", at(10, 22)), game("hoje", at(11, 8))]
        self.assertEqual(self.guard.chess_check(at(11, 9))["found"], 1)
        self.assertEqual(self.store.state["consumed_games"], ["hoje"])
        self.store.update_config({"daily_reset": {"enabled": False}})
        self.assertEqual(self.guard.chess_check(at(11, 9, 5))["found"], 1, "desligado, vale a janela de horas")

    def test_status_tells_the_hour(self):
        self.assertEqual(self.guard.status()["resets_at"], 3)
        self.store.update_config({"daily_reset": {"enabled": False}})
        self.assertIsNone(self.guard.status()["resets_at"])


class Activity(Base):
    def test_usage_per_day(self):
        self.store.grant(60, "t", now=at(10, 20))
        for _ in range(4):
            self.clock[0] += 3
            self.guard.tick(now=at(10, 20, 1))
        usage = self.guard.status()["usage"]
        self.assertEqual(usage, [{"day": "2027-03-10", "used": 12, "earned": 3600}])

    def test_checks_are_recorded_even_when_nothing_counts(self):
        self.guard.chess_check(at(10, 12))
        self.assertEqual(self.history("xadrez"), ["verificou: nenhuma partida nova válida"])

    def test_blocked_program_is_recorded_without_flooding(self):
        for second in (0, 3, 6, 700):
            self.guard.tick(now=at(10, 12) + second)
        self.assertEqual(len(self.history("bloqueio")), 2)

    def test_start_suspend_and_screen_lock(self):
        self.store.state["last_seen"] = at(10, 8)
        self.guard.note_start(at(10, 12))
        self.assertIn("iniciado", self.history("sistema")[-1])
        self.assertIn("10/03 às 08:00", self.history("sistema")[-1])
        self.store.grant(30, "t", now=at(10, 12))
        self.guard.tick(now=at(10, 12, 1))
        self.guard.tick(now=at(10, 13))
        self.assertIn("suspensão", self.history("sistema")[-1])
        self.ops.away = True
        self.guard.tick(now=at(10, 13, 1))
        self.assertIn("tempo parado", self.history("sistema")[-1])
        self.ops.away = False
        self.guard.tick(now=at(10, 13, 2))
        self.assertIn("voltou a contar", self.history("sistema")[-1])

    def test_pause_says_who(self):
        self.store.grant(30, "t")
        self.guard.pause()
        self.guard.resume(who="pelo site")
        self.assertEqual([d.split(" com ")[0] for d in self.history("pausa")], ["pausado no PC", "retomado pelo site"])

    def test_config_changes_are_described_without_the_key(self):
        self.guard.admin_save({"config": {"chess": {"minutes_per_win": 20}, "blocked_domains": ["tiktok.com"],
                                          "ai": {"api_key": "sk-muito-secreta"}}})
        detail = self.history("config")[-1]
        for part in ("mudou no PC", "Xadrez: vitória soma (min): 30 → 20", "sites bloqueados: entrou tiktok.com", "chave da IA trocada"):
            self.assertIn(part, detail)
        self.assertNotIn("sk-muito-secreta", str(self.store.state["history"]))
        count = len(self.history("config"))
        self.guard.admin_save({"config": {"chess": {"minutes_per_win": 20}}})
        self.assertEqual(len(self.history("config")), count, "salvar sem mudar nada não anota")

    def test_describe_uses_readable_names(self):
        a = {"mode": "programs", "draughts": {"variants": ["brazilian"]}}
        b = {"mode": "screen", "draughts": {"variants": ["brazilian", "russian"]}}
        self.assertEqual(describe_changes(a, b), ["como bloquear: programas e sites → tela cheia", "Damas: tipos de damas: entrou russa"])

    def test_describe_ignores_order(self):
        a = {"chess": {"time_classes": ["blitz", "rapid"]}}
        b = {"chess": {"time_classes": ["rapid", "blitz"]}}
        self.assertEqual(describe_changes(a, b), [])

    def test_rejected_summary_is_kept_with_the_reason(self):
        self.store.update_config({"summary": {"min_words": 10}, "ai": {"api_key": "x"}})
        self.guard.ai.decision = "reject"
        self.guard.ai.judge_summary = lambda *a, **k: {"decision": "reject", "feedback": "Faltou detalhe.", "questions": []}
        self.guard.summary_start({"kind": "livro", "title": "Obra", "text": "uma história muito legal sobre um menino e o seu cachorro no parque"})
        kept = self.store.state["summaries"][-1]
        self.assertEqual((kept["ok"], kept["feedback"]), (False, "Faltou detalhe."))
        self.assertIn("reprovado. Motivo: Faltou detalhe.", self.history("resumo")[-1])

    def test_panel_and_wrong_passwords_are_recorded(self):
        server = make_server(self.guard, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = ApiClient(server.server_address[1])
        api.call("/api/admin/config", {"password": "senha-forte"})
        for _ in range(8):
            api.call("/api/admin/config", {"password": "chute"})
        details = self.history("acesso")
        self.assertEqual(details, ["painel do responsável aberto no PC", "senha do responsável errada no PC",
                                   "5 senhas erradas seguidas: painel travado por 5 minutos"])


class WhyNot(Base):
    """A verificação diz por que uma vitória ficou de fora."""

    def test_says_why_each_win_did_not_count(self):
        self.games = [game("a", at(10, 23), opp="ana"), game("b", at(11, 10), opp="bia", opp_result="abandoned"),
                      game("c", at(11, 11), opp="caio", rated=False)]
        r = self.guard.chess_check(now=at(11, 12))
        self.assertIn("contra ana em 10/03 23:00 (terminou antes das 3h", r["message"])
        self.assertIn("contra bia em 11/03 10:00 (o rival abandonou", r["message"])
        self.assertIn("contra caio em 11/03 11:00 (partida sem ranking)", r["message"])
        self.assertIn("Última partida que o Chess.com mostrou: 11/03 11:00", r["message"])
        self.assertTrue(any(d.startswith("vitórias que não contaram") for d in self.history("xadrez")))

    def test_reads_the_new_month_before_chess_com_lists_it(self):
        base = "https://api.chess.com/pub/player/kid"
        now = datetime.datetime(2027, 3, 1, 12, tzinfo=datetime.timezone.utc).timestamp()
        new = game("novo", now - 60)
        pages = {base + "/games/archives": {"archives": [base + "/games/2027/02"]},
                 base + "/games/2027/02": {"games": []}, base + "/games/2027/03": {"games": [new]}}
        wins, _ = chess_check.find_games("kid", self.store.config["chess"], [], now, pages.__getitem__)
        self.assertEqual([w["url"] for w in wins], ["novo"])

    def test_month_without_games_is_not_an_error(self):
        def fetch(url):
            if url.endswith("archives"):
                return {"archives": []}
            raise chess_check.ChessError("404")

        self.assertEqual(chess_check.find_games("kid", self.store.config["chess"], [], at(11, 12), fetch), ([], []))


if __name__ == "__main__":
    unittest.main()
