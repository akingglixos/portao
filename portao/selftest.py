"""Autoteste: roda antes de uma versão nova ser ativada (e pode ser rodado à mão: python -m portao selftest).

Confere sintaxe, imports, versão e o funcionamento básico das peças, tudo em pasta temporária:
não mexe na configuração, no hosts nem em nenhum programa de verdade.
"""
import importlib
import os
import sys
import tempfile
import threading
import traceback


def run(expected_version=None):
    problems = []

    def step(name, fn):
        try:
            fn()
        except Exception:
            problems.append(f"[{name}]\n{traceback.format_exc(limit=4)}")

    pkg = os.path.dirname(os.path.abspath(__file__))

    def syntax():
        for f in sorted(os.listdir(pkg)):
            if f.endswith(".py"):
                with open(os.path.join(pkg, f), encoding="utf-8") as fh:
                    compile(fh.read(), f, "exec")

    def imports():
        for m in ("core", "chess_check", "draughts_check", "ai_check", "osops", "client", "updater", "blocklist", "theme", "remote", "guard"):
            importlib.import_module("portao." + m)
        try:
            import tkinter  # noqa: F401
        except ImportError:
            return  # sem tkinter nesta máquina: a sintaxe do ui.py já foi conferida acima
        importlib.import_module("portao.ui")

    def version():
        from . import __version__

        if expected_version and __version__ != expected_version:
            raise AssertionError(f"versão do pacote é {__version__}, esperado {expected_version}")

    def functional():
        from . import ai_check, blocklist, chess_check, osops, theme
        from .client import ApiClient
        from .core import Store
        from .guard import Guard, make_server

        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            s.set_password("senha-de-teste")
            assert s.check_password("senha-de-teste") and not s.check_password("outra")
            assert s.update_config({"chess": {"minutes_per_win": 2}, "blocked_domains": ["exemplo.com"]}) == []
            s.grant(5, "selftest")
            assert not s.locked()
            s.set_paused(True)
            assert s.locked() and s.remaining() == 300
            s.set_paused(False)
            hosts = os.path.join(d, "hosts")
            assert osops.apply_hosts(["exemplo.com"], hosts) and osops.apply_hosts([], hosts)
            assert chess_check.count_moves("[a \"b\"]\n\n1. e4 e5 2. Nf3 1-0") == 2
            assert ai_check.parse_json('x {"a": 1} y')["a"] == 1
            assert "criança de 10 anos" in ai_check.system_prompt(10) and not ai_check.screen_text("o menino achou um dragão e cuidou dele até ficar grande")
            assert ai_check.screen_text("asdf " * 30) and ai_check.screen_text("veja https://exemplo.com")
            lst = blocklist.parse("[programas]\nsteam.exe\n[sites]\nroblox.com\nchess.com\n")
            assert lst["programs"] == ["steam.exe"] and lst["sites"] == ["roblox.com"] and len(lst["ignored"]) == 1, lst
            assert set(theme.LIGHT) == set(theme.DARK) and theme.resolve("dark") == "dark"
            g = Guard(s, ops=_NoOps())
            assert g.status()["ok"]
            server = make_server(g, 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                st = ApiClient(server.server_address[1]).status()
                assert st.get("ok") and st["version"], st
            finally:
                server.shutdown()
                server.server_close()

    step("sintaxe", syntax)
    step("imports", imports)
    step("versão", version)
    step("funcionamento", functional)
    if problems:
        print("AUTOTESTE FALHOU\n" + "\n".join(problems))
        return 1
    print("AUTOTESTE OK")
    return 0


class _NoOps:
    """Não faz nada no sistema (o autoteste nunca deve encerrar programas nem editar o hosts de verdade)."""

    def kill_blocked(self, names):
        return []

    def apply_hosts(self, domains, path=None):
        return False

    def flush_dns(self):
        pass

    def disconnect_active_session(self):
        return False

    def session_away(self):
        return False


if __name__ == "__main__":
    sys.exit(run())
