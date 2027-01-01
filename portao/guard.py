"""Serviço do Portão (roda como administrador/SYSTEM).

Faz três coisas:
  1. guarda a configuração e o estado (só ele lê e grava esses arquivos);
  2. aplica o bloqueio (encerra programas, edita o hosts, tira a sessão da tela);
  3. atende a interface por HTTP em 127.0.0.1, validando os desafios aqui dentro.
"""
import copy
import json
import os
import re
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import INSTALLER_LEVEL, __version__, ai_check, blocklist, chess_check, draughts_check, osops, remote, updater
from .client import PORT
from .core import Store, data_dir, describe_changes

TICK = 3  # segundos entre verificações
AWAY_GAP = 300  # sem ciclo por mais que isso: o PC estava suspenso ou desligado
KILL_LOG_EVERY = 600  # programa bloqueado que tenta abrir de novo não enche o registro
USAGE_SENT = 14
MAX_STEP = 15  # máximo descontado de uma vez: PC suspenso ou desligado não gasta saldo
SAVE_EVERY = 10  # de quantos em quantos segundos o saldo vai para o disco
UI_TIMEOUT = 45  # modo tela cheia: sem sinal da interface por tanto tempo => sai da sessão
DISCONNECT_GRACE = 90  # tempo para a interface subir depois de entrar no Windows
MAX_BODY = 200_000
KINDS = ("livro", "filme", "série")
AI_PER_HOUR = 20
AI_GAP = 5
RESTART_CODE = 75  # o supervisor reinicia o serviço (depois de atualizar ou voltar versão)
PORT_BUSY_CODE = 3  # a porta está ocupada: não é falha da versão, o supervisor só espera
UPDATE_EVERY = 6 * 3600
BLOCKLIST_EVERY = 3600  # lista do GitHub: confere de hora em hora (se falhar, tenta de novo em 15 min)
BLOCKLIST_RETRY = 900


class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def err(code, message):
    raise ApiError(code, message)


class Guard:
    def __init__(self, store, fetch=None, ai=None, ops=None, hosts_path=None, get=None, restart=None, damas=None, mono=None):
        self.store = store
        self.damas = damas or draughts_check.fetch_text
        self.mono = mono or time.monotonic
        self._mark = self.mono()
        self._saved_balance = self._mark
        self.away = False
        self.draughts_last = 0.0
        self.draughts_lock = threading.Lock()
        self.enforce_lock = threading.Lock()
        self.get = get or updater.http_get
        self.restart_hook = restart or (lambda: os._exit(RESTART_CODE))
        self._upd_busy = threading.Lock()
        self._upd_try = 0.0
        self.fetch = fetch or chess_check.fetch_json
        self.ai = ai or ai_check
        self.ops = ops or osops
        self.hosts_path = hosts_path
        self.sessions = {}
        self.fail_times = []
        self.ai_calls = [t for t in self.store.state.get("ai_calls", []) if isinstance(t, (int, float))]
        self._bl_try = 0.0
        self.chess_last = 0.0
        self.chess_lock = threading.Lock()
        self.auth_lock = threading.Lock()
        self.last_ui = time.time()
        self.last_disc = time.time()
        self._saved_seen = 0.0
        self.note_version_change()
        self.kill_logged = {}
        self.link = remote.Link(self)

    # ------------------------------------------------------------------ estado
    def status(self, now=None):
        now = now or time.time()
        s, c = self.store, self.store.config
        st = s.state
        locked = s.locked()
        playing = locked and s.playing(now)
        starts = [t for t in st["play_starts"] if now - t < 86400]
        played_keys = ("minutes_per_game", "played_min_moves", "played_min_minutes")
        chess = {k: c["chess"][k] for k in ("enabled", "username", "window_hours", "min_moves", "rated_only", "minutes_per_win", *played_keys)}
        # a interface da 1.2.x ainda lê estes dois até se reabrir na versão nova
        chess.update(min_wins=1, unlock_minutes=chess["minutes_per_win"])
        return {
            "ok": True,
            "version": __version__,
            "locked": locked,
            "playing": playing,
            "paused": bool(st["paused"]),
            "counting": not locked and not self.away,
            "remaining": s.remaining(),
            "resets_at": c["daily_reset"]["hour"] if c["daily_reset"]["enabled"] else None,
            "day_hour": c["daily_reset"]["hour"],  # a hora em que o "dia" do uso vira, ligado ou não o zerar
            "usage": [{"day": d, "used": int(u["used"]), "earned": int(u["earned"])} for d, u in sorted(st["usage"].items())[-USAGE_SENT:]],
            "play_remaining": max(0, int(st["challenge_until"] - now)) if playing else 0,
            "play_windows_left": max(0, c["play_windows_per_day"] - len(starts)),
            "mode": c["mode"],
            "has_password": s.has_password(),
            "update": self.update_brief(),
            "ai_ready": self.ai.configured(c["ai"]),
            "blocked_hits": st["blocked_hits"],
            "last_blocked": st["last_blocked"],
            "chess": chess,
            "draughts": {k: c["draughts"][k] for k in (
                "enabled", "username", "window_hours", "min_moves", "rated_only", "minutes_per_win",
                "variants", "allow_computer", "min_computer_level", *played_keys)},
            "max_played_minutes_per_day": c["max_played_minutes_per_day"],
            "summary": {k: c["summary"][k] for k in ("enabled", "min_words", "followup", "unlock_minutes", "block_paste")},
        }

    def note_start(self, now=None):
        """Anota que o PC ligou (chamado uma vez, quando o serviço sobe)."""
        now = now or time.time()
        s = self.store
        with s.lock:
            last = s.state.get("last_seen", 0)
            seen = time.strftime(" Estava ativo pela última vez em %d/%m às %H:%M.", time.localtime(last)) if last else ""
            s.state["last_seen"] = now
            s.log("sistema", True, f"Portão {__version__} iniciado (PC ligado ou reiniciado).{seen}", now)

    # ------------------------------------------------------------------ saldo de tempo
    def settle(self, now=None):
        """Desconta do saldo o tempo de uso desde a última conta. Nada é descontado bloqueado,
        pausado ou com a sessão do Windows bloqueada / na tela de login."""
        s = self.store
        with s.lock:
            s.rollover(now)
            mono = self.mono()
            step, self._mark = min(max(mono - self._mark, 0), MAX_STEP), mono
            if s.locked() or self.away:
                return
            s.count_usage("used", min(step, s.state["balance"]), now)
            s.consume(step)
            if s.state["balance"] <= 0:
                s.log("lock", True, "o tempo acabou", now)
                self._saved_balance = mono
            elif mono - self._saved_balance >= SAVE_EVERY:
                s.save_state()
                self._saved_balance = mono

    def grant(self, minutes, who, detail="", now=None):
        self.settle(now)
        return self.store.grant(minutes, who, detail, now)

    def pause(self, now=None, who="no PC"):
        now = now or time.time()
        with self.store.lock:
            self.settle(now)
            if self.store.state["balance"] <= 0:
                err(400, "Não há tempo para pausar.")
            if not self.store.state["paused"]:
                self.store.set_paused(True, now, who)
        self.enforce(not self.store.playing(now), now)
        return {"ok": True, "remaining": self.store.remaining(), "message": "Tempo pausado. Ele fica guardado até você retomar."}

    def resume(self, now=None, who="no PC"):
        now = now or time.time()
        with self.store.lock:
            self.settle(now)  # o que passou pausado não conta
            if self.store.state["paused"]:
                self.store.set_paused(False, now, who)
        locked = self.store.locked()
        self.enforce(locked, now)
        return {"ok": True, "remaining": self.store.remaining(), "message": "Tempo retomado."}

    # ------------------------------------------------------------------ vigilância
    def _is_away(self):
        try:
            return bool(self.ops.session_away())
        except Exception:
            return False  # na dúvida, o tempo conta

    def tick(self, now=None):
        now = now or time.time()
        s = self.store
        with s.lock:
            last = s.state.get("last_seen", 0)
            if last and now < last - 300:  # o saldo não depende do relógio, mas a janela de jogo depende
                s.state["challenge_until"] = 0
                s.log("lock", True, "relógio voltou no tempo; janela de jogo fechada", now)
            if last and now - last > AWAY_GAP:
                s.log("sistema", True, f"o PC voltou de uma suspensão ({int(now - last) // 60} min parado)", now)
            s.state["last_seen"] = now
            if now - self._saved_seen > 60:
                s.save_state()
                self._saved_seen = now
        was_away, self.away = self.away, self._is_away()
        self.settle(now)
        if self.away != was_away and not s.locked():  # só interessa quando há tempo que seria gasto
            s.log("sistema", True, "tela do Windows bloqueada ou na tela de login: tempo parado" if self.away
                  else "tela do Windows desbloqueada: tempo voltou a contar", now)
        locked = s.locked() and not s.playing(now)
        self.enforce(locked, now)
        self.maybe_check_updates(now)
        self.maybe_refresh_blocklist(now)

    def enforce(self, locked, now):
        s, c = self.store, self.store.config
        procs, doms = self.effective_blocks()
        with self.enforce_lock:  # o relógio do serviço e o botão de pausar podem chamar juntos
            if locked:
                killed = self.ops.kill_blocked(procs)
                if killed:
                    for name in dict.fromkeys(killed):
                        if now - self.kill_logged.get(name, 0) >= KILL_LOG_EVERY:
                            self.kill_logged[name] = now
                            s.log("bloqueio", True, f"{name} foi fechado (está na lista de bloqueio)", now)
                    with s.lock:
                        s.state["blocked_hits"] += len(killed)
                        s.state["last_blocked"] = killed[0]
                        s.save_state()
            try:
                if self.ops.apply_hosts(doms if locked else [], self.hosts_path):
                    self.ops.flush_dns()
            except OSError:
                pass  # sem permissão (guard não está como administrador): o log do serviço já mostra
            if c["mode"] == "screen" and locked:
                if now - self.last_ui > UI_TIMEOUT and now - self.last_disc > DISCONNECT_GRACE:
                    self.ops.disconnect_active_session()
                    self.last_disc = now

    # ------------------------------------------------------------------ segurança
    def admin_ok(self, pw, now=None):
        now = now or time.time()
        with self.auth_lock:
            self.fail_times = [t for t in self.fail_times if now - t < 300]
            if len(self.fail_times) >= 5:
                err(429, "Muitas tentativas erradas. Espere 5 minutos.")
            if not self.store.has_password():
                err(403, "A senha do responsável ainda não foi definida. Rode o instalador ou 'set-password'.")
            if not isinstance(pw, str) or not self.store.check_password(pw):
                self.fail_times.append(now)
                if len(self.fail_times) == 1:
                    self.store.log("acesso", False, "senha do responsável errada no PC", now)
                elif len(self.fail_times) == 5:
                    self.store.log("acesso", False, "5 senhas erradas seguidas: painel travado por 5 minutos", now)
                err(403, "Senha incorreta.")

    def ai_budget(self, now, gap=AI_GAP):
        """Limita o gasto com a IA: intervalo mínimo entre envios, teto por hora e teto por dia (da sua conta)."""
        self.ai_calls = [t for t in self.ai_calls if now - t < 86400]
        if gap and self.ai_calls and now - self.ai_calls[-1] < gap:
            err(429, "Calma, espere alguns segundos antes de enviar de novo.")
        if len([t for t in self.ai_calls if now - t < 3600]) >= AI_PER_HOUR:
            err(429, "Limite de avaliações por hora atingido. Tente mais tarde.")
        per_day = self.store.config["ai"]["max_per_day"]
        if len(self.ai_calls) >= per_day:
            err(429, f"O limite de {per_day} avaliações por dia já foi usado. Tente amanhã.")
        self.ai_calls.append(now)
        with self.store.lock:
            self.store.state["ai_calls"] = self.ai_calls[-500:]
            self.store.save_state()

    # ------------------------------------------------------------------ desafios: xadrez e damas
    def chess_check(self, now=None):
        now = now or time.time()
        cfg = self.store.config["chess"]
        if not cfg["enabled"]:
            err(400, "O desafio de xadrez está desligado.")
        if not self.chess_lock.acquire(blocking=False):
            err(429, "Já estou verificando. Aguarde.")
        try:
            if now - self.chess_last < 10:
                err(429, "Aguarde alguns segundos antes de verificar de novo.")
            self.chess_last = now
            report = {"floor": now - cfg["window_hours"] * 3600}
            try:
                wins, played = chess_check.find_games(cfg["username"], self._today_only(cfg, now), self.store.state["consumed_games"], now, self.fetch, report)
            except chess_check.ChessError as e:
                self.store.log("xadrez", False, f"verificação falhou: {e}", now)
                err(502, str(e))
            result = self._award("xadrez", cfg, wins, played, now)
            refused, latest = self._refused_text(cfg, report), self._newest_text(report)
            if refused:
                self.store.log("xadrez", False, f"vitórias que não contaram: {refused}", now)
                result["message"] += f" Vitórias que não contaram: {refused}."
            if not result.get("found") and latest:
                self.store.log("xadrez", False, latest, now)
                result["message"] += f" {latest[0].upper()}{latest[1:]}."
            return result
        finally:
            self.chess_lock.release()

    def draughts_check(self, now=None):
        now = now or time.time()
        cfg = self.store.config["draughts"]
        if not cfg["enabled"]:
            err(400, "O desafio de damas está desligado.")
        if not self.draughts_lock.acquire(blocking=False):
            err(429, "Já estou verificando. Aguarde.")
        try:
            if now - self.draughts_last < 20:
                err(429, "Aguarde alguns segundos antes de verificar de novo.")
            self.draughts_last = now
            try:
                wins, played = draughts_check.find_games(cfg["username"], self._today_only(cfg, now), self.store.state["consumed_games"], now, self.damas)
            except draughts_check.DraughtsError as e:
                self.store.log("damas", False, f"verificação falhou: {e}", now)
                err(502, str(e))
            return self._award("damas", cfg, wins, played, now)
        finally:
            self.draughts_lock.release()

    def _today_only(self, cfg, now):
        """Com a virada do dia ligada, partida terminada antes dela não vale mais (senão o tempo se guardaria assim)."""
        if not self.store.config["daily_reset"]["enabled"]:
            return cfg
        hours = (now - self.store.day_start(now)) / 3600
        return {**cfg, "window_hours": max(0, min(cfg["window_hours"], hours))}

    def _refused_text(self, cfg, report):
        """Por que cada vitória recente ficou de fora (as 3 mais novas)."""
        reset = self.store.config["daily_reset"]
        reasons = {
            "old": f"terminou antes das {reset['hour']}h, a virada do dia",
            "variant": "não é xadrez comum",
            "pace": "ritmo de jogo não aceito",
            "unrated": "partida sem ranking",
            "short": f"menos de {cfg['min_moves']} lances",
        }
        out = []
        for item in report.get("refused", [])[-3:]:
            when = time.strftime("%d/%m %H:%M", time.localtime(item["end_time"]))
            extra = ", vale só como partida jogada" if item["as_played"] else ""
            out.append(f"contra {item['opponent']} em {when} ({reasons[item['why']]}{extra})")
        return "; ".join(out)

    def _newest_text(self, report):
        if not report.get("newest"):
            return ""
        when = time.strftime("%d/%m %H:%M", time.localtime(report["newest"]))
        return f"última partida que o Chess.com mostrou: {when}"

    def _valid_for(self, cfg):
        r = self.store.config["daily_reset"]
        return f"vale até as {r['hour']}h" if r["enabled"] else f"vale por {cfg['window_hours']} h"

    def _since_text(self, cfg):
        r = self.store.config["daily_reset"]
        return f"desde as {r['hour']}h" if r["enabled"] else f"nas últimas {cfg['window_hours']} h"

    def _award(self, game, cfg, wins, played, now):
        """Vitória soma mais; partida jogada sem vencer soma menos, com teto por dia.
        O que não cabe no máximo de tempo guardado fica para depois (não é gasto)."""
        s = self.store
        per_win = cfg["minutes_per_win"]
        per_game = min(cfg["minutes_per_game"], per_win)
        daily = s.config["max_played_minutes_per_day"]
        if not per_game or not daily:
            per_game, played = 0, []
        if not wins and not played:
            s.log(game, False, "verificou: nenhuma partida nova válida", now)
            msg = f"Nenhuma partida nova válida. Cada vitória soma {per_win} min."
            if game == "xadrez":
                msg += " Acabou de jogar? O Chess.com pode demorar alguns minutos para mostrar a partida."
            if s.config["daily_reset"]["enabled"]:
                msg += f" Só contam partidas de depois das {s.config['daily_reset']['hour']}h."
            if per_game:
                msg += (f" Jogar sem vencer soma {per_game} min, se a partida tiver pelo menos {cfg['played_min_moves']} lances "
                        f"e durar {cfg['played_min_minutes']} min.")
            return {"ok": False, "found": 0, "played": 0, "added": 0, "message": msg}
        day = s.day_of(now)
        with s.lock:
            self.settle(now)
            before = s.state["balance"]
            room = s.config["max_unlock_minutes"] * 60 - before
            bonus = s.state["played_bonus"]
            today = bonus["minutes"] if bonus["day"] == day else 0
            used, n_win, n_played, kept, over_limit = [], 0, 0, 0, False
            for item, is_win in [(w, True) for w in wins] + [(p, False) for p in played]:
                minutes = per_win if is_win else min(per_game, daily - today)
                if minutes <= 0:
                    over_limit = True
                    continue
                if room < minutes * 60 and (used or before > 0):
                    kept += 1
                    continue
                used.append(item)
                room -= minutes * 60
                if is_win:
                    n_win += 1
                else:
                    n_played += 1
                    today += minutes
            counts = {"found": len(wins), "played": len(played)}
            if not used:
                if kept:
                    msg = (f"Seu tempo está quase no máximo. A partida fica guardada: verifique de novo depois de usar um pouco "
                           f"({self._valid_for(cfg)}).")
                    s.log(game, False, "verificou: partida guardada porque o tempo está no máximo", now)
                else:
                    msg = f"Hoje você já ganhou o máximo ({daily} min) por partidas sem vitória. Vitórias continuam somando."
                    s.log(game, False, f"verificou: limite diário sem vencer ({daily} min) já usado", now)
                return {"ok": False, "added": 0, "message": msg, **counts}
            s.state["consumed_games"] = (s.state["consumed_games"] + [w["url"] for w in used])[-500:]
            s.state["played_bonus"] = {"day": day, "minutes": today}
            total = n_win * per_win + today - (bonus["minutes"] if bonus["day"] == day else 0)
            what = ", ".join(t for t, n in ((f"{n_win} vitória(s)", n_win), (f"{n_played} partida(s) jogada(s)", n_played)) if n)
            secs = s.grant(total, game, f"{what} em {cfg['username']}", now)
            added = round((s.state["balance"] - before) / 60)
        msg = f"+{added} min no seu tempo: {what}."
        if kept:
            msg += f" {kept} ficou(aram) guardada(s) porque o tempo chegou no máximo."
        if over_limit:
            msg += f" O limite de hoje por partidas sem vitória ({daily} min) já foi usado."
        if s.state["paused"]:
            msg += " O tempo está pausado: clique em Retomar para usar."
        return {"ok": True, "added": added, "remaining": secs, "message": msg, **counts}

    # ------------------------------------------------------------------ desafio: resumo
    def _finalize_summary(self, kind, title, text, qa, now):
        s = self.store
        s.mark_text_used(title, text, now)
        s.keep_summary(kind, title, text, qa, now)
        secs = self.grant(s.config["summary"]["unlock_minutes"], "resumo", f"{kind}: {title}", now)
        return secs

    def summary_start(self, body, now=None):
        now = now or time.time()
        s = self.store
        cfg = s.config["summary"]
        if not cfg["enabled"]:
            err(400, "O desafio de resumo está desligado.")
        if not self.ai.configured(s.config["ai"]):
            err(400, "A IA ainda não foi configurada pelo responsável.")
        kind = str(body.get("kind", "")).lower()
        title = str(body.get("title", "")).strip()[: ai_check.MAX_TITLE]
        text = str(body.get("text", "")).strip()[: ai_check.MAX_TEXT]
        if kind not in KINDS:
            err(400, "Escolha se é livro, filme ou série.")
        if len(title) < 2 or not re.search(r"\w", title):
            err(400, "Escreva o título.")
        words = len(text.split())
        if words < cfg["min_words"]:
            err(400, f"Escreva pelo menos {cfg['min_words']} palavras (você escreveu {words}).")
        bad = ai_check.screen_text(text)  # lixo e links são barrados aqui, sem gastar chamada da IA
        if bad:
            err(400, bad)
        used = s.text_used(title, text, cfg["avoid_repeat_days"], now)
        if used:
            err(400, used)
        self.ai_budget(now)
        try:
            res = self.ai.judge_summary(s.config["ai"], kind, title, text, cfg["followup"], age=cfg["age"])
        except ai_check.AIError as e:
            s.log("resumo", False, f"{title}: a IA não avaliou ({e})", now)
            err(502, str(e))
        if res["decision"] == "reject":
            s.log("resumo", False, f"{title}: reprovado. Motivo: {res['feedback'] or 'não informado'}", now)
            s.keep_summary(kind, title, text, [], now, ok=False, feedback=res["feedback"])
            return {"ok": False, "decision": "reject", "message": res["feedback"] or "Não deu para ver que você conhece a obra. Escreva com mais detalhes."}
        if res["decision"] == "approve":
            secs = self._finalize_summary(kind, title, text, [], now)
            return {"ok": True, "decision": "approve", "remaining": secs, "message": res["feedback"] or "Aprovado!"}
        sid = uuid.uuid4().hex
        self.sessions = {k: v for k, v in self.sessions.items() if now - v["ts"] < 1200}
        self.sessions[sid] = {"kind": kind, "title": title, "text": text, "questions": res["questions"], "ts": now}
        s.log("resumo", True, f"{title}: enviado; a IA fez perguntas", now)
        return {"ok": True, "decision": "followup", "session_id": sid, "questions": res["questions"], "message": res["feedback"]}

    def summary_answer(self, body, now=None):
        now = now or time.time()
        s = self.store
        sess = self.sessions.get(str(body.get("session_id", "")))
        if not sess or now - sess["ts"] > 1200:
            err(400, "Essa etapa expirou. Envie o resumo de novo.")
        answers = body.get("answers")
        qs = sess["questions"]
        if not isinstance(answers, list) or len(answers) != len(qs):
            err(400, "Responda todas as perguntas.")
        answers = [str(a).strip()[: ai_check.MAX_ANSWER] for a in answers]
        if any(len(a) < 3 for a in answers):
            err(400, "Responda todas as perguntas com pelo menos uma frase curta.")
        for a in answers:
            bad = ai_check.screen_answer(a)  # teclado batido e links não gastam chamada da IA
            if bad:
                err(400, bad)
        self.ai_budget(now, gap=0)  # responder logo após o envio é normal; só vale o teto por hora
        qa = list(zip(qs, answers))
        try:
            res = self.ai.judge_answers(s.config["ai"], sess["kind"], sess["title"], sess["text"], qa, age=s.config["summary"]["age"])
        except ai_check.AIError as e:
            err(502, str(e))  # a etapa continua valendo para tentar de novo
        self.sessions.pop(str(body.get("session_id")), None)  # uma única tentativa por etapa
        if res["decision"] != "approve":
            s.log("resumo", False, f"{sess['title']}: respostas reprovadas. Motivo: {res['feedback'] or 'não informado'}", now)
            s.keep_summary(sess["kind"], sess["title"], sess["text"], qa, now, ok=False, feedback=res["feedback"])
            return {"ok": False, "decision": "reject", "message": res["feedback"] or "As respostas não bateram com o resumo."}
        secs = self._finalize_summary(sess["kind"], sess["title"], sess["text"], qa, now)
        return {"ok": True, "decision": "approve", "remaining": secs, "message": res["feedback"] or "Aprovado!"}

    # ------------------------------------------------------------------ janela de jogo (tela cheia)
    def play_start(self, now=None):
        now = now or time.time()
        s, c = self.store, self.store.config
        if c["mode"] != "screen":
            err(400, "Esse modo não usa janela de jogo.")
        with s.lock:
            if s.state["paused"]:
                err(400, "Você tem tempo guardado: clique em Retomar.")
            starts = [t for t in s.state["play_starts"] if now - t < 86400]
            if len(starts) >= c["play_windows_per_day"]:
                err(400, f"Você já usou as {c['play_windows_per_day']} janelas de hoje.")
            s.state["play_starts"] = starts + [now]
            s.state["challenge_until"] = now + c["play_window_minutes"] * 60
            s.log("jogo", True, f"janela de {c['play_window_minutes']} min", now)
        return {"ok": True, "message": f"Você tem {c['play_window_minutes']} minutos para jogar. Depois volte e verifique."}

    # ------------------------------------------------------------------ atualização
    def note_version_change(self):
        """Subiu numa versão MENOR que da última vez? Alguém voltou (ou o supervisor voltou sozinho): registra e não avisa mais dela."""
        s = self.store
        last = s.state.get("last_version", "")
        if last and updater.parse_version(last) and updater.parse_version(__version__) < updater.parse_version(last):
            s.state["skip_update"] = last
            s.log("update", False, f"O Portão voltou da versão {last} para a {__version__}")
        # até a 1.2.x o estado era "liberado até tal hora": vira saldo (também ao voltar de um fallback)
        old = s.state.get("unlocked_until", 0)
        older = bool(updater.parse_version(last)) and updater.parse_version(last) < (1, 3, 0)
        if older or old > time.time():
            s.state["balance"] = max(0, old - time.time())
            s.state["paused"] = False
        s.state["unlocked_until"] = 0
        s.state["last_version"] = __version__
        s.save_state()

    def update_available(self):
        st = self.store.state
        latest, cur = updater.parse_version(st["update"]["latest"]), updater.parse_version(__version__)
        skip = updater.parse_version(st.get("skip_update", ""))
        return bool(latest and cur and latest > cur and not (skip and latest <= skip))

    def update_brief(self):
        u = self.store.state["update"]
        avail = self.update_available()
        return {"available": avail, "version": u["latest"] if avail else "", "needs_reinstall": bool(avail and u["level"] > INSTALLER_LEVEL)}

    def update_info(self):
        s = self.store
        u = s.state["update"]
        prev = updater.read_pointer("previous") if updater.root() else ""
        return {
            "ok": True, "current": __version__, "previous": prev if updater.has_version(prev) else "",
            "can_install": bool(updater.root()), "repo": s.config["update"]["repo"], "auto": s.config["update"]["enabled"],
            "checked": u["checked"], "latest": u["latest"], "notes": u["notes"], "error": u["error"],
            "available": self.update_available(), "needs_reinstall": bool(u["level"] > INSTALLER_LEVEL),
        }

    def update_check(self, now=None):
        now = now or time.time()
        s = self.store
        repo = s.config["update"]["repo"]
        if not repo:
            err(400, "Informe o repositório (usuario/nome) e salve.")
        try:
            info = updater.check(repo, get=self.get)
        except updater.UpdateError as e:
            with s.lock:
                s.state["update"]["error"] = str(e)
                s.save_state()
            err(502, str(e))
        with s.lock:
            s.state["update"] = {"checked": int(now), "latest": info["version"], "notes": info["notes"], "zip_url": info["zip_url"],
                                 "sha256": info["sha256"], "level": info["installer_level"], "error": ""}
            s.save_state()
        avail = self.update_available()
        return {"ok": True, "available": avail, "message": f"Há uma versão nova: {info['version']}." if avail else "Você já está na versão mais recente."}

    def update_install(self, now=None):
        s = self.store
        if not updater.root():
            err(400, "A atualização só funciona na instalação do Windows.")
        if not self.update_available():
            err(400, "Não há atualização disponível. Clique em Verificar agora.")
        u = s.state["update"]
        if u["level"] > INSTALLER_LEVEL:
            err(400, "Esta atualização precisa do instalador: rode o instalar.ps1 da versão nova como administrador.")
        if not self._upd_busy.acquire(blocking=False):
            err(429, "Já estou atualizando. Aguarde.")
        try:
            info = {"version": u["latest"], "zip_url": u["zip_url"], "sha256": u["sha256"], "installer_level": u["level"]}
            old = __version__
            try:
                new = updater.install(info, get=self.get)
            except updater.UpdateError as e:
                s.log("update", False, f"{old} -> {u['latest']}: {e}".splitlines()[0], now)
                err(502, str(e))
            s.log("update", True, f"atualizado de {old} para {new}", now)
            self._schedule_restart()
            return {"ok": True, "message": f"Versão {new} instalada. O Portão reinicia em instantes; se algo falhar ele volta sozinho para a {old}."}
        finally:
            self._upd_busy.release()

    def update_rollback(self, now=None):
        s = self.store
        try:
            new_cur, left = updater.rollback()
        except updater.UpdateError as e:
            err(400, str(e))
        with s.lock:
            s.state["skip_update"] = left
            s.log("update", True, f"voltou da versão {left} para a {new_cur}", now)
        self._schedule_restart()
        return {"ok": True, "message": f"Voltando para a versão {new_cur}. O Portão reinicia em instantes."}

    def _schedule_restart(self):
        self.store.save_state()
        t = threading.Timer(1.5, self.restart_hook)
        t.daemon = True
        t.start()

    def maybe_check_updates(self, now):
        cfg = self.store.config["update"]
        if not (cfg["enabled"] and cfg["repo"] and updater.root()):
            return
        if now - self.store.state["update"]["checked"] < UPDATE_EVERY or now - self._upd_try < 1800:
            return
        self._upd_try = now
        threading.Thread(target=self._bg_check, daemon=True).start()

    def _bg_check(self):
        try:
            self.update_check()
        except ApiError:
            pass  # o motivo fica em state["update"]["error"] e aparece no painel

    # ------------------------------------------------------------------ lista de bloqueio do GitHub
    def _protected_hosts(self):
        """Endereços de que o Portão depende além dos fixos: o servidor da IA (se não for a Anthropic) e o site remoto."""
        c, r = self.store.config["ai"], self.store.config["remote"]
        ai = (urlparse(c["base_url"]).hostname or "") if c["provider"] != "anthropic" else ""
        return (ai, remote.host_of(r["url"]) if r["token"] else "")

    def effective_blocks(self):
        """Lista que vale de verdade: a do painel mais a do GitHub (se ligada), sem o que o Portão não pode bloquear."""
        c, st = self.store.config, self.store.state
        procs, doms = list(c["blocked_processes"]), list(c["blocked_domains"])
        if c["blocklist"]["enabled"]:
            rb = st["remote_block"]
            procs += [p for p in rb["programs"] if p not in procs]
            doms += [d for d in rb["sites"] if d not in doms]
        extra = self._protected_hosts()
        return [p for p in procs if p not in osops.PROTECTED], [d for d in doms if not osops.is_protected_domain(d, extra)]

    def blocklist_info(self):
        s = self.store
        repo, rb = s.config["update"]["repo"], s.state["remote_block"]
        valid = bool(updater.REPO_RE.match(repo or ""))
        return {
            "ok": True, "enabled": s.config["blocklist"]["enabled"], "repo": repo, "file": blocklist.FILE,
            "checked": rb["checked"], "programs": rb["programs"], "sites": rb["sites"], "ignored": rb["ignored"], "error": rb["error"],
            "view_url": blocklist.view_url(repo) if valid else "", "edit_url": blocklist.edit_url(repo) if valid else "",
        }

    def blocklist_refresh(self, now=None):
        now = now or time.time()
        s = self.store
        repo = s.config["update"]["repo"]
        if not repo:
            err(400, "Informe o repositório (usuario/nome) na aba Atualização e salve.")
        try:
            res = blocklist.fetch(repo, self.get, self._protected_hosts())
        except updater.UpdateError as e:
            with s.lock:
                s.state["remote_block"]["error"] = str(e)
                s.save_state()
            err(502, str(e))
        with s.lock:
            old = s.state["remote_block"]
            changed = (old["programs"], old["sites"]) != (res["programs"], res["sites"])
            s.state["remote_block"] = {"checked": int(now), "programs": res["programs"], "sites": res["sites"], "ignored": res["ignored"], "error": ""}
            s.save_state()
            if changed:
                s.log("lista", True, f"lista do GitHub atualizada: {len(res['programs'])} programas, {len(res['sites'])} sites", now)
        msg = f"Lista do GitHub: {len(res['programs'])} programa(s) e {len(res['sites'])} site(s)."
        if res["ignored"]:
            msg += f" {len(res['ignored'])} linha(s) ignorada(s)."
        return {"ok": True, "message": msg}

    def maybe_refresh_blocklist(self, now):
        c = self.store.config
        if not (c["blocklist"]["enabled"] and c["update"]["repo"]):
            return
        if now - self.store.state["remote_block"]["checked"] < BLOCKLIST_EVERY or now - self._bl_try < BLOCKLIST_RETRY:
            return
        self._bl_try = now
        threading.Thread(target=self._bg_blocklist, daemon=True).start()

    def _bg_blocklist(self):
        try:
            self.blocklist_refresh()
        except ApiError:
            pass  # o motivo fica em state["remote_block"]["error"] e aparece no painel

    # ------------------------------------------------------------------ painel do responsável
    def public_config(self):
        c = copy.deepcopy(self.store.config)
        c.pop("password", None)
        c["ai"]["api_key_set"] = bool(c["ai"]["api_key"])
        c["ai"]["api_key"] = ""
        c["remote"]["token"] = ""  # o código secreto do PC não sai do serviço
        return c

    def admin_save(self, body, how="no PC"):
        patch = body.get("config")
        if not isinstance(patch, dict):
            err(400, "Configuração inválida.")
        patch = copy.deepcopy(patch)
        ai = patch.get("ai")
        if isinstance(ai, dict) and not str(ai.get("api_key", "")).strip():
            ai.pop("api_key", None)  # campo vazio = manter a chave atual
        self.settle()  # a virada do dia pendente vale com a regra antiga
        old = copy.deepcopy(self.store.config)
        warnings = self.store.update_config(patch)
        changes = describe_changes(old, self.store.config)
        if changes:
            self.store.log("config", True, f"mudou {how}: " + " | ".join(changes))
        return {"ok": True, "warnings": warnings, "config": self.public_config()}

    def admin_grant(self, minutes, who, detail):
        try:
            m = max(1, min(int(minutes), 1440))
        except (TypeError, ValueError):
            err(400, "Minutos inválidos.")
        s = self.store
        with s.lock:
            self.settle()
            s.state["paused"] = False
            secs = self.grant(m, who, detail)
        return {"ok": True, "remaining": secs, "message": f"Somei {m} min. Tempo disponível: {secs // 60} min."}

    def admin_lock(self, who):
        self.settle()
        self.store.relock(who)
        return {"ok": True, "message": "Tempo zerado: bloqueado agora."}

    # ------------------------------------------------------------------ pedidos vindos do site
    def remote_command(self, kind, args):
        """Executa um comando do painel remoto e devolve a mensagem para mostrar lá."""
        if kind == "grant":
            return self.admin_grant(args.get("minutes"), "responsável (site)", "liberação pelo site")["message"]
        if kind == "lock":
            return self.admin_lock("responsável (site)")["message"]
        if kind == "pause":
            return self.pause(who="pelo site")["message"]
        if kind == "resume":
            return self.resume(who="pelo site")["message"]
        if kind == "config":
            patch = args.get("config")
            if not isinstance(patch, dict):
                err(400, "Configuração inválida.")
            patch = {k: v for k, v in patch.items() if k in remote.SHARED}  # senha, IA e atualização nunca pelo site
            if not patch:
                err(400, "Nada que possa ser mudado pelo site.")
            warnings = self.admin_save({"config": patch}, how="pelo site")["warnings"]
            return " ".join(["Opções salvas no PC.", *warnings])
        err(400, "Comando desconhecido: atualize o Portão no PC.")

    def remote_pair(self, body):
        try:
            self.link.pair(body.get("url"), body.get("code"), body.get("site_password"))
        except remote.RemoteError as e:
            err(502, str(e))
        self.store.log("config", True, "acesso remoto ligado")
        return {"ok": True, "message": "Conectado. Abra o site no celular e entre com a senha que você criou."}

    def remote_unpair(self):
        told = self.link.unpair()
        self.store.log("config", True, "acesso remoto desligado")
        return {"ok": True, "message": "Acesso remoto desligado." if told else
                "Desligado neste PC, mas não consegui avisar o site: os dados antigos continuam lá."}

    def remote_options(self, body):
        self.link.set_send_summaries(body.get("send_summaries"))
        self.store.log("config", True, "textos dos resumos no site: " + ("sim" if body.get("send_summaries") else "não"))
        return {"ok": True, "message": "Opção salva."}

    def admin_test_chess(self, body, now=None):
        now = now or time.time()
        cfg = copy.deepcopy(self.store.config["chess"])
        user = str(body.get("username") or cfg["username"]).strip()
        if not chess_check.valid_username(user):
            err(400, "Nome de usuário inválido (3 a 25 letras, números, _ ou -).")
        try:
            prof = self.fetch(chess_check.API.format(u=user.lower()))
            report = {"floor": now - cfg["window_hours"] * 3600}
            wins, played = chess_check.find_games(user, self._today_only(cfg, now), [], now, self.fetch, report)
        except chess_check.ChessError as e:
            err(502, str(e))
        message = f"Conta encontrada: {prof.get('username', user)}. Vitórias válidas {self._since_text(cfg)}: {len(wins)}. Jogadas sem vitória que somam: {len(played)}."
        refused, latest = self._refused_text(cfg, report), self._newest_text(report)
        if refused:
            message += f" Vitórias que não contaram: {refused}."
        if latest:
            message += f" {latest[0].upper()}{latest[1:]}."
        return {"ok": True, "message": message}

    def admin_test_draughts(self, body, now=None):
        now = now or time.time()
        cfg = copy.deepcopy(self.store.config["draughts"])
        user = str(body.get("username") or cfg["username"]).strip()
        if not draughts_check.valid_username(user):
            err(400, "Nome de usuário inválido (2 a 30 letras, números, _ ou -).")
        try:
            prof = draughts_check.profile(user, self.damas)
            wins, played = draughts_check.find_games(user, self._today_only(cfg, now), [], now, self.damas)
        except draughts_check.DraughtsError as e:
            err(502, str(e))
        return {"ok": True, "message": f"Conta encontrada: {prof.get('username', user)}. Vitórias válidas {self._since_text(cfg)}: {len(wins)}. Jogadas sem vitória que somam: {len(played)}."}

    def admin_test_ai(self):
        cfg = self.store.config["ai"]
        if not self.ai.configured(cfg):
            err(400, "Preencha a chave (ou o endereço) e salve antes de testar.")
        try:
            out = self.ai.ask(cfg, "Responda apenas com a palavra OK.", "teste", max_tokens=20)
        except ai_check.AIError as e:
            msg = str(e)
            if e.detail:
                msg += f" Motivo informado pela IA: {e.detail}"
            if "credit balance" in e.detail.lower():
                msg += (" A assinatura do Claude (claude.ai) não inclui a API: o crédito da API é comprado à parte, "
                        "no Claude Console, em Billing.")
            err(502, msg)
        return {"ok": True, "message": f"A IA respondeu: {out.strip()[:60]}"}


# ====================================================================== HTTP
class Handler(BaseHTTPRequestHandler):
    guard = None
    server_version = "Portao"
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _guard_request(self):
        """Barra páginas da web tentando falar com a porta local (CSRF / DNS rebinding)."""
        host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost"):
            err(403, "Host não permitido.")
        if self.headers.get("Origin") or self.headers.get("X-Portao") != "1":
            err(403, "Requisição não permitida.")

    def _dispatch(self, method):
        g = self.guard
        try:
            self._guard_request()
            path = self.path.split("?")[0]
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n > MAX_BODY:
                    err(413, "Pedido grande demais.")
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except ValueError:
                    err(400, "JSON inválido.")
                if not isinstance(body, dict):
                    err(400, "JSON inválido.")
            if method == "GET" and path == "/api/status":
                if "ui=1" in self.path:
                    g.last_ui = time.time()
                return self._send(200, g.status())
            if method != "POST":
                err(404, "Não encontrado.")
            user_routes = {
                "/api/chess/check": lambda: g.chess_check(),
                "/api/draughts/check": lambda: g.draughts_check(),
                "/api/pause": lambda: g.pause(),
                "/api/resume": lambda: g.resume(),
                "/api/summary/start": lambda: g.summary_start(body),
                "/api/summary/answer": lambda: g.summary_answer(body),
                "/api/play/start": lambda: g.play_start(),
            }
            if path in user_routes:
                return self._send(200, user_routes[path]())
            if path.startswith("/api/admin/"):
                g.admin_ok(body.get("password"))
                s = g.store
                if path == "/api/admin/config":
                    s.log("acesso", True, "painel do responsável aberto no PC")
                    return self._send(200, {"ok": True, "config": g.public_config()})
                if path == "/api/admin/save":
                    return self._send(200, g.admin_save(body))
                if path == "/api/admin/grant":
                    return self._send(200, g.admin_grant(body.get("minutes", 0), "responsável", "liberação manual"))
                if path == "/api/admin/lock":
                    return self._send(200, g.admin_lock("responsável"))
                if path == "/api/admin/remote_info":
                    return self._send(200, g.link.info())
                if path == "/api/admin/remote_pair":
                    return self._send(200, g.remote_pair(body))
                if path == "/api/admin/remote_unpair":
                    return self._send(200, g.remote_unpair())
                if path == "/api/admin/remote_options":
                    return self._send(200, g.remote_options(body))
                if path == "/api/admin/history":
                    return self._send(200, {"ok": True, "history": s.state["history"][-200:][::-1]})
                if path == "/api/admin/summaries":
                    return self._send(200, {"ok": True, "summaries": s.state["summaries"][::-1]})
                if path == "/api/admin/password":
                    new = str(body.get("new_password", ""))
                    if len(new) < 6:
                        err(400, "A nova senha precisa ter pelo menos 6 caracteres.")
                    s.set_password(new)
                    s.log("config", True, "senha do responsável trocada")
                    return self._send(200, {"ok": True, "message": "Senha trocada."})
                if path == "/api/admin/test_ai":
                    return self._send(200, g.admin_test_ai())
                if path == "/api/admin/test_chess":
                    return self._send(200, g.admin_test_chess(body))
                if path == "/api/admin/test_draughts":
                    return self._send(200, g.admin_test_draughts(body))
                if path == "/api/admin/blocklist":
                    return self._send(200, g.blocklist_info())
                if path == "/api/admin/blocklist_refresh":
                    return self._send(200, g.blocklist_refresh())
                if path == "/api/admin/update_info":
                    return self._send(200, g.update_info())
                if path == "/api/admin/update_check":
                    return self._send(200, g.update_check())
                if path == "/api/admin/update_install":
                    return self._send(200, g.update_install())
                if path == "/api/admin/update_rollback":
                    return self._send(200, g.update_rollback())
            err(404, "Não encontrado.")
        except ApiError as e:
            self._send(e.code, {"ok": False, "message": e.message})
        except Exception as e:  # nunca derrubar o serviço por um pedido ruim
            log(f"erro em {self.path}: {e!r}")
            self._send(500, {"ok": False, "message": "Erro interno do serviço."})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def make_server(guard, port):
    handler = type("BoundHandler", (Handler,), {"guard": guard})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


_log_path = None


def log(msg):
    global _log_path
    try:
        if _log_path is None:
            _log_path = os.path.join(data_dir(), "guard.log")
        if os.path.exists(_log_path) and os.path.getsize(_log_path) > 200_000:
            os.replace(_log_path, _log_path + ".1")
        with open(_log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def run(port=None):
    guard = Guard(Store())
    try:
        server = make_server(guard, port or PORT)
    except OSError as e:
        log(f"não consegui abrir a porta: {e!r}")
        sys.exit(PORT_BUSY_CODE)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    guard.note_start()
    threading.Thread(target=guard.link.run, daemon=True).start()
    log(f"Portão {__version__} no ar")
    while True:
        try:
            guard.tick()
        except Exception as e:
            log(f"erro no ciclo: {e!r}")
        time.sleep(TICK)
