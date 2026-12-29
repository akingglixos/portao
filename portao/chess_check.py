"""Verificação de vitórias pela API pública do Chess.com (somente leitura)."""
import calendar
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


def duration(g):
    """Quanto a partida durou, em segundos (0 se não der para saber). Ao vivo, o começo vem do PGN."""
    start = g.get("start_time")  # a API só manda isso nas partidas diárias
    if not start:
        pgn = g.get("pgn", "")
        d = re.search(r'\[UTCDate "(\d{4})\.(\d\d)\.(\d\d)"\]', pgn)
        t = re.search(r'\[UTCTime "(\d\d):(\d\d):(\d\d)"\]', pgn)
        if not d or not t:
            return 0
        try:
            start = calendar.timegm(tuple(int(x) for x in (*d.groups(), *t.groups())))
        except (ValueError, OverflowError):
            return 0
    return max(0, g.get("end_time", 0) - start)


def find_wins(username, cfg, consumed, now=None, fetch=fetch_json):
    """Vitórias válidas e ainda não usadas, da mais antiga para a mais nova."""
    return find_games(username, cfg, consumed, now, fetch)[0]


def find_games(username, cfg, consumed, now=None, fetch=fetch_json):
    """Partidas ainda não usadas: (vitórias válidas, jogadas até o fim sem vitória válida)."""
    if not valid_username(username):
        raise ChessError("O usuário do Chess.com não está configurado direito.")
    now = now or time.time()
    u = username.lower()
    since = now - cfg["window_hours"] * 3600
    classes = set(cfg["time_classes"])
    consumed = set(consumed)

    archives = fetch(API.format(u=u) + "/games/archives").get("archives", [])[-2:]  # mês atual e anterior
    wins, played = [], []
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
            if opp.get("username", "").lower() == u:
                continue
            moves = count_moves(g.get("pgn", ""))
            item = {"url": g.get("url"), "end_time": g.get("end_time", 0), "time_class": g.get("time_class"), "opponent": opp.get("username", "")}
            # vitória por abandono do rival não conta como vitória (mas a partida jogada conta)
            if me.get("result") == "win" and opp.get("result") != "abandoned" and moves >= cfg["min_moves"]:
                wins.append(item)
            elif (me.get("result") != "abandoned" and moves >= cfg.get("played_min_moves", 0)
                  and duration(g) >= cfg.get("played_min_minutes", 0) * 60):
                played.append(item)  # jogou de verdade: lances e tempo mínimos, sem largar a partida
    wins.sort(key=lambda x: x["end_time"])
    played.sort(key=lambda x: x["end_time"])
    return wins, played
