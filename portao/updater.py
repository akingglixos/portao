"""Atualização do Portão: checa versão nova no GitHub, instala ao lado da atual e permite voltar.

Layout da instalação (Windows), a partir da pasta raiz (PORTAO_ROOT):
    current.txt, previous.txt          qual versão está ativa e qual é a anterior
    versions\\X.Y.Z\\portao\\*.py         o código de cada versão
Os atalhos (portao_guard.pyw e portao_ui.pyw) leem current.txt para decidir o que rodar.
Só o serviço (administrador) escreve aqui; usuário comum só lê e executa.
"""
import hashlib
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile

from . import INSTALLER_LEVEL, __version__

UA = "Portao-updater/1"
MAX_ZIP = 20 * 1024 * 1024
MAX_UNPACKED = 60 * 1024 * 1024
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}/[A-Za-z0-9_.-]{1,100}$")
VER_RE = re.compile(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
# O pacote só pode conter módulos Python dentro de portao/ (nada de executáveis, caminhos absolutos ou '..').
MEMBER_RE = re.compile(r"^portao/([A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py$")


class UpdateError(Exception):
    pass


class NotFound(UpdateError):
    """O GitHub respondeu 404 (nome errado, repositório privado ou arquivo que não existe)."""


class CurlFailed(UpdateError):
    """O curl do Windows não conseguiu nem chegar ao GitHub (diferente de receber um 404, por exemplo)."""


# ---------------------------------------------------------------- versões e ponteiros
def parse_version(s):
    m = VER_RE.match(str(s or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def canon(s):
    v = parse_version(s)
    return ".".join(map(str, v)) if v else ""


def root():
    return os.environ.get("PORTAO_ROOT") or None


def version_dir(v, r=None):
    return os.path.join(r or root(), "versions", v)


def has_version(v, r=None):
    return bool(v) and os.path.isfile(os.path.join(version_dir(v, r), "portao", "__init__.py"))


def read_pointer(name, r=None):
    try:
        with open(os.path.join(r or root(), name + ".txt"), "r", encoding="ascii", errors="ignore") as f:
            return canon(f.read().strip())
    except (OSError, TypeError):
        return ""


def write_pointer(name, value, r=None):
    path = os.path.join(r or root(), name + ".txt")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(value + "\n")
    os.replace(tmp, path)


def prune(r=None):
    """Guarda só a versão ativa e a anterior."""
    r = r or root()
    keep = {read_pointer("current", r), read_pointer("previous", r)}
    if not read_pointer("current", r):
        return  # nunca apagar nada se não sabemos qual é a ativa
    vroot = os.path.join(r, "versions")
    for name in os.listdir(vroot):
        if name.startswith(".stage-") or (parse_version(name) and name not in keep):
            shutil.rmtree(os.path.join(vroot, name), ignore_errors=True)


def rollback(r=None):
    """Troca a versão ativa pela anterior (e vice-versa, então dá para 'voltar de novo'). Devolve (nova_ativa, antiga_ativa)."""
    r = r or root()
    if not r:
        raise UpdateError("Isso só funciona na instalação do Windows.")
    cur, prev = read_pointer("current", r), read_pointer("previous", r)
    if not prev or not has_version(prev, r):
        raise UpdateError("Não há versão anterior guardada.")
    write_pointer("previous", cur, r)
    write_pointer("current", prev, r)
    return prev, cur


# ---------------------------------------------------------------- rede
def _http_status_error(code):
    if code == 404:
        return NotFound("Não achei versões publicadas nesse repositório (nome errado, privado ou sem nenhuma versão).")
    if code in (403, 429):
        return UpdateError("O GitHub limitou as consultas por agora. Tente de novo mais tarde.")
    return UpdateError(f"Erro do GitHub (HTTP {code}).")


def explain_network_error(e):
    """Traduz o erro de rede em algo que o responsável entende, sem esconder o motivo técnico."""
    r = getattr(e, "reason", None) or e
    if isinstance(r, ssl.SSLCertVerificationError):
        why = "o Windows não confiou no certificado do GitHub (confira a data e a hora do PC e rode o Windows Update)"
    elif isinstance(r, ssl.SSLError):
        why = "falha na conexão segura (SSL)"
    elif isinstance(r, socket.gaierror):
        why = "não encontrei o endereço do GitHub (DNS ou sem internet)"
    elif isinstance(r, (TimeoutError, socket.timeout)):
        why = "o GitHub demorou demais para responder"
    elif isinstance(r, (ConnectionRefusedError, PermissionError)) or getattr(r, "winerror", None) in (10013, 10061):
        why = "a conexão foi bloqueada (firewall, antivírus ou proxy)"
    elif isinstance(r, ConnectionError):
        why = "a conexão foi interrompida"
    else:
        why = "falha de rede"
    detail = f"{type(r).__name__}: {r}".replace("\n", " ")[:160]
    return f"{why} [{detail}]"


def curl_path():
    """curl.exe que vem com o Windows 10/11 (usa a conexão segura do próprio Windows). None se não existir."""
    if os.name != "nt":
        return None
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    return exe if os.path.isfile(exe) else None


def curl_get(exe, url, limit, timeout, accept):
    """Segunda via de conexão: o curl do Windows. Devolve os bytes ou levanta UpdateError."""
    cmd = [exe, "--silent", "--show-error", "--fail", "--location", "--max-redirs", "5",
           "--proto", "=https", "--proto-redir", "=https", "--max-time", str(int(timeout)),
           "--max-filesize", str(limit), "--user-agent", UA, "--header", f"Accept: {accept}", "--", url]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout + 15, creationflags=NOWIN)
    except (OSError, subprocess.SubprocessError) as e:
        raise CurlFailed(f"não rodou ({type(e).__name__})") from e
    if p.returncode == 0:
        if len(p.stdout) > limit:
            raise UpdateError("O arquivo baixado é grande demais.")
        return p.stdout
    text = p.stderr.decode("utf-8", "replace").strip().replace("\n", " ")
    m = re.search(r"error: (\d{3})", text)
    if m:
        raise _http_status_error(int(m.group(1)))
    raise CurlFailed(f"código {p.returncode}: {text[:160]}")


def http_get(url, limit, timeout=25, accept="*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            chunks, size = [], 0
            while True:
                b = resp.read(65536)
                if not b:
                    break
                size += len(b)
                if size > limit:
                    raise UpdateError("O arquivo baixado é grande demais.")
                chunks.append(b)
            return b"".join(chunks)
    except urllib.error.HTTPError as e:
        raise _http_status_error(e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        first = explain_network_error(e)
        exe = curl_path()
        if exe:  # segunda tentativa com o curl do Windows, que usa a conexão segura do próprio sistema
            try:
                return curl_get(exe, url, limit, timeout, accept)
            except CurlFailed as e2:  # outros erros (404, limite...) vêm de uma resposta real do GitHub: sobem direto
                first += f"; o curl do Windows também falhou ({e2})"
        raise UpdateError(f"Não consegui falar com o GitHub: {first}. Confira a internet, o relógio do PC e o antivírus/firewall.") from e


def check(repo, get=http_get, api="https://api.github.com"):
    """Lê a última versão publicada (release) do repositório. Não baixa o programa."""
    if not REPO_RE.match(repo or ""):
        raise UpdateError("Repositório inválido. Use o formato usuario/nome.")
    try:
        rel = json.loads(get(f"{api}/repos/{repo}/releases/latest", 1_000_000, accept="application/vnd.github+json").decode("utf-8"))
    except ValueError as e:
        raise UpdateError("Resposta inesperada do GitHub.") from e
    if not isinstance(rel, dict):
        raise UpdateError("Resposta inesperada do GitHub.")
    version = canon(rel.get("tag_name", ""))
    if not version:
        raise UpdateError("A última versão publicada não tem um número válido (use tags como v1.2.0).")
    prefix = f"https://github.com/{repo}/releases/download/"
    assets = {}
    for a in rel.get("assets") or []:
        if isinstance(a, dict) and isinstance(a.get("name"), str) and str(a.get("browser_download_url", "")).startswith(prefix):
            assets[a["name"]] = a["browser_download_url"]
    zname = f"portao-{version}.zip"
    if "manifest.json" not in assets or zname not in assets:
        raise UpdateError("A versão publicada está incompleta (faltam arquivos).")
    try:
        man = json.loads(get(assets["manifest.json"], 100_000).decode("utf-8"))
    except ValueError as e:
        raise UpdateError("Arquivo de controle da versão está ilegível.") from e
    sha = str(man.get("sha256", "")).lower() if isinstance(man, dict) else ""
    if man.get("version") != version or not re.fullmatch(r"[0-9a-f]{64}", sha) or not isinstance(man.get("installer_level"), int):
        raise UpdateError("Arquivo de controle da versão está inválido.")
    return {
        "version": version,
        "notes": str(rel.get("body") or "")[:4000],
        "zip_url": assets[zname],
        "sha256": sha,
        "installer_level": man["installer_level"],
    }


# ---------------------------------------------------------------- instalação
def _extract(data, dest):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise UpdateError("O pacote da atualização está corrompido.") from e
    with z:
        files = [i for i in z.infolist() if not i.is_dir()]
        names = {i.filename for i in files}
        if not files or any(not MEMBER_RE.match(n) for n in names):
            raise UpdateError("O pacote da atualização tem arquivos que não deveriam estar lá. Nada foi instalado.")
        if "portao/__init__.py" not in names or "portao/__main__.py" not in names:
            raise UpdateError("O pacote da atualização está incompleto.")
        if sum(i.file_size for i in files) > MAX_UNPACKED:
            raise UpdateError("O pacote da atualização é grande demais.")
        for i in files:
            target = os.path.join(dest, *i.filename.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(z.read(i))


def run_selftest(stage, version, timeout=90):
    """Roda o autoteste da versão nova num processo separado, em pasta temporária. Devolve (ok, texto)."""
    tmp = tempfile.mkdtemp(prefix="portao-selftest-")
    try:
        exe = sys.executable
        if os.path.basename(exe).lower() == "pythonw.exe":
            exe = os.path.join(os.path.dirname(exe), "python.exe")
        code = "import sys; sys.path.insert(0, %r); from portao.selftest import run; sys.exit(run(%r))" % (stage, version)
        env = dict(os.environ, PORTAO_DIR=tmp)
        for k in ("PORTAO_ROOT", "PORTAO_UI_VERSION", "PORTAO_UI_LAUNCHER", "PORTAO_UI_RESTARTED"):
            env.pop(k, None)
        try:
            r = subprocess.run([exe, "-I", "-B", "-c", code], capture_output=True, text=True, errors="replace",
                               timeout=timeout, env=env, creationflags=NOWIN)
        except subprocess.TimeoutExpired:
            return False, "O autoteste demorou demais."
        except OSError as e:
            return False, f"Não consegui rodar o autoteste: {e}"
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install(info, get=http_get, r=None, current=None):
    """Baixa, confere, testa e só então troca a versão ativa. Em qualquer falha nada muda. Devolve a versão instalada."""
    r = r or root()
    if not r:
        raise UpdateError("A atualização só funciona na instalação do Windows.")
    new = canon(info.get("version"))
    if not new or parse_version(new) <= parse_version(current or __version__):
        raise UpdateError("Essa versão não é mais nova que a instalada.")
    if info.get("installer_level", 1) > INSTALLER_LEVEL:
        raise UpdateError("Esta atualização precisa do instalador: rode o instalar.ps1 da versão nova como administrador.")
    data = get(info["zip_url"], MAX_ZIP)
    if hashlib.sha256(data).hexdigest() != info.get("sha256"):
        raise UpdateError("O arquivo baixado não confere com o esperado (corrompido). Nada foi instalado.")
    vroot = os.path.join(r, "versions")
    os.makedirs(vroot, exist_ok=True)
    stage = os.path.join(vroot, ".stage-" + uuid.uuid4().hex[:10])  # sem mkdtemp: ele restringe o acesso e a interface não leria o código
    os.makedirs(stage)
    try:
        _extract(data, stage)
        ok, out = run_selftest(stage, new)
        if not ok:
            raise UpdateError("A versão nova falhou no autoteste e não foi instalada.\n" + out[-600:])
        target = version_dir(new, r)
        if os.path.exists(target):
            shutil.rmtree(target)
        os.replace(stage, target)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    cur = read_pointer("current", r)
    if cur and cur != new:
        write_pointer("previous", cur, r)
    write_pointer("current", new, r)
    prune(r)
    return new
