"""Verificação de vitórias em damas pela API pública do Lidraughts (somente leitura, sem chave).

A lista de partidas vem em NDJSON (um JSON por linha). Partida contra o computador traz "aiLevel"
no adversário e nunca vale ranking; no código do site, o computador não joga a damas brasileira
(só a internacional, de 100 casas, e algumas variantes).
"""
import json
import re
import time
import urllib.error
import urllib.request

SITE = "https://lidraughts.org"
API_USER = SITE + "/api/user/{u}"
API_GAMES = SITE + "/api/games/user/{u}?since={since}&max={max}"
UA = "Portao/1.0 (controle de uso caseiro)"
MAX_GAMES = 100  # sem login o site entrega cerca de 10 partidas por segundo

# chave na API -> nome na tela ("standard" é a damas internacional, 10x10)
VARIANTS = {"brazilian": "Brasileira (64 casas)", "standard": "Internacional (100 casas)", "russian": "Russa", "frisian": "Frísia"}

# Só conta partida que terminou de verdade. "timeout" é alguém que saiu: vale como vitória de quem ficou.
FINISHED = {"mate", "resign", "outoftime", "variantEnd", "draw", "stalemate"}  # para contar como partida jogada
WIN_STATUSES = {"mate", "resign", "outoftime", "variantEnd", "timeout"}


class DraughtsError(Exception):
    pass


def fetch_text(url, timeout=45):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/x-ndjson"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(5_000_000).decode("utf-8")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise DraughtsError("Usuário não encontrado no Lidraughts. Confira o nome com o responsável.") from e
        if e.code == 429:
            raise DraughtsError("O Lidraughts pediu para esperar. Tente de novo em 1 minuto.") from e
        raise DraughtsError(f"Erro do Lidraughts (HTTP {e.code}). Tente mais tarde.") from e
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise DraughtsError("Não consegui falar com o Lidraughts. Confira a internet.") from e


def valid_username(u):
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,28}[A-Za-z0-9]", u or ""))


def count_moves(moves):
    """Lances completos (um de cada lado) a partir do texto "32-28 19-23 ..."."""
    return (len(str(moves or "").split()) + 1) // 2


def _seconds(v):
    """A API manda o horário em milissegundos; qualquer outra coisa vira 0 (a partida não conta)."""
    return v / 1000 if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def parse_games(text):
    games = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            g = json.loads(line)
        except ValueError as e:
            raise DraughtsError("O Lidraughts respondeu algo que não entendi. Tente mais tarde.") from e
        if isinstance(g, dict):
            games.append(g)
    return games


def profile(username, fetch=fetch_text):
    try:
        data = json.loads(fetch(API_USER.format(u=username.lower())))
    except ValueError as e:
        raise DraughtsError("O Lidraughts respondeu algo que não entendi. Tente mais tarde.") from e
    return data if isinstance(data, dict) else {}


def find_wins(username, cfg, consumed, now=None, fetch=fetch_text):
    """Vitórias válidas e ainda não usadas, da mais antiga para a mais nova."""
    return find_games(username, cfg, consumed, now, fetch)[0]


def find_games(username, cfg, consumed, now=None, fetch=fetch_text):
    """Partidas ainda não usadas: (vitórias válidas, jogadas até o fim sem vitória válida)."""
    if not valid_username(username):
        raise DraughtsError("O usuário do Lidraughts não está configurado direito.")
    now = now or time.time()
    u = username.lower()
    since = now - cfg["window_hours"] * 3600
    variants = set(cfg["variants"])
    consumed = set(consumed)
    # "since" filtra pela criação da partida: pede um dia a mais e confere o último lance aqui
    text = fetch(API_GAMES.format(u=u, since=int((since - 86400) * 1000), max=MAX_GAMES))

    wins, played = [], []
    for g in parse_games(text):
        url = f"{SITE}/{g.get('id', '')}"
        end = _seconds(g.get("lastMoveAt"))
        if not g.get("id") or url in consumed or end < since:
            continue
        if g.get("variant") not in variants or g.get("initialFen"):  # posição montada à mão não vale
            continue
        players = g.get("players") or {}
        mine = [c for c in ("white", "black") if str(((players.get(c) or {}).get("user") or {}).get("id", "")).lower() == u]
        if len(mine) != 1:  # não jogou, ou jogou contra si mesmo
            continue
        color = mine[0]
        opp = players.get("black" if color == "white" else "white") or {}
        level = opp.get("aiLevel")
        if level is not None:
            if not cfg["allow_computer"] or level < cfg["min_computer_level"]:
                continue
            opponent = f"computador nível {level}"
        else:
            opponent = str((opp.get("user") or {}).get("name", ""))
            if not opponent or (cfg["rated_only"] and not g.get("rated")):  # anônimo: daria para ser a própria pessoa
                continue
        won = g.get("winner") == color
        moves = count_moves(g.get("moves"))
        item = {"url": url, "end_time": end, "opponent": opponent}
        if won and g.get("status") in WIN_STATUSES and moves >= cfg["min_moves"]:
            wins.append(item)
            continue
        # "timeout" = alguém saiu: só conta se quem saiu foi o rival
        finished = g.get("status") in FINISHED or (won and g.get("status") == "timeout")
        lasted = end - _seconds(g.get("createdAt")) if _seconds(g.get("createdAt")) else 0
        if finished and moves >= cfg.get("played_min_moves", 0) and lasted >= cfg.get("played_min_minutes", 0) * 60:
            played.append(item)
    wins.sort(key=lambda x: x["end_time"])
    played.sort(key=lambda x: x["end_time"])
    return wins, played
