"""Acesso remoto pelo site (pasta site/, publicado na Cloudflare).

O PC é quem liga para o site, de tempos em tempos: manda a situação e busca o que o
responsável pediu. Nada entra na rede da casa e nenhuma porta é aberta no PC.

O que sai do PC: situação atual, opções (sem senha, sem chave da IA, sem nada de
atualização), registro de atividade e, só se o responsável ligar, os textos dos resumos.
"""
import copy
import hashlib
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import __version__, updater

ITERATIONS = 600_000   # PBKDF2 da senha do site (o navegador faz a mesma conta)
MIN_PASSWORD = 10
IDLE = 20              # segundos entre contatos
WATCHING = 4           # ...com o painel aberto no navegador
MAX_WAIT = 120         # ...depois de erros seguidos
TIMEOUT = 20
MAX_REPLY = 500_000
HISTORY = 500
HISTORY_BYTES = 150_000
SUMMARIES = 30
SUMMARY_BYTES = 100_000  # o site recusa pedidos grandes demais; os resumos mais antigos ficam de fora
LOCAL_HOSTS = ("127.0.0.1", "localhost")  # só para testar com o site rodando no próprio computador

# Opções que vão para o painel e podem voltar mudadas. Tudo o que não está aqui fica só no PC.
SHARED = (
    "mode", "max_unlock_minutes", "max_played_minutes_per_day", "daily_reset", "play_window_minutes", "play_windows_per_day",
    "blocked_processes", "blocked_domains", "chess", "draughts", "summary", "blocklist",
)
_TOKEN = re.compile(r"[0-9a-f]{64}")
UA = f"Portao-remoto/{__version__}"


class RemoteError(Exception):
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


def clean_url(text):
    """'meusite.workers.dev/qualquer' -> 'https://meusite.workers.dev'. Só aceita conexão segura."""
    text = (text or "").strip()
    if "://" not in text:
        text = "https://" + text
    try:
        u = urlparse(text)
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        host, port, u = "", None, None
    if not host or not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or u.username or u.password:
        raise RemoteError("Endereço do site inválido. Ex.: https://portao-remoto.seunome.workers.dev")
    local = host in LOCAL_HOSTS
    if u.scheme != "https" and not (local and u.scheme == "http"):
        raise RemoteError("O endereço do site precisa começar com https://")
    if not local and "." not in host:
        raise RemoteError("Endereço do site inválido. Ex.: https://portao-remoto.seunome.workers.dev")
    return f"{u.scheme}://{host}" + (f":{port}" if port else "")


def host_of(url):
    try:
        return (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # seguir um desvio levaria o código secreto do PC para outro endereço
        return None


def _reply(raw, status):
    """Lê a resposta do site; erro vira RemoteError com a mensagem dele."""
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
    except (UnicodeDecodeError, ValueError):
        raise RemoteError(f"O endereço não respondeu como o site do Portão (HTTP {status}). Confira o endereço.", status)
    if status != 200 or not data.get("ok"):
        raise RemoteError(str(data.get("message") or f"O site recusou o pedido (HTTP {status}).")[:300], status)
    return data


def _curl_post(exe, url, raw, token):
    """Segunda via, com o curl do Windows (conexão segura do próprio sistema). O código secreto vai pela
    entrada do programa, e não pela linha de comando, que outros usuários poderiam ver."""
    from .core import data_dir

    fd, path = tempfile.mkstemp(prefix="envio-", suffix=".json", dir=data_dir())  # pasta só do sistema/administrador
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        quoted = path.replace("\\", "\\\\")
        conf = ['header = "Content-Type: application/json"', f'data-binary = "@{quoted}"']
        if token:
            conf.append(f'header = "Authorization: Bearer {token}"')
        cmd = [exe, "--silent", "--show-error", "--proto", "=https", "--max-time", str(TIMEOUT),
               "--max-filesize", str(MAX_REPLY), "--user-agent", UA, "--write-out", "\n%{http_code}",
               "--config", "-", "--", url]
        try:
            p = subprocess.run(cmd, input="\n".join(conf).encode("utf-8"), capture_output=True,
                               timeout=TIMEOUT + 15, creationflags=updater.NOWIN)
        except (OSError, subprocess.SubprocessError) as e:
            raise RemoteError(f"o curl do Windows não rodou ({type(e).__name__})") from e
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if p.returncode != 0:
        raise RemoteError("o curl do Windows também falhou: " + p.stderr.decode("utf-8", "replace").strip()[:160])
    body, _, status = p.stdout.rpartition(b"\n")
    return _reply(body, int(status or 0))


def post(url, body, token=None):
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    handlers = [_NoRedirect()]
    if host_of(url) in LOCAL_HOSTS:
        handlers.append(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=raw, method="POST", headers=headers)
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=TIMEOUT) as r:
            return _reply(r.read(MAX_REPLY), r.status)
    except urllib.error.HTTPError as e:
        return _reply(e.read(MAX_REPLY), e.code)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", None) or e
        if isinstance(reason, ssl.SSLError):
            why = "falha na conexão segura (confira a data e a hora do PC)"
        elif isinstance(reason, socket.gaierror):
            why = "não encontrei o endereço (sem internet ou endereço errado)"
        else:
            why = f"falha de rede ({type(reason).__name__})"
        exe = updater.curl_path()
        if exe and url.startswith("https://"):
            try:
                return _curl_post(exe, url, raw, token)
            except RemoteError as e2:
                if e2.code:
                    raise
                why += f"; {e2}"
        raise RemoteError(f"Não consegui falar com o site: {why}.") from e


def shared_config(config):
    return {k: copy.deepcopy(config[k]) for k in SHARED}


def derive(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), ITERATIONS).hex()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


class Link:
    """A ligação deste PC com o site. Roda numa linha própria: internet lenta não atrasa os bloqueios."""

    def __init__(self, guard, send=post):
        self.guard, self.send = guard, send
        self.store = guard.store
        self.wake = threading.Event()
        self.lock = threading.RLock()  # conectar/desconectar não podem cruzar com um contato em andamento
        self.failures = 0
        self.last_ok = 0.0
        self.error = ""
        self._reset()

    def _reset(self):
        self.outbox = {}      # resultados ainda não entregues ao site
        self.sent = {}        # resumo (hash) do que o site já tem

    def settings(self):
        return self.store.config["remote"]

    # ---------- conectar ----------
    def pair(self, url, code, password):
        url = clean_url(url)
        code, password = str(code or "").strip(), str(password or "")
        if not code:
            raise RemoteError("Informe o código de ativação (o segredo CODIGO_ATIVACAO que você criou na Cloudflare).")
        if len(password) < MIN_PASSWORD:
            raise RemoteError(f"A senha do site precisa ter pelo menos {MIN_PASSWORD} caracteres.")
        salt = secrets.token_hex(16)
        body = {"code": code, "salt": salt, "iterations": ITERATIONS, "verifier": derive(password, salt)}
        with self.lock:
            token = str(self.send(url + "/api/pc/pair", body).get("token", ""))
            if not _TOKEN.fullmatch(token):
                raise RemoteError("O endereço não respondeu como o site do Portão. Confira o endereço.")
            self._save(enabled=True, url=url, token=token)
            self._reset()
            self.failures, self.error = 0, ""
        self.wake.set()

    def unpair(self):
        """Desliga o acesso remoto. Devolve False se o site não pôde ser avisado (os dados ficam lá)."""
        with self.lock:
            cfg = self.settings()
            told = True
            if cfg["token"]:
                try:
                    self.send(cfg["url"] + "/api/pc/unpair", {}, cfg["token"])
                except RemoteError as e:
                    told = e.code == 401  # 401: o site já não conhece este PC
            self._save(enabled=False, url=cfg["url"], token="")
            self._reset()
            self.last_ok, self.error = 0.0, ""
        return told

    def set_send_summaries(self, on):
        with self.lock:
            cfg = self.settings()
            self._save(enabled=cfg["enabled"], url=cfg["url"], token=cfg["token"], send_summaries=bool(on))
        self.wake.set()

    def _save(self, **values):
        with self.store.lock:
            self.store.config["remote"] = {**self.store.config["remote"], **values}
            self.store.save_config()

    def info(self):
        cfg = self.settings()
        return {
            "ok": True, "enabled": bool(cfg["enabled"] and cfg["token"]), "url": cfg["url"],
            "send_summaries": cfg["send_summaries"], "last_ok": int(self.last_ok), "error": self.error,
        }

    # ---------- contato ----------
    def snapshot(self):
        g, s = self.guard, self.store
        with s.lock:
            status = g.status()
            config = shared_config(s.config)
            history = [
                {"ts": h["ts"], "kind": h["kind"], "ok": h["ok"], "detail": str(h["detail"])[:600]}
                for h in s.state["history"][-HISTORY:][::-1]
            ]
            size = sum(len(h["detail"].encode("utf-8")) + 70 for h in history)
            while size > HISTORY_BYTES:
                size -= len(history.pop()["detail"].encode("utf-8")) + 70
            summaries = []
            if self.settings()["send_summaries"]:
                summaries = [
                    {"ts": x["ts"], "kind": x["kind"], "title": x["title"][:200], "text": x["text"][:4000],
                     "qa": [[str(q)[:500], str(a)[:1000]] for q, a in x["qa"]],
                     "ok": x.get("ok", True), "feedback": str(x.get("feedback", ""))[:600]}
                    for x in s.state["summaries"][-SUMMARIES:][::-1]
                ]
                while len(json.dumps(summaries, ensure_ascii=False).encode("utf-8")) > SUMMARY_BYTES:
                    summaries.pop()
        return status, config, {"history": history, "summaries": summaries}

    def sync(self):
        """Um contato. Devolve quantos segundos esperar até o próximo."""
        with self.lock:
            cfg = self.settings()
            if not (cfg["enabled"] and cfg["token"]):
                return IDLE
            status, config, bulky = self.snapshot()
            results = [{"id": i, **r} for i, r in self.outbox.items()]
            body = {"status": status, "config": config, "results": results}
            digests = {k: _digest(v) for k, v in bulky.items()}
            body.update({k: v for k, v in bulky.items() if digests[k] != self.sent.get(k)})
            reply = self.send(cfg["url"] + "/api/pc/sync", body, cfg["token"])
            for r in results:
                self.outbox.pop(r["id"], None)
            self.sent = {} if reply.get("need_full") else digests
            self.last_ok, self.error, self.failures = time.time(), "", 0
            ran = False
            for cmd in reply.get("commands") or []:
                if isinstance(cmd, dict) and isinstance(cmd.get("id"), str):
                    self.outbox[cmd["id"]] = self.execute(cmd)
                    ran = True
            if ran or reply.get("need_full"):
                return 1  # conta logo o resultado
            return WATCHING if reply.get("watching") else IDLE

    def execute(self, cmd):
        """Executa um comando uma única vez, mesmo que o site o mande de novo."""
        s = self.store
        with s.lock:
            for done in s.state["remote_done"]:
                if done["id"] == cmd["id"]:
                    return {"ok": done["ok"], "message": done["message"]}
        try:
            ok, message = True, self.guard.remote_command(str(cmd.get("kind", "")), cmd.get("args") or {})
        except Exception as e:  # um comando ruim não pode travar a fila
            ok, message = False, str(getattr(e, "message", "") or "não consegui executar")
        with s.lock:
            s.state["remote_done"].append({"id": cmd["id"], "ok": ok, "message": message[:600]})
            del s.state["remote_done"][:-100]
            s.save_state()
        return {"ok": ok, "message": message[:600]}

    def step(self):
        try:
            return self.sync()
        except RemoteError as e:
            self.error = str(e)
        except Exception as e:  # nunca derrubar a ligação por uma resposta estranha
            self.error = f"Erro no acesso remoto: {type(e).__name__}"
        self.failures += 1
        return min(MAX_WAIT, IDLE * self.failures)

    def run(self):
        while True:
            self.wake.clear()
            wait = self.step()
            self.wake.wait(wait)
