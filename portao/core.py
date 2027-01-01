"""Configuração, estado e senha do Portão.

Tudo aqui roda dentro do processo "guard" (conta do sistema). A interface
gráfica nunca lê nem grava esses arquivos: ela só conversa com o guard por
uma porta local. Assim, quem usa o PC (conta padrão) não consegue editar o
estado para se liberar.
"""
import copy
import datetime
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time

from . import draughts_check

DEFAULT_CONFIG = {
    "password": None,
    "mode": "programs",  # "programs": bloqueia programas/sites | "screen": tela cheia
    "max_unlock_minutes": 240,  # teto do saldo de tempo guardado
    "max_played_minutes_per_day": 30,  # teto diário do tempo por partidas jogadas sem vencer
    "daily_reset": {"enabled": True, "hour": 3},  # o tempo que sobrar é zerado todo dia a essa hora
    "play_window_minutes": 45,  # modo "screen": tempo para jogar sem a tela cheia
    "play_windows_per_day": 3,  # modo "screen": quantas janelas de jogo por 24 h
    "blocked_processes": [],
    "blocked_domains": [],
    "chess": {
        "enabled": True,
        "username": "",
        "window_hours": 24,
        "time_classes": ["bullet", "blitz", "rapid", "daily"],
        "rated_only": True,
        "min_moves": 10,
        "minutes_per_win": 30,  # cada vitória válida soma isso ao saldo
        "minutes_per_game": 10,  # jogou sem vencer (0 = não soma nada)
        "played_min_moves": 20,  # ...só se a partida teve pelo menos isso de lances
        "played_min_minutes": 3,  # ...e durou pelo menos isso
    },
    "draughts": {
        "enabled": False,
        "username": "",
        "minutes_per_win": 20,
        "minutes_per_game": 5,
        "played_min_moves": 20,
        "played_min_minutes": 3,
        "window_hours": 24,
        "variants": ["brazilian", "standard"],
        "rated_only": True,  # vale para partidas contra pessoas (contra o computador nunca há ranking)
        "allow_computer": True,
        "min_computer_level": 3,  # 1 a 8
        "min_moves": 15,
    },
    "summary": {
        "enabled": True,
        "min_words": 60,
        "followup": True,
        "avoid_repeat_days": 30,
        "block_paste": True,
        "unlock_minutes": 60,
        "age": 10,  # idade de quem escreve: o avaliador ajusta a exigência (padrão: criança de 10 anos)
    },
    "ai": {
        "provider": "anthropic",  # "anthropic" | "openai_compatible" (ex.: Ollama local)
        "api_key": "",
        "model": "claude-haiku-5-5",
        "base_url": "http://localhost:11434/v1",
        "max_per_day": 30,  # teto de avaliações por dia (limita o gasto da sua conta)
    },
    "blocklist": {
        "enabled": True,  # somar a lista do arquivo bloqueios.txt do repositório do GitHub
    },
    "update": {
        "enabled": True,  # verificar sozinho e avisar (instalar sempre exige a senha)
        "repo": "",  # "usuario/nome" no GitHub
    },
    "remote": {  # acesso pelo site; só muda pela aba Remoto (conectar / desconectar)
        "enabled": False,
        "url": "",
        "token": "",  # código secreto deste PC no site
        "send_summaries": True,  # mandar também os textos dos resumos
    },
}

DEFAULT_STATE = {
    "balance": 0,  # segundos de uso guardados; só diminuem enquanto o computador está em uso
    "paused": False,
    "balance_day": "",  # a que "dia" pertence o saldo (o dia vira na hora escolhida, não à meia-noite)
    "usage": {},  # por dia: segundos usados e ganhos
    "played_bonus": {"day": "", "minutes": 0},  # quanto já saiu hoje por partidas sem vitória
    "unlocked_until": 0,  # modelo antigo (até a 1.2.x): só é lido para converter em saldo
    "challenge_until": 0,
    "consumed_games": [],
    "used_texts": [],
    "history": [],
    "summaries": [],
    "play_starts": [],
    "blocked_hits": 0,
    "last_blocked": "",
    "last_seen": 0,
    "last_version": "",
    "ai_calls": [],  # horários das últimas chamadas à IA (para o limite por hora e por dia)
    "remote_block": {"checked": 0, "programs": [], "sites": [], "ignored": [], "error": ""},
    "skip_update": "",  # não avisar dessa versão (nem de menores): usada depois de voltar atrás
    "remote_done": [],  # comandos do site já executados (para não repetir)
    "update": {"checked": 0, "latest": "", "notes": "", "zip_url": "", "sha256": "", "level": 1, "error": ""},
}

CHOICES = {"mode": ("programs", "screen"), "ai.provider": ("anthropic", "openai_compatible")}
TIME_CLASSES = ("bullet", "blitz", "rapid", "daily")


def data_dir():
    d = os.environ.get("PORTAO_DIR")
    if not d:
        if os.name == "nt":
            d = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Portao")
        else:
            d = os.path.join(os.path.expanduser("~"), ".portao")
    os.makedirs(d, exist_ok=True)
    return d


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def hash_password(pw, iters=200_000):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iters)
    return {"salt": salt.hex(), "iters": iters, "hash": h.hex()}


def verify_password(pw, rec):
    if not rec:
        return False
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(rec["salt"]), rec["iters"])
    return hmac.compare_digest(h.hex(), rec["hash"])


def norm_text(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def _clean(patch, default, path=""):
    """Mantém só chaves conhecidas, com o tipo certo. Nunca aceita 'password'."""
    out = {}
    for key, dv in default.items():
        if key == "password" or key not in patch:
            continue
        v, p = patch[key], f"{path}{key}"
        if isinstance(dv, dict):
            if isinstance(v, dict):
                out[key] = _clean(v, dv, p + ".")
        elif isinstance(dv, bool):
            out[key] = bool(v)
        elif isinstance(dv, int):
            try:
                out[key] = max(0, min(int(v), 100_000))
            except (TypeError, ValueError):
                pass
        elif isinstance(dv, list):
            if isinstance(v, str):
                v = v.splitlines()
            if isinstance(v, list):
                items = [str(x).strip() for x in v if str(x).strip()]
                if p == "chess.time_classes":
                    items = [x for x in items if x in TIME_CLASSES]
                if p == "draughts.variants":
                    items = [x for x in items if x in draughts_check.VARIANTS]
                out[key] = items[:200]
        elif isinstance(dv, str):
            s = str(v).strip()[:300]
            if p in CHOICES and s not in CHOICES[p]:
                continue
            out[key] = s
    return out


HISTORY_KEPT = 1000
SUMMARIES_KEPT = 80
USAGE_DAYS = 30

# Nome de cada opção no registro de mudanças. O que não está aqui (senha, ligação com o site) é anotado por quem muda.
SECTION_NAMES = {"chess": "Xadrez", "draughts": "Damas", "summary": "Resumo", "ai": "IA", "blocklist": "Lista do GitHub",
                 "update": "Atualização", "daily_reset": "Zerar por dia"}
OPTION_NAMES = {
    "mode": "como bloquear", "max_unlock_minutes": "máximo de tempo guardado (min)",
    "max_played_minutes_per_day": "máximo por dia sem vencer (min)", "play_window_minutes": "janela para jogar (min)",
    "play_windows_per_day": "janelas por dia", "blocked_processes": "programas bloqueados", "blocked_domains": "sites bloqueados",
    "enabled": "ligado", "hour": "hora da virada", "username": "usuário", "window_hours": "contar partidas das últimas (h)",
    "time_classes": "ritmos", "rated_only": "só com ranking", "min_moves": "mínimo de lances", "minutes_per_win": "vitória soma (min)",
    "minutes_per_game": "jogar sem vencer soma (min)", "played_min_moves": "lances mínimos sem vencer",
    "played_min_minutes": "duração mínima sem vencer (min)", "variants": "tipos de damas", "allow_computer": "vale contra o computador",
    "min_computer_level": "nível mínimo do computador", "min_words": "mínimo de palavras", "followup": "perguntas extras",
    "avoid_repeat_days": "não repetir por (dias)", "block_paste": "bloquear colar", "unlock_minutes": "resumo soma (min)",
    "age": "idade", "provider": "serviço", "api_key": "chave", "model": "modelo", "base_url": "endereço",
    "max_per_day": "avaliações por dia", "repo": "repositório",
}


VALUE_NAMES = {
    "programs": "programas e sites", "screen": "tela cheia", "bullet": "bullet", "blitz": "blitz", "rapid": "rápida",
    "daily": "diária", "brazilian": "brasileira", "standard": "internacional", "russian": "russa", "frisian": "frísia",
}


def _show(v, key=""):
    if key in ("mode", "time_classes", "variants"):
        return VALUE_NAMES.get(v, str(v))
    if isinstance(v, bool):
        return "sim" if v else "não"
    return str(v) if v not in ("", None) else "(vazio)"


def describe_changes(old, new):
    """Frases curtas com o que mudou entre duas configurações. Nunca mostra a chave da IA."""
    out = []

    def compare(a, b, key, prefix):
        name = prefix + OPTION_NAMES.get(key, key)
        if isinstance(b, dict):
            section = SECTION_NAMES.get(key, key) + ": "
            for k in b:
                compare(a.get(k), b[k], k, section)
        elif a == b:
            return
        elif key == "api_key":
            out.append(prefix + "chave da IA trocada")
        elif isinstance(b, list):
            added = [_show(x, key) for x in b if x not in (a or [])]
            removed = [_show(x, key) for x in (a or []) if x not in b]
            if added or removed:  # só mudar a ordem não conta
                parts = (["entrou " + ", ".join(added)] if added else []) + (["saiu " + ", ".join(removed)] if removed else [])
                out.append(f"{name}: {'; '.join(parts)}")
        else:
            out.append(f"{name}: {_show(a, key)} → {_show(b, key)}")

    for key in DEFAULT_CONFIG:
        if key not in ("password", "remote"):
            compare(old.get(key), new.get(key), key, "")
    return out


class Store:
    def __init__(self, directory=None):
        self.dir = directory or data_dir()
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.RLock()
        raw = self._read("config.json")
        self.config = deep_merge(DEFAULT_CONFIG, raw)
        chess = raw.get("chess") if isinstance(raw.get("chess"), dict) else {}
        if "unlock_minutes" in chess and "minutes_per_win" not in chess:  # da 1.2.x: "3 vitórias = 120 min" vira "40 por vitória"
            try:
                per = round(int(chess["unlock_minutes"]) / max(1, int(chess.get("min_wins", 1))))
                self.config["chess"]["minutes_per_win"] = max(1, per)
            except (TypeError, ValueError):
                pass
        self.state = deep_merge(DEFAULT_STATE, self._read("state.json"))

    # ---------- disco ----------
    def _path(self, name):
        return os.path.join(self.dir, name)

    def _read(self, name):
        try:
            with open(self._path(name), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, name, data):
        tmp = self._path(name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())  # queda de energia não pode deixar o arquivo vazio
        os.replace(tmp, self._path(name))

    def save_config(self):
        with self.lock:
            self._write("config.json", self.config)

    def save_state(self):
        with self.lock:
            self._write("state.json", self.state)

    # ---------- configuração ----------
    def update_config(self, patch):
        """Valida e grava. Devolve uma lista de avisos (itens ignorados) para mostrar ao responsável."""
        from .osops import clean_domain, clean_process

        warnings = []
        with self.lock:
            cleaned = _clean(patch, DEFAULT_CONFIG)
            cleaned.pop("remote", None)  # a ligação com o site não muda por aqui
            # as listas vêm inteiras da tela, então substituem (não somam)
            merged = deep_merge(self.config, cleaned)
            c, s = merged["chess"], merged["summary"]
            d = merged["draughts"]
            for game in (c, d):
                game["window_hours"] = max(1, game["window_hours"])
                game["minutes_per_win"] = max(1, game["minutes_per_win"])
                game["min_moves"] = max(0, game["min_moves"])
                sent = cleaned.get("chess" if game is c else "draughts", {})
                if "minutes_per_game" in sent and game["minutes_per_game"] > game["minutes_per_win"]:
                    warnings.append(f"Jogar sem vencer não pode somar mais que vencer; usei {game['minutes_per_win']} min.")
                    game["minutes_per_game"] = game["minutes_per_win"]
            d["min_computer_level"] = max(1, min(d["min_computer_level"], 8))
            if d["username"] and not draughts_check.valid_username(d["username"]):
                warnings.append(f"Usuário do Lidraughts inválido, mantive o anterior: {d['username']}")
                d["username"] = self.config["draughts"]["username"]
            merged["daily_reset"]["hour"] = min(merged["daily_reset"]["hour"], 23)
            s["unlock_minutes"] = max(1, s["unlock_minutes"])
            s["min_words"] = max(10, s["min_words"])
            s["age"] = max(5, min(s["age"], 99))
            merged["ai"]["max_per_day"] = max(1, min(merged["ai"]["max_per_day"], 500))
            merged["max_unlock_minutes"] = max(1, merged["max_unlock_minutes"])
            merged["play_window_minutes"] = max(1, merged["play_window_minutes"])
            merged["play_windows_per_day"] = max(1, merged["play_windows_per_day"])
            if c["username"] and not re.fullmatch(r"[A-Za-z0-9_-]{3,25}", c["username"]):
                warnings.append(f"Usuário do Chess.com inválido, mantive o anterior: {c['username']}")
                c["username"] = self.config["chess"]["username"]
            from .updater import REPO_RE

            if merged["update"]["repo"] and not REPO_RE.match(merged["update"]["repo"]):
                warnings.append("Repositório de atualização inválido (use usuario/nome); mantive o anterior.")
                merged["update"]["repo"] = self.config["update"]["repo"]
            if not merged["ai"]["base_url"].startswith(("http://", "https://")):
                warnings.append("O endereço da IA precisa começar com http:// ou https://; mantive o anterior.")
                merged["ai"]["base_url"] = self.config["ai"]["base_url"]
            from urllib.parse import urlparse

            from .osops import is_protected_domain

            ai_host = (urlparse(merged["ai"]["base_url"]).hostname or "") if merged["ai"]["provider"] != "anthropic" else ""
            site_host = (urlparse(merged["remote"]["url"]).hostname or "") if merged["remote"]["token"] else ""
            doms = []
            for d in merged["blocked_domains"]:
                ok = clean_domain(d)
                if not ok:
                    warnings.append(f"Site ignorado (inválido): {d}")
                elif is_protected_domain(ok, (ai_host, site_host)):
                    warnings.append(f"Site ignorado (o Portão precisa dele para funcionar): {ok}")
                elif ok not in doms:
                    doms.append(ok)
            merged["blocked_domains"] = doms
            procs = []
            for p in merged["blocked_processes"]:
                ok = clean_process(p)
                if not ok:
                    warnings.append(f"Programa ignorado (inválido ou protegido pelo sistema): {p}")
                elif ok not in procs:
                    procs.append(ok)
            merged["blocked_processes"] = procs
            reset_changed = merged["daily_reset"] != self.config["daily_reset"]
            self.config = merged
            self.save_config()
            if reset_changed:  # trocar a hora não zera na mesma hora: a regra nova vale da próxima virada em diante
                self.state["balance_day"] = self.day_of()
                self.save_state()
        return warnings

    # ---------- senha ----------
    def has_password(self):
        return bool(self.config.get("password"))

    def set_password(self, pw):
        with self.lock:
            self.config["password"] = hash_password(pw)
            self.save_config()

    def check_password(self, pw):
        return verify_password(pw, self.config.get("password"))

    # ---------- bloqueio e saldo de tempo ----------
    def locked(self):
        return bool(self.state["paused"]) or self.state["balance"] <= 0

    def playing(self, now=None):
        """Janela de jogo aberta (só no modo tela cheia): a tela some, mas o PC ainda não está liberado."""
        return (now or time.time()) < self.state["challenge_until"]

    def remaining(self):
        return max(0, int(math.ceil(self.state["balance"])))

    def consume(self, seconds):
        with self.lock:
            self.state["balance"] = max(0, self.state["balance"] - max(0, seconds))

    # ---------- virada do dia ----------
    def day_of(self, now=None):
        """O "dia" do saldo, no relógio do PC: antes da hora da virada ainda é o dia anterior."""
        d = datetime.datetime.fromtimestamp(now or time.time())
        if d.hour < self.config["daily_reset"]["hour"]:
            d -= datetime.timedelta(days=1)
        return d.date().isoformat()

    def day_start(self, now=None):
        """Quando o dia atual começou (horário da última virada)."""
        day = datetime.date.fromisoformat(self.day_of(now))
        return datetime.datetime.combine(day, datetime.time(self.config["daily_reset"]["hour"])).timestamp()

    def rollover(self, now=None):
        """Se o dia virou, zera o tempo que sobrou (quando essa opção está ligada)."""
        with self.lock:
            today, last = self.day_of(now), self.state["balance_day"]
            if today == last:
                return
            if last and today < last:
                # relógio ou fuso voltou: um dia é só espera; mais que isso, a data anterior estava errada
                if (datetime.date.fromisoformat(last) - datetime.date.fromisoformat(today)).days > 1:
                    self.state["balance_day"] = today
                    self.save_state()
                return
            self.state["balance_day"] = today
            lost = self.remaining()
            if last and self.config["daily_reset"]["enabled"] and (lost or self.state["paused"]):
                self.state["balance"] = 0
                self.state["paused"] = False
                self.state["challenge_until"] = 0
                self.log("lock", True, f"virada do dia: {lost // 60} min que sobraram foram zerados", now)
            self.save_state()

    def count_usage(self, key, seconds, now=None):
        """Soma ao resumo do dia: key é "used" (tempo gasto) ou "earned" (tempo ganho)."""
        if seconds <= 0:
            return
        with self.lock:
            usage = self.state["usage"]
            day = usage.setdefault(self.day_of(now), {"used": 0, "earned": 0})
            day[key] = day[key] + seconds
            for old in sorted(usage)[:-USAGE_DAYS]:
                del usage[old]

    def log(self, kind, ok, detail="", now=None):
        with self.lock:
            h = self.state["history"]
            h.append({"ts": int(now or time.time()), "kind": kind, "ok": bool(ok), "detail": detail[:600]})
            del h[:-HISTORY_KEPT]
            self.save_state()

    def grant(self, minutes, who, detail="", now=None):
        """Soma 'minutes' ao saldo (até o teto). Devolve os segundos de saldo."""
        with self.lock:
            self.rollover(now)  # tempo dado depois da virada não pode ser zerado junto com o de ontem
            cap = self.config["max_unlock_minutes"] * 60
            before = self.state["balance"]
            self.state["balance"] = max(self.state["balance"], min(self.state["balance"] + minutes * 60, cap))
            self.count_usage("earned", self.state["balance"] - before, now)
            self.state["challenge_until"] = 0
            self.log("unlock", True, f"{who}: {detail} (+{minutes} min)", now)
            return self.remaining()

    def set_paused(self, on, now=None, who="no PC"):
        with self.lock:
            self.state["paused"] = bool(on)
            self.state["challenge_until"] = 0
            self.log("pausa", True, f"{'pausado' if on else 'retomado'} {who} com {self.remaining() // 60} min de saldo", now)

    def relock(self, who, now=None):
        """Zera o saldo e bloqueia."""
        with self.lock:
            lost = self.remaining()
            self.state["balance"] = 0
            self.state["paused"] = False
            self.state["challenge_until"] = 0
            self.log("lock", True, f"{who}: tempo zerado ({lost // 60} min)", now)

    # ---------- resumos já usados ----------
    def text_used(self, title, text, days, now=None):
        now = now or time.time()
        th, nt = hashlib.sha256(norm_text(text).encode()).hexdigest(), norm_text(title)
        for u in self.state["used_texts"]:
            if u["h"] == th:
                return "Esse texto já foi usado antes. Escreva um resumo novo."
            if u["t"] == nt and days > 0 and now - u["ts"] < days * 86400:
                return f"Você já usou esse título nos últimos {days} dias. Escolha outro livro ou filme."
        return ""

    def mark_text_used(self, title, text, now=None):
        with self.lock:
            self.state["used_texts"].append(
                {"h": hashlib.sha256(norm_text(text).encode()).hexdigest(), "t": norm_text(title), "ts": int(now or time.time())}
            )
            del self.state["used_texts"][:-1000]
            self.save_state()

    def keep_summary(self, kind, title, text, qa, now=None, ok=True, feedback=""):
        """Guarda o resumo (aprovado ou não) e as respostas para o responsável poder ler depois."""
        with self.lock:
            self.state["summaries"].append(
                {"ts": int(now or time.time()), "kind": kind, "title": title, "text": text, "qa": [list(x) for x in qa],
                 "ok": bool(ok), "feedback": str(feedback)[:600]}
            )
            del self.state["summaries"][:-SUMMARIES_KEPT]
            self.save_state()
