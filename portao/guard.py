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

from . import INSTALLER_LEVEL, __version__, ai_check, blocklist, chess_check, osops, updater
from .client import PORT
from .core import Store, data_dir

TICK = 3  # segundos entre verificações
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
    def __init__(self, store, fetch=None, ai=None, ops=None, hosts_path=None, get=None, restart=None):
        self.store = store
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

    # ------------------------------------------------------------------ estado
    def status(self, now=None):
        now = now or time.time()
        s, c = self.store, self.store.config
        st = s.state
        locked = s.locked(now)
        playing = locked and s.playing(now)
        starts = [t for t in st["play_starts"] if now - t < 86400]
        return {
            "ok": True,
            "version": __version__,
            "locked": locked,
            "playing": playing,
            "remaining": s.remaining(now),
            "play_remaining": max(0, int(st["challenge_until"] - now)) if playing else 0,
            "play_windows_left": max(0, c["play_windows_per_day"] - len(starts)),
            "mode": c["mode"],
            "has_password": s.has_password(),
            "version": __version__,
            "update": self.update_brief(),
            "ai_ready": self.ai.configured(c["ai"]),
            "blocked_hits": st["blocked_hits"],
            "last_blocked": st["last_blocked"],
            "chess": {k: c["chess"][k] for k in ("enabled", "username", "min_wins", "window_hours", "min_moves", "unlock_minutes", "rated_only")},
            "summary": {k: c["summary"][k] for k in ("enabled", "min_words", "followup", "unlock_minutes", "block_paste")},
        }

    # ------------------------------------------------------------------ vigilância
    def tick(self, now=None):
        now = now or time.time()
        s = self.store
        with s.lock:
            last = s.state.get("last_seen", 0)
            if last and now < last - 300:
                s.state["unlocked_until"] = 0
                s.state["challenge_until"] = 0
                s.log("lock", True, "relógio voltou no tempo; liberação cancelada", now)
            s.state["last_seen"] = now
            if now - self._saved_seen > 60:
                s.save_state()
                self._saved_seen = now
        locked = s.locked(now) and not s.playing(now)
        self.enforce(locked, now)
        self.maybe_check_updates(now)
        self.maybe_refresh_blocklist(now)

    def enforce(self, locked, now):
        s, c = self.store, self.store.config
        procs, doms = self.effective_blocks()
        if locked:
            killed = self.ops.kill_blocked(procs)
            if killed:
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

    # ------------------------------------------------------------------ desafio: xadrez
    def chess_check(self, now=None):
        now = now or time.time()
        s = self.store
        cfg = s.config["chess"]
        if not cfg["enabled"]:
            err(400, "O desafio de xadrez está desligado.")
        if not self.chess_lock.acquire(blocking=False):
            err(429, "Já estou verificando. Aguarde.")
        try:
            if now - self.chess_last < 10:
                err(429, "Aguarde alguns segundos antes de verificar de novo.")
            self.chess_last = now
            try:
                wins = chess_check.find_wins(cfg["username"], cfg, s.state["consumed_games"], now, self.fetch)
            except chess_check.ChessError as e:
                err(502, str(e))
            need = cfg["min_wins"]
            if len(wins) < need:
                s.log("chess", False, f"{len(wins)}/{need} vitórias", now)
                return {
                    "ok": False, "found": len(wins), "needed": need,
                    "message": f"Encontrei {len(wins)} de {need} vitórias válidas. Faltam {need - len(wins)}.",
                }
            with s.lock:
                s.state["consumed_games"] = (s.state["consumed_games"] + [w["url"] for w in wins[:need]])[-500:]
                secs = s.grant(cfg["unlock_minutes"], "xadrez", f"{need} vitórias em {cfg['username']}", now)
            extra = len(wins) - need
            msg = f"Liberado! {need} vitórias contadas."
            if extra:
                msg += f" Sobraram {extra} para a próxima liberação."
            return {"ok": True, "found": len(wins), "needed": need, "remaining": secs, "message": msg}
        finally:
            self.chess_lock.release()

    # ------------------------------------------------------------------ desafio: resumo
    def _finalize_summary(self, kind, title, text, qa, now):
        s = self.store
        s.mark_text_used(title, text, now)
        s.keep_summary(kind, title, text, qa, now)
        secs = s.grant(s.config["summary"]["unlock_minutes"], "resumo", f"{kind}: {title}", now)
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
            err(502, str(e))
        if res["decision"] == "reject":
            s.log("resumo", False, f"{title}: reprovado", now)
            return {"ok": False, "decision": "reject", "message": res["feedback"] or "Não deu para ver que você conhece a obra. Escreva com mais detalhes."}
        if res["decision"] == "approve":
            secs = self._finalize_summary(kind, title, text, [], now)
            return {"ok": True, "decision": "approve", "remaining": secs, "message": res["feedback"] or "Aprovado!"}
        sid = uuid.uuid4().hex
        self.sessions = {k: v for k, v in self.sessions.items() if now - v["ts"] < 1200}
        self.sessions[sid] = {"kind": kind, "title": title, "text": text, "questions": res["questions"], "ts": now}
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
            s.log("resumo", False, f"{sess['title']}: respostas reprovadas", now)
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
        """Endereços de que o Portão depende além dos fixos: o servidor da IA, se não for a Anthropic."""
        c = self.store.config["ai"]
        return (urlparse(c["base_url"]).hostname or "",) if c["provider"] != "anthropic" else ()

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
        return c

    def admin_save(self, body):
        patch = body.get("config")
        if not isinstance(patch, dict):
            err(400, "Configuração inválida.")
        patch = copy.deepcopy(patch)
        ai = patch.get("ai")
        if isinstance(ai, dict) and not str(ai.get("api_key", "")).strip():
            ai.pop("api_key", None)  # campo vazio = manter a chave atual
        warnings = self.store.update_config(patch)
        self.store.log("config", True, "configuração alterada")
        return {"ok": True, "warnings": warnings, "config": self.public_config()}

    def admin_test_chess(self, body, now=None):
        now = now or time.time()
        cfg = copy.deepcopy(self.store.config["chess"])
        user = str(body.get("username") or cfg["username"]).strip()
        if not chess_check.valid_username(user):
            err(400, "Nome de usuário inválido (3 a 25 letras, números, _ ou -).")
        try:
            prof = self.fetch(chess_check.API.format(u=user.lower()))
            wins = chess_check.find_wins(user, cfg, [], now, self.fetch)
        except chess_check.ChessError as e:
            err(502, str(e))
        return {"ok": True, "message": f"Conta encontrada: {prof.get('username', user)}. Vitórias válidas nas últimas {cfg['window_hours']} h: {len(wins)}."}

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
                    return self._send(200, {"ok": True, "config": g.public_config()})
                if path == "/api/admin/save":
                    return self._send(200, g.admin_save(body))
                if path == "/api/admin/grant":
                    try:
                        m = max(1, min(int(body.get("minutes", 0)), 1440))
                    except (TypeError, ValueError):
                        err(400, "Minutos inválidos.")
                    secs = s.grant(m, "responsável", "liberação manual")
                    return self._send(200, {"ok": True, "remaining": secs, "message": f"Liberado por {m} min."})
                if path == "/api/admin/lock":
                    s.relock("responsável")
                    return self._send(200, {"ok": True, "message": "Bloqueado agora."})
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
    log(f"Portão {__version__} no ar")
    while True:
        try:
            guard.tick()
        except Exception as e:
            log(f"erro no ciclo: {e!r}")
        time.sleep(TICK)
