"""Uso:  python -m portao guard | ui | set-password | status | selftest"""
import argparse
import getpass
import json
import sys


def main(argv=None):
    p = argparse.ArgumentParser(prog="portao", description="Portão: libera o PC só depois de um desafio.")
    p.add_argument("cmd", choices=["guard", "ui", "set-password", "status", "selftest"])
    p.add_argument("--port", type=int, default=None)
    a = p.parse_args(argv)

    if a.cmd == "guard":
        from .guard import run

        run(a.port)
    elif a.cmd == "ui":
        from .ui import run

        run(a.port)
    elif a.cmd == "set-password":
        from .core import Store

        pw = getpass.getpass("Nova senha do responsável (mín. 6 caracteres): ")
        if len(pw) < 6:
            sys.exit("Senha curta demais.")
        if pw != getpass.getpass("Repita a senha: "):
            sys.exit("As senhas não conferem.")
        Store().set_password(pw)
        print("Senha definida.")
    elif a.cmd == "selftest":
        from .selftest import run

        sys.exit(run())
    elif a.cmd == "status":
        from .client import ApiClient

        print(json.dumps(ApiClient(a.port).status(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
