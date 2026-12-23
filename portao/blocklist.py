"""Lista de bloqueio mantida num arquivo do GitHub (bloqueios.txt), somada à lista do painel.

Formato do arquivo (texto simples, uma entrada por linha; '#' começa um comentário):

    [programas]
    steam.exe
    discord.exe

    [sites]
    youtube.com
    roblox.com

Sem cabeçalho, o Portão adivinha: o que termina em .exe é programa; o resto é site.
Entradas inválidas, programas protegidos do Windows e sites de que o próprio Portão precisa
(Chess.com, GitHub, IA) são ignorados e aparecem no painel. O arquivo só é lido do repositório
configurado para atualizações, no endereço fixo raw.githubusercontent.com/<repo>/main/bloqueios.txt.
"""
import re

from . import osops, updater

FILE = "bloqueios.txt"
BRANCH = "main"
MAX_BYTES = 64 * 1024
MAX_ENTRIES = 500

SECTIONS = {
    "programas": "programs", "programa": "programs", "processos": "programs", "programs": "programs",
    "sites": "sites", "site": "sites", "dominios": "sites", "domínios": "sites", "domains": "sites",
}


def _repo(repo):
    if not updater.REPO_RE.match(repo or ""):
        raise updater.UpdateError("Informe o repositório (usuario/nome) na aba Atualização e salve.")
    return repo


def raw_url(repo):
    return f"https://raw.githubusercontent.com/{_repo(repo)}/{BRANCH}/{FILE}"


def view_url(repo):
    return f"https://github.com/{_repo(repo)}/blob/{BRANCH}/{FILE}"


def edit_url(repo):
    return f"https://github.com/{_repo(repo)}/edit/{BRANCH}/{FILE}"


def parse(text, extra_protected=()):
    """Texto do arquivo -> {'programs': [...], 'sites': [...], 'ignored': [motivos]}."""
    out = {"programs": [], "sites": [], "ignored": []}
    section = None  # None = adivinhar; "?" = seção desconhecida (ignora até o próximo cabeçalho)
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            section = SECTIONS.get(m.group(1).strip().lower(), "?")
            if section == "?":
                out["ignored"].append(f"linha {n}: seção desconhecida [{m.group(1).strip()[:30]}] (use [programas] ou [sites])")
            continue
        if section == "?":
            continue
        kind = section or ("programs" if line.lower().endswith(".exe") else "sites")
        if kind == "programs":
            ok = osops.clean_process(line)
            if not ok:
                out["ignored"].append(f"linha {n}: programa inválido ou protegido pelo Windows: {line[:40]}")
                continue
        else:
            ok = osops.clean_domain(line)
            if not ok:
                out["ignored"].append(f"linha {n}: site inválido: {line[:40]}")
                continue
            if osops.is_protected_domain(ok, extra_protected):
                out["ignored"].append(f"linha {n}: o Portão precisa desse site para funcionar: {ok}")
                continue
        bucket = out[kind]
        if ok in bucket:
            continue
        if len(bucket) >= MAX_ENTRIES:
            out["ignored"].append(f"mais de {MAX_ENTRIES} itens em {'programas' if kind == 'programs' else 'sites'}: o resto foi ignorado")
            continue
        bucket.append(ok)
    out["ignored"] = out["ignored"][:50]
    return out


def fetch(repo, get, extra_protected=()):
    """Baixa e lê o bloqueios.txt do repositório. `get` é o mesmo baixador do atualizador."""
    url = raw_url(repo)
    try:
        raw = get(url, MAX_BYTES, 25, "text/plain")
    except updater.NotFound as e:
        raise updater.UpdateError(
            f"Não achei o arquivo {FILE} na branch {BRANCH} do repositório {repo}. Crie-o no GitHub (há um modelo no LEIA-ME)."
        ) from e
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise updater.UpdateError(f"O arquivo {FILE} precisa estar em UTF-8 (texto simples).") from e
    return parse(text, extra_protected)
