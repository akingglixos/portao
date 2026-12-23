"""Abre a interface do Portão na versão ativa (current.txt), sem janela de console.

Se a versão ativa falhar logo ao abrir, tenta a anterior. Só usa a biblioteca padrão e quase nunca muda.
"""
import os
import re
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
VER = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")


def ptr(name):
    try:
        with open(os.path.join(ROOT, name + ".txt"), encoding="ascii", errors="ignore") as f:
            v = f.read().strip()
        return v if VER.match(v) else ""
    except OSError:
        return ""


def valid(v):
    return bool(v) and os.path.isfile(os.path.join(ROOT, "versions", v, "portao", "__init__.py"))


def log(msg):
    try:
        with open(os.path.join(os.path.expanduser("~"), ".portao_ui.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def main():
    forced = os.environ.get("PORTAO_UI_VERSION", "")  # definido quando este processo é a "volta automática"
    cur, prev = ptr("current"), ptr("previous")
    ver = forced if valid(forced) and VER.match(forced) else (cur if valid(cur) else prev)
    if not valid(ver):
        log("nenhuma versão instalada")
        return
    sys.path.insert(0, os.path.join(ROOT, "versions", ver))
    os.environ["PORTAO_ROOT"] = ROOT
    os.environ["PORTAO_UI_LAUNCHER"] = os.path.abspath(__file__)
    t0 = time.time()
    try:
        from portao.__main__ import main as run

        run(["ui"])
    except Exception:
        log(f"a interface da versão {ver} falhou:\n{traceback.format_exc()}")
        if not forced and time.time() - t0 < 60 and valid(prev) and prev != ver:
            log(f"tentando a versão anterior {prev}")
            subprocess.Popen([sys.executable, os.path.abspath(__file__)], env=dict(os.environ, PORTAO_UI_VERSION=prev), cwd=ROOT)


main()
