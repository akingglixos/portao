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


def archive_urls(u, now, fetch):
    """Arquivos a ler: os dois últimos da lista e o do mês atual, mesmo que a lista ainda não o tenha.
    O Chess.com guarda a lista em cache; na virada do mês (21h do último dia, no horário de Brasília)
    o arquivo novo pode existir antes de aparecer nela."""
    listed = fetch(API.format(u=u) + "/games/archives").get("archives", [])[-2:]
    month = time.strftime("%Y/%m", time.gmtime(now))
    current = API.format(u=u) + f"/games/{month}"
    if any(url.endswith("/" + month) for url in listed):
        current = None
    return listed, current


def find_games(username, cfg, consumed, now=None, fetch=fetch_json, report=None):
    """Partidas ainda não usadas: (vitórias válidas, jogadas até o fim sem vitória válida).

    `report`, se vier, é preenchido com "newest" (fim da partida mais nova que o Chess.com mostrou) e
    "refused" (vitórias que não contaram como vitória: rival, fim, motivo). "floor" diz desde quando
    procurar vitórias que ficaram de fora por serem antigas."""
    if not valid_username(username):
        raise ChessError("O usuário do Chess.com não está configurado direito.")
    now = now or time.time()
    u = username.lower()
    since = now - cfg["window_hours"] * 3600
    floor = min(since, report.get("floor", since)) if report is not None else since
    classes = set(cfg["time_classes"])
    consumed = set(consumed)

    listed, current = archive_urls(u, now, fetch)
    games = [g for url in listed for g in fetch(url).get("games", [])]
    if current:
        try:
            games += fetch(current).get("games", [])
        except ChessError:
            pass  # ainda não há partidas neste mês
    wins, played, refused, seen, newest = [], [], [], set(), 0
    for g in games:
        url, end = g.get("url"), g.get("end_time", 0)
        if url in seen:
            continue
        seen.add(url)
        newest = max(newest, end)
        if end < floor or url in consumed:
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
        won = me.get("result") == "win"
        moves = count_moves(g.get("pgn", ""))
        item = {"url": url, "end_time": end, "time_class": g.get("time_class"), "opponent": opp.get("username", "")}

        why = None  # motivo para a partida não valer nada
        if end < since:
            why = "old"
        elif g.get("rules") != "chess":
            why = "variant"
        elif g.get("time_class") not in classes:
            why = "pace"
        elif cfg["rated_only"] and not g.get("rated"):
            why = "unrated"
        if why is None:
            # vitória por abandono do rival não conta como vitória (mas a partida jogada conta)
            if won and opp.get("result") != "abandoned" and moves >= cfg["min_moves"]:
                wins.append(item)
                continue
            if (me.get("result") != "abandoned" and moves >= cfg.get("played_min_moves", 0)
                    and duration(g) >= cfg.get("played_min_minutes", 0) * 60):
                played.append(item)  # jogou de verdade: lances e tempo mínimos, sem largar a partida
            why = "abandoned" if opp.get("result") == "abandoned" else "short"
        if won:
            refused.append({**item, "why": why, "as_played": bool(played) and played[-1]["url"] == url})
    wins.sort(key=lambda x: x["end_time"])
    played.sort(key=lambda x: x["end_time"])
    if report is not None:
        report["newest"] = newest
        report["refused"] = sorted(refused, key=lambda x: x["end_time"])
    return wins, played
