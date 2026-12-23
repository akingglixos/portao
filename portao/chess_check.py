"""Verificação de vitórias pela API pública do Chess.com (somente leitura)."""
import json
import re
import time
import urllib.error
import urllib.request

API = "https://api.chess.com/pub/player/{u}"
UA = "Portao/1.0 (controle de uso caseiro)"


class ChessError(Exception):
    pass


def fetch_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ChessError("Usuário não encontrado no Chess.com. Confira o nome com o responsável.") from e
        if e.code == 429:
            raise ChessError("O Chess.com pediu para esperar um pouco. Tente de novo em 1 minuto.") from e
        raise ChessError(f"Erro do Chess.com (HTTP {e.code}). Tente mais tarde.") from e
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise ChessError("Não consegui falar com o Chess.com. Confira a internet.") from e


def valid_username(u):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{3,25}", u or ""))


def count_moves(pgn):
    """Maior número de lance no PGN (ex.: '12. Nf3' -> 12)."""
    body = (pgn or "").split("\n\n", 1)[-1]
    body = re.sub(r"\{[^}]*\}", "", body)  # tira comentários e relógio
    nums = [int(n) for n in re.findall(r"(?<![\w.])(\d+)\.(?!\.)", body)]
    return max(nums) if nums else 0


def find_wins(username, cfg, consumed, now=None, fetch=fetch_json):
    """Vitórias válidas e ainda não usadas, da mais antiga para a mais nova."""
    if not valid_username(username):
        raise ChessError("O usuário do Chess.com não está configurado direito.")
    now = now or time.time()
    u = username.lower()
    since = now - cfg["window_hours"] * 3600
    classes = set(cfg["time_classes"])
    consumed = set(consumed)

    archives = fetch(API.format(u=u) + "/games/archives").get("archives", [])[-2:]  # mês atual e anterior
    wins = []
    for url in archives:
        for g in fetch(url).get("games", []):
            if g.get("rules") != "chess" or g.get("end_time", 0) < since:
                continue
            if g.get("time_class") not in classes or (cfg["rated_only"] and not g.get("rated")):
                continue
            if g.get("url") in consumed:
                continue
            w, b = g.get("white", {}), g.get("black", {})
            if w.get("username", "").lower() == u:
                me, opp = w, b
            elif b.get("username", "").lower() == u:
                me, opp = b, w
            else:
                continue
            if me.get("result") != "win" or opp.get("result") == "abandoned":
                continue  # vitória por abandono do rival não conta
            if opp.get("username", "").lower() == u:
                continue
            if count_moves(g.get("pgn", "")) < cfg["min_moves"]:
                continue
            wins.append(
                {"url": g.get("url"), "end_time": g.get("end_time", 0), "time_class": g.get("time_class"), "opponent": opp.get("username", "")}
            )
    wins.sort(key=lambda x: x["end_time"])
    return wins
