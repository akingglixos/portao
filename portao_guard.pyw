"""Supervisor do serviço do Portão (é ele que a tarefa agendada executa).

Escolhe a versão ativa em current.txt, roda o serviço dela e o reinicia quando ele pede (depois de
atualizar ou voltar de versão). Se a versão ativa não conseguir ficar de pé (cai logo ao iniciar,
duas vezes seguidas), volta sozinho para a anterior.
Só usa a biblioteca padrão e quase nunca muda: é a rede de segurança das atualizações.
"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
RESTART, PORT_BUSY = 75, 3  # mesmos códigos de portao/guard.py
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SLEEP = float(os.environ.get("PORTAO_SUP_SLEEP", "5"))
BUSY_SLEEP = float(os.environ.get("PORTAO_SUP_BUSY_SLEEP", "30"))
EARLY = float(os.environ.get("PORTAO_SUP_EARLY", "120"))  # cair antes disso conta como "não conseguiu subir"
VER = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")


def data_dir():
    d = os.environ.get("PORTAO_DIR")
    if not d:
        d = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Portao") if os.name == "nt" else os.path.join(os.path.expanduser("~"), ".portao")
    os.makedirs(d, exist_ok=True)
    return d


def log(msg):
    try:
        path = os.path.join(data_dir(), "supervisor.log")
        if os.path.exists(path) and os.path.getsize(path) > 200_000:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def ptr(name):
    try:
        with open(os.path.join(ROOT, name + ".txt"), encoding="ascii", errors="ignore") as f:
            v = f.read().strip()
        return v if VER.match(v) else ""
    except OSError:
        return ""


def write_ptr(name, value):
    path = os.path.join(ROOT, name + ".txt")
    with open(path + ".tmp", "w", encoding="ascii") as f:
        f.write(value + "\n")
    os.replace(path + ".tmp", path)


def valid(v):
    return bool(v) and os.path.isfile(os.path.join(ROOT, "versions", v, "portao", "__init__.py"))


def pick():
    cur, prev = ptr("current"), ptr("previous")
    if valid(cur):
        return cur
    if valid(prev):
        log(f"versão ativa {cur or '?'} ausente; usando a anterior {prev}")
        write_ptr("current", prev)
        return prev
    return None


def main():
    crashes = 0
    while True:
        try:
            ver = pick()
            if not ver:
                log("nenhuma versão instalada")
                time.sleep(60)
                continue
            vdir = os.path.join(ROOT, "versions", ver)
            env = dict(os.environ, PORTAO_ROOT=ROOT, PYTHONPATH=vdir)
            t0 = time.time()
            with open(os.path.join(data_dir(), "guard.err"), "ab") as err:
                try:
                    p = subprocess.Popen([sys.executable, "-m", "portao", "guard"], cwd=vdir, env=env, stdin=subprocess.DEVNULL,
                                         stdout=err, stderr=err, creationflags=NOWIN)
                    code = p.wait()
                except OSError as e:
                    log(f"não consegui iniciar a versão {ver}: {e}")
                    code = 1
            lived = time.time() - t0
            if code == RESTART:
                crashes = 0
                log(f"reinício pedido pela versão {ver}")
                continue
            if code == PORT_BUSY:
                log(f"porta ocupada (versão {ver}); esperando")
                time.sleep(BUSY_SLEEP)
                continue
            crashes = crashes + 1 if lived < EARLY else 0
            log(f"serviço {ver} terminou (código {code}) após {int(lived)} s")
            if crashes >= 2:
                prev = ptr("previous")
                if valid(prev) and prev != ver:
                    write_ptr("previous", ver)
                    write_ptr("current", prev)
                    log(f"VOLTANDO da versão {ver} para a {prev}: a nova não conseguiu iniciar")
                crashes = 0
            time.sleep(SLEEP)
        except Exception as e:  # o supervisor nunca pode morrer
            log(f"erro no supervisor: {e!r}")
            time.sleep(SLEEP)


main()
