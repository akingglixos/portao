"""Operações no sistema: bloquear sites (arquivo hosts), encerrar programas, sair da sessão.

Só o serviço "guard" (conta SYSTEM/administrador) chama isto. No Windows usa
tasklist/taskkill e o arquivo hosts; em Linux existe apenas para os testes.
"""
import csv
import io
import os
import re
import signal
import struct
import subprocess

IS_WIN = os.name == "nt"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Nunca encerrar: derrubar isso quebra o Windows ou o próprio Portão.
PROTECTED = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe", "explorer.exe", "dwm.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "runtimebroker.exe",
    "python.exe", "pythonw.exe", "py.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "conhost.exe", "msiexec.exe", "taskmgr.exe", "regedit.exe", "mmc.exe",
    "init", "systemd", "python", "python3", "bash", "sh",
}

# Sites que o próprio Portão usa (xadrez, atualização, lista do GitHub, IA): bloqueá-los quebraria o programa.
PROTECTED_DOMAINS = ("chess.com", "lidraughts.org", "github.com", "githubusercontent.com", "anthropic.com")

BEGIN = "# >>> PORTAO INICIO (gerenciado automaticamente, nao edite) >>>"
END = "# <<< PORTAO FIM <<<"
_OURS = re.compile(r"^\s*(0\.0\.0\.0|::1)\s+\S+\s*$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,23}$")
_PROC = re.compile(r"^[\w .()+-]{1,64}$")


# ---------- limpeza de entradas do responsável ----------
def clean_domain(d):
    d = (d or "").strip().lower()
    d = re.sub(r"^[a-z][a-z0-9+.-]*://", "", d)
    d = re.split(r"[/?#:]", d, maxsplit=1)[0].strip(".")
    if d.startswith("www."):
        d = d[4:]
    return d if _DOMAIN.match(d) else ""


def is_protected_domain(d, extra=()):
    """True se bloquear esse site quebraria o Portão (o domínio ou um subdomínio dele)."""
    d = (d or "").strip().lower()
    return any(d == h or d.endswith("." + h) for h in (*PROTECTED_DOMAINS, *[x for x in extra if x]))


def clean_process(p):
    p = (p or "").strip().lower()
    if not p or not _PROC.match(p) or "/" in p or "\\" in p:
        return ""
    if IS_WIN and "." not in p:
        p += ".exe"
    return "" if p in PROTECTED else p


# ---------- arquivo hosts ----------
def hosts_path():
    if os.environ.get("PORTAO_HOSTS"):
        return os.environ["PORTAO_HOSTS"]
    if IS_WIN:
        return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "drivers", "etc", "hosts")
    return "/etc/hosts"


def build_block(domains):
    lines = [BEGIN]
    for d in domains:
        for h in (d, "www." + d):
            lines.append(f"0.0.0.0 {h}")
            lines.append(f"::1 {h}")
    lines.append(END)
    return lines


def strip_block(text):
    """Remove o trecho do Portão. Se o marcador de fim sumir, só descarta linhas que são nossas."""
    out, skipping = [], False
    for ln in text.splitlines():
        s = ln.strip()
        if s == BEGIN:
            skipping = True
            continue
        if skipping:
            if s == END:
                skipping = False
                continue
            if _OURS.match(ln):
                continue
            skipping = False
        out.append(ln)
    return out


def apply_hosts(domains, path=None):
    """Deixa o hosts com exatamente os 'domains' bloqueados (lista vazia = remove o bloqueio).
    Devolve True se o arquivo mudou."""
    path = path or hosts_path()
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
            raw = f.read()
    except FileNotFoundError:
        raw = ""
    if not domains and BEGIN not in raw:
        return False
    nl = "\r\n" if (IS_WIN or "\r\n" in raw) else "\n"
    lines = strip_block(raw) + (build_block(domains) if domains else [])
    text = nl.join(lines).rstrip("\r\n") + nl
    if text == raw:
        return False
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)
    return True


def flush_dns():
    if IS_WIN:
        try:
            subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=15, creationflags=NOWIN)
        except (OSError, subprocess.SubprocessError):
            pass


# ---------- programas ----------
def list_processes():
    """{nome_em_minusculas: [pid, ...]}"""
    procs = {}
    try:
        if IS_WIN:
            r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                               errors="replace", timeout=20, creationflags=NOWIN)
            for row in csv.reader(io.StringIO(r.stdout)):
                if len(row) >= 2 and row[1].isdigit():
                    procs.setdefault(row[0].lower(), []).append(int(row[1]))
        else:
            r = subprocess.run(["ps", "-eo", "pid=,comm="], capture_output=True, text=True, timeout=20)
            for ln in r.stdout.splitlines():
                pid, _, name = ln.strip().partition(" ")
                if pid.isdigit():
                    procs.setdefault(name.strip().lower(), []).append(int(pid))
    except (OSError, subprocess.SubprocessError):
        pass
    return procs


def kill_pid(pid):
    try:
        if IS_WIN:
            r = subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=15, creationflags=NOWIN)
            return r.returncode == 0
        os.kill(pid, signal.SIGKILL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def kill_blocked(names):
    """Encerra todos os processos com esses nomes. Devolve os nomes que foram encerrados."""
    wanted = [n for n in names if n and n not in PROTECTED]
    if not wanted:
        return []
    procs, killed = list_processes(), []
    for n in wanted:
        key = n if IS_WIN else n[:15]  # em Linux 'comm' é cortado em 15 caracteres
        for pid in procs.get(key, []):
            if pid != os.getpid() and kill_pid(pid) and n not in killed:
                killed.append(n)
    return killed


# ---------- sessão do Windows ----------
def disconnect_active_session():
    """Volta a tela de entrada do Windows (a sessão e os programas abertos continuam)."""
    if not IS_WIN:
        return False
    import ctypes
    from ctypes import wintypes

    try:
        get_sid = ctypes.windll.kernel32.WTSGetActiveConsoleSessionId
        get_sid.restype = wintypes.DWORD  # sem sinal: 0xFFFFFFFF significa "nenhuma sessão"
        sid = get_sid()
        if sid == 0xFFFFFFFF:
            return False
        fn = ctypes.windll.wtsapi32.WTSDisconnectSession
        fn.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL]
        fn.restype = wintypes.BOOL
        return bool(fn(None, sid, False))
    except OSError:
        return False


# ---------- o computador está sendo usado? ----------
def away_from_info(session_id, user, info):
    """Decide a partir do que o Windows respondeu sobre a sessão da tela.

    'user' e 'info' são os bytes de WTSUserName e WTSSessionInfoEx (ou None se a consulta falhou).
    Só devolve True com certeza: tela de login (ninguém entrou) ou sessão bloqueada (Win+L).
    Na dúvida devolve False, e o tempo continua contando.
    """
    if session_id == 0xFFFFFFFF:
        return False
    if user is not None and not user.decode("utf-16-le", "ignore").strip("\0"):
        return True
    if info is None or len(info) < 20:
        return False
    # WTSINFOEXW: Level (4 bytes), 4 de alinhamento, depois SessionId, SessionState, SessionFlags
    level = struct.unpack_from("<I", info, 0)[0]
    sid, _state, flags = struct.unpack_from("<III", info, 8)
    return level == 1 and sid == session_id and flags == 0  # 0 = bloqueada, 1 = desbloqueada


def session_away():
    if not IS_WIN:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32")
        wts = ctypes.WinDLL("wtsapi32")
        kernel.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
        query = wts.WTSQuerySessionInformationW
        query.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        query.restype = wintypes.BOOL
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        sid = kernel.WTSGetActiveConsoleSessionId()

        def ask(info_class):
            buf, size = ctypes.c_void_p(), wintypes.DWORD()
            if not query(None, sid, info_class, ctypes.byref(buf), ctypes.byref(size)):
                return None
            try:
                return ctypes.string_at(buf, size.value)
            finally:
                wts.WTSFreeMemory(buf)

        return away_from_info(sid, ask(5), ask(25))  # 5 = WTSUserName, 25 = WTSSessionInfoEx
    except Exception:
        return False
