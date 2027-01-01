"""Teste de fumaça da interface: abre as janelas de verdade (precisa de display; use xvfb-run) e clica nos botões.

    xvfb-run -a -s "-screen 0 1280x900x24" python tests/smoke_gui.py [pasta_para_capturas]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import FakeGitHub, make_root  # noqa: E402
from test_all import FakeAI, FakeOps, game  # noqa: E402
from test_remote import FakeSite  # noqa: E402

from portao import __version__, blocklist, theme, ui, updater  # noqa: E402
from portao.client import ApiClient  # noqa: E402
from portao.core import Store  # noqa: E402
from portao.guard import Guard, make_server  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
GAMES = []


def fetch(url):
    if url.endswith("/games/archives"):
        return {"archives": ["https://x/2026/12"]}
    if url.endswith("/player/kid"):
        return {"username": "kid"}
    return {"games": GAMES}


def pump(root, cond=lambda: False, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def shot(root, name):
    if not SHOTS:
        return
    root.update()
    time.sleep(0.15)
    root.update()
    subprocess.run(["import", "-window", "root", os.path.join(SHOTS, name + ".png")], check=False)


def check(cond, msg):
    print(("OK   " if cond else "FALHOU ") + msg)
    if not cond:
        check.failed += 1


check.failed = 0

DAMAS = []


def damas_game(gid, end):
    return {"id": gid, "variant": "brazilian", "rated": True, "status": "mate", "winner": "white", "lastMoveAt": int(end * 1000),
            "players": {"white": {"user": {"id": "kid", "name": "kid"}}, "black": {"user": {"id": "rival", "name": "rival"}}},
            "moves": " ".join(["32-28"] * 40)}


def fetch_damas(url):
    if "/api/games/" not in url:
        return json.dumps({"username": "kid"})
    return "".join(json.dumps(g) + "\n" for g in DAMAS)


def main():
    d = tempfile.mkdtemp()
    os.environ["PORTAO_UI_PREFS"] = os.path.join(d, "ui_prefs.json")  # o teste nunca mexe na preferência de verdade
    store = Store(d)
    store.set_password("senha-forte")
    store.update_config({
        "chess": {"username": "kid", "minutes_per_win": 45},
        "summary": {"min_words": 12, "unlock_minutes": 30},
        "blocked_domains": ["youtube.com", "tiktok.com"], "blocked_processes": ["discord.exe", "steam.exe"],
        "ai": {"api_key": "x"},
    })
    ops = FakeOps()
    gh = FakeGitHub()
    fake_root = make_root(__version__, "1.0.0")
    os.environ["PORTAO_ROOT"] = fake_root
    restarted = threading.Event()
    guard = Guard(store, fetch=fetch, damas=fetch_damas, ai=FakeAI(), ops=ops, get=gh.get, restart=restarted.set)
    server = make_server(guard, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api = ApiClient(server.server_address[1])

    root = tk.Tk()
    root.geometry("+0+0")
    app = ui.App(root, api)

    check(pump(root, lambda: bool(app.st)), "interface recebeu o estado do serviço")
    check("bloqueado" in app.head.cget("text"), f"cabeçalho: {app.head.cget('text')!r}")
    check(len(app.nb.tabs()) == 2, "duas abas (xadrez e resumo)")
    check(not app.btn_pause.winfo_ismapped(), "sem tempo, sem botão de pausar")
    check("não venceu? Soma 10 minutos (até 30 por dia)" in app.chess_info.cget("text"), "explica o tempo por partida jogada")
    shot(root, "1_bloqueado_xadrez")

    # --- xadrez: 1 vitória não basta, 2 liberam
    now = time.time()
    GAMES[:] = [game("g1", now - 300)]
    app.btn_check.invoke()
    check(pump(root, lambda: "+45 min" in app.chess_res.cget("text")), f"1 vitória soma 45 min: {app.chess_res.cget('text')!r}")
    shot(root, "2_xadrez_vitoria")
    guard.chess_last = 0
    GAMES[:] = [game("g1", now - 300), game("g2", now - 200)]
    app.btn_check.invoke()
    check(pump(root, lambda: "Liberado" in app.head.cget("text")), f"liberado: {app.head.cget('text')!r}")
    shot(root, "3_liberado")

    # --- pausar e retomar
    asked = []
    pause_answer = [False]
    real_ask = ui.messagebox.askyesno
    ui.messagebox.askyesno = lambda *a, **k: asked.append(a[0]) or pause_answer[0]
    check(app.btn_pause.winfo_ismapped() and app.btn_pause.cget("text") == "Pausar", "com tempo, aparece o botão Pausar")
    app.btn_pause.invoke()
    root.update()
    check(len(asked) == 1 and not store.state["paused"], "dizendo não na confirmação: não pausa")
    pause_answer[0] = True
    app.btn_pause.invoke()
    check(pump(root, lambda: "Pausado" in app.head.cget("text")), f"pausado: {app.head.cget('text')!r}")
    check(app.btn_pause.cget("text") == "Retomar" and ops.hosts == ["youtube.com", "tiktok.com"], "pausado liga o bloqueio na hora")
    frozen = app.head.cget("text")
    pump(root, lambda: False, 2.2)
    check(app.head.cget("text") == frozen, "pausado: o contador não anda")
    shot(root, "3b_pausado")
    app.btn_pause.invoke()
    check(pump(root, lambda: "Liberado" in app.head.cget("text")), f"retomado: {app.head.cget('text')!r}")
    check(ops.hosts == [], "retomar solta o bloqueio na hora")
    ui.messagebox.askyesno = real_ask

    # --- damas: a aba aparece quando o responsável liga o desafio
    store.relock("teste")
    store.update_config({"draughts": {"enabled": True, "username": "kid", "minutes_per_win": 20}})
    check(pump(root, lambda: len(app.nb.tabs()) == 3), "três abas com damas ligado")
    app.nb.select(app.tab_draughts)
    DAMAS[:] = [damas_game("d1", time.time() - 100)]
    app.btn_check_d.invoke()
    check(pump(root, lambda: "+20 min" in app.draughts_res.cget("text")), f"vitória em damas soma: {app.draughts_res.cget('text')!r}")
    check(pump(root, lambda: "Liberado" in app.head.cget("text")), "libera o uso")
    shot(root, "3c_damas")
    store.relock("teste")
    pump(root, lambda: "bloqueado" in app.head.cget("text"), 4)
    shot(root, "3d_damas_bloqueado")

    # --- resumo: bloqueio de colar, perguntas de acompanhamento, aprovação
    store.relock("teste")
    pump(root, lambda: "bloqueado" in app.head.cget("text"), 4)
    app.nb.select(app.tab_summary)
    root.clipboard_clear()
    root.clipboard_append("texto colado de outro lugar")
    app.text.focus_force()
    app.text.event_generate("<<Paste>>")
    root.update()
    check(app.text.get("1.0", "end").strip() == "", "colar (Ctrl+V) bloqueado no resumo")
    app.title_e.insert(0, "Dom Casmurro")
    app.text.insert("1.0", "Bentinho conhece Capitu na infância e depois desconfia que ela o traiu com Escobar, seu melhor amigo, até o fim da história")
    app.count_words()
    check("palavras" in app.words.cget("text"), f"contador: {app.words.cget('text')!r}")
    shot(root, "4_resumo_preenchido")
    app.btn_send.invoke()
    check(pump(root, lambda: len(app.qa_boxes) == 2), "IA devolveu 2 perguntas de acompanhamento")
    check(str(app.text.cget("state")) == "disabled", "resumo trava enquanto responde")
    shot(root, "5_perguntas")
    guard.ai_calls = []
    for b in app.qa_boxes:
        b.insert("1.0", "isso está certo, pelo que eu lembro")
    app.btn_ans.invoke()
    check(pump(root, lambda: "Liberado" in app.head.cget("text")), f"resumo aprovado libera: {app.head.cget('text')!r}")
    check(str(app.text.cget("state")) == "normal" and app.text.get("1.0", "end").strip() == "", "formulário limpo depois de aprovar")

    # --- responsável
    store.relock("teste")
    real = ui.ask_password
    ui.ask_password = lambda *a, **k: "senha-forte"
    app.open_admin()
    check(pump(root, lambda: app.admin is not None), "painel do responsável abriu com a senha certa")
    a = app.admin
    a.v["chess.minutes_per_win"].set("25")
    a.v["chess.username"].set("outro_nome")
    a.doms.insert("end", "\nhttps://www.twitch.tv/x\nlixo")
    a.procs.insert("end", "\nexplorer.exe\nroblox")
    warned = []
    ui.messagebox.showwarning = lambda title, msg, **k: warned.append(msg)
    a.nb.select(0)
    shot(root, "6_admin_geral")
    a.nb.select(1)
    shot(root, "7_admin_xadrez")
    a.nb.select(2)
    pump(root, lambda: False, 0.3)
    shot(root, "7b_admin_damas")
    a.test_draughts()
    check(pump(root, lambda: "Conta encontrada" in a.status.cget("text")), f"testar conta do Lidraughts: {a.status.cget('text')!r}")
    a.v["draughts.minutes_per_win"].set("35")
    a.v["draughts.minutes_per_game"].set("7")
    a.v["chess.played_min_moves"].set("18")
    a.v["max_played_minutes_per_day"].set("25")
    a.v["dv.russian"].set(True)
    a.save()
    check(pump(root, lambda: store.config["chess"]["minutes_per_win"] == 25), "salvar no painel altera a configuração")
    check(store.config["chess"]["username"] == "outro_nome", "usuário do Chess.com salvo")
    d_cfg = store.config["draughts"]
    check(d_cfg["minutes_per_game"] == 7 and store.config["chess"]["played_min_moves"] == 18 and store.config["max_played_minutes_per_day"] == 25, "tempo por partida jogada salvo pelo painel")
    check(d_cfg["minutes_per_win"] == 35 and d_cfg["variants"] == ["brazilian", "standard", "russian"] and d_cfg["enabled"], f"damas salvo pelo painel: {d_cfg}")
    check("twitch.tv" in store.config["blocked_domains"] and "lixo" not in store.config["blocked_domains"], "sites limpos")
    check("explorer.exe" not in store.config["blocked_processes"] and "roblox" in store.config["blocked_processes"], "programa do sistema recusado")
    check(pump(root, lambda: bool(warned)), "avisos mostrados ao responsável")
    a.nb.select(5)
    shot(root, "8_admin_bloqueios")

    # --- lista de bloqueio do GitHub, idade e limite diário (campos novos do painel)
    gh.files[blocklist.raw_url("dono/portao")] = b"[programas]\nsteam.exe\n[sites]\nroblox.com\nyoutube.com\nchess.com\n"
    a.v["update.repo"].set("dono/portao")
    a.v["summary.age"].set("8")
    a.v["ai.max_per_day"].set("12")
    a.save(then=a.blocklist_refresh)
    check(pump(root, lambda: "roblox.com" in a.bl_lbl.cget("text"), 10), f"lista do GitHub aparece no painel: {a.bl_lbl.cget('text')!r}")
    check("ignorada" in a.bl_lbl.cget("text"), "linhas ignoradas (chess.com) são avisadas")
    check(store.config["summary"]["age"] == 8 and store.config["ai"]["max_per_day"] == 12, "idade e limite diário salvos pelo painel")
    procs, doms = guard.effective_blocks()
    check("steam.exe" in procs and "roblox.com" in doms and "chess.com" not in doms, "lista do GitHub soma à do painel, sem sites protegidos")
    opened = []
    ui.webbrowser.open = lambda u: opened.append(u)
    a.blocklist_open()
    check(opened == ["https://github.com/dono/portao/edit/main/bloqueios.txt"], f"botão abre o arquivo para editar: {opened}")
    shot(root, "17_admin_bloqueios_github")
    a.nb.select(3)
    shot(root, "18_admin_resumo")
    a.nb.select(4)
    shot(root, "19_admin_ia")
    a.nb.select(5)

    # --- tema: claro -> escuro (janelas abertas também mudam) e a escolha é lembrada
    check(app.btn_theme.cget("text") == "Tema: automático" and theme.P.name == "light", "começa no automático (claro neste sistema)")
    app.btn_theme.invoke()
    check(app.theme_mode == "light" and app.btn_theme.cget("text") == "Tema: claro", "1º clique: claro")
    app.btn_theme.invoke()
    root.update()
    D = theme.DARK
    check(app.theme_mode == "dark" and theme.P.name == "dark" and app.btn_theme.cget("text") == "Tema: escuro", "2º clique: escuro")
    check(root.cget("bg") == D["bg"] and a.top.cget("bg") == D["bg"] and app.mini.cget("bg") == D["bg"], "janelas (principal, painel, contador) trocam de fundo")
    check(app.text.cget("bg") == D["field"] and a.procs.cget("bg") == D["field"] and a.notes.cget("bg") == D["field"], "campos de texto trocam de cor")
    check(str(app.head.cget("foreground")) == D["red"], f"título vermelho vira o vermelho do tema escuro: {app.head.cget('foreground')}")
    check(str(a.bl_lbl.cget("foreground")) == D["fg"] and str(app.words.cget("foreground")) in (D["muted"], D["green"]), "textos com cor própria acompanham")
    st = ui.ttk.Style(root)
    check(st.lookup("TButton", "background") == D["btn"] and st.lookup("Primary.TButton", "background") == D["accent"], "estilos dos botões")
    check(st.lookup("Card.TFrame", "background") == D["card"] and st.lookup("Treeview", "fieldbackground") == D["field"], "cartões e tabela")
    check(theme.load_mode() == "dark", "escolha salva para a próxima abertura")
    shot(root, "20_escuro_admin_bloqueios")
    a.nb.select(3)
    shot(root, "21_escuro_admin_resumo")
    # --- acesso remoto (site de mentira)
    site = FakeSite()
    guard.link.send = site
    a.nb.select(6)
    pump(root, lambda: "Desligado" in a.remote_lbl.cget("text"), 3)
    check("Desligado" in a.remote_lbl.cget("text") and str(a.btn_unpair.cget("state")) == "disabled", "aba Remoto começa desligada")
    a.r_url.set("portao.exemplo.workers.dev")
    a.r_code.set("codigo-1234")
    a.r_pw.set("senha-do-site-boa")
    a.r_pw2.set("outra-senha-qualquer")
    a.remote_pair()
    check("diferentes" in a.status.cget("text") and not site.calls, "senhas diferentes não conectam")
    a.r_pw2.set("senha-do-site-boa")
    a.remote_pair()
    check(pump(root, lambda: "Ligado" in a.remote_lbl.cget("text"), 10), f"conectado pelo painel: {a.remote_lbl.cget('text')!r}")
    check(a.r_pw.get() == "" and a.r_code.get() == "" and str(a.btn_unpair.cget("state")) == "normal", "campos limpos e botão Desconectar ativo")
    guard.link.sync()
    a.load_remote()
    check(pump(root, lambda: "Último contato" in a.remote_lbl.cget("text"), 5), "mostra o último contato")
    shot(root, "22b_escuro_admin_remoto")
    ui.messagebox.askyesno = lambda *x, **k: True
    a.remote_unpair()
    check(pump(root, lambda: "Desligado" in a.remote_lbl.cget("text"), 5), "desconectado pelo painel")

    a.nb.select(7)
    pump(root, lambda: bool(a.tree.get_children()), 3)
    shot(root, "22_escuro_admin_historico")
    a.nb.select(8)
    shot(root, "23_escuro_admin_resumos")
    a.nb.select(5)
    a.nb.select(7)
    pump(root, lambda: bool(a.tree.get_children()), 3)
    check(bool(a.tree.get_children()), "histórico preenchido")
    shot(root, "9_admin_historico")
    a.nb.select(8)
    pump(root, lambda: a.sum_list.size() > 0, 3)
    check(a.sum_list.size() == 1, "resumo aprovado aparece para o responsável ler")
    a.sum_list.selection_set(0)
    a.show_summary(None)
    check("Dom Casmurro" in a.sum_view.get("1.0", "end"), "texto do resumo e perguntas visíveis")
    shot(root, "10_admin_resumos")
    a.grant_min.set("15")
    a.grant()
    check(pump(root, lambda: not store.locked()), "botão 'liberar por N min' funciona")

    # --- aba Atualização: avisar, instalar só com confirmação, voltar
    a.nb.select(9)
    shot(root, "24_escuro_admin_atualizacao")
    check(pump(root, lambda: "Versão instalada" in a.ver_lbl.cget("text")), f"versão instalada: {a.ver_lbl.cget('text')!r}")
    check("1.0.0" in a.prev_lbl.cget("text"), f"versão anterior: {a.prev_lbl.cget('text')!r}")
    check(str(a.btn_install.cget("state")) == "disabled" and str(a.btn_back.cget("state")) == "normal", "sem atualização: instalar desligado, voltar ligado")
    shot(root, "14_admin_atualizacao_vazia")
    gh.publish("9.9.9", notes="Corrige a tela X.\n- melhora Y")
    a.v["update.repo"].set("dono/portao")
    a.save(then=a.update_check)
    check(pump(root, lambda: "Atualização disponível" in a.upd_banner.cget("text")), f"aviso no painel: {a.upd_banner.cget('text')!r}")
    check("Corrige a tela X" in a.notes.get("1.0", "end"), "notas da versão aparecem")
    check(str(a.btn_install.cget("state")) == "normal", "instalar liga quando há atualização")
    shot(root, "15_admin_atualizacao_disponivel")
    check(pump(root, lambda: "9.9.9" in app.upd_lbl.cget("text"), 10), f"aviso no rodapé da janela principal: {app.upd_lbl.cget('text')!r}")
    answers = []
    answer = [False]
    ui.messagebox.askyesno = lambda *args, **k: answers.append(args[1]) or answer[0]
    a.btn_install.invoke()
    root.update()
    check(len(answers) == 1 and "9.9.9" in answers[0] and "automaticamente" in answers[0], "pede confirmação antes de instalar")
    check(updater.read_pointer("current", fake_root) == __version__ and not restarted.is_set(), "dizendo não: nada muda")
    answer[0] = True
    a.btn_install.invoke()
    check(pump(root, lambda: restarted.is_set(), 15), "dizendo sim: instala e o serviço pede reinício")
    check(updater.read_pointer("current", fake_root) == "9.9.9" and updater.read_pointer("previous", fake_root) == __version__, "ponteiros trocados (a anterior fica guardada)")
    check(any(h["kind"] == "update" and h["ok"] for h in store.state["history"]), "instalação registrada no histórico")
    pump(root, lambda: str(a.btn_back.cget("state")) == "normal", 3)
    restarted.clear()
    a.btn_back.invoke()
    check(pump(root, lambda: restarted.is_set(), 10), "botão de voltar de versão funciona")
    check(updater.read_pointer("current", fake_root) == __version__, "voltou para a versão anterior")
    shot(root, "16_admin_atualizacao_depois")
    a.close()
    check(app.admin is None and app.pw is None, "painel fecha e esquece a senha")
    ui.ask_password = real

    # --- bloqueio de um programa mostra aviso (modo programas)
    store.relock("teste")
    pump(root, lambda: "bloqueado" in app.head.cget("text"), 4)
    guard.tick()
    pump(root, lambda: "Bloqueado:" in app.sub.cget("text"), 6)
    check("Bloqueado:" in app.sub.cget("text"), f"aviso de programa bloqueado: {app.sub.cget('text')!r}")
    shot(root, "11_programa_bloqueado")

    # --- modo tela cheia
    store.update_config({"mode": "screen", "play_window_minutes": 30, "play_windows_per_day": 2})
    store.state["play_starts"] = []
    check(pump(root, lambda: app.full), "modo tela cheia: janela vira tela cheia e fica no topo")
    check(app.outer.place_info().get("anchor") == "center", "conteúdo centralizado em tela cheia")
    check("Ir jogar" in app.btn_play.cget("text"), f"botão de jogar: {app.btn_play.cget('text')!r}")
    shot(root, "12_tela_cheia")
    import webbrowser
    webbrowser.open = lambda *a, **k: None
    app.btn_play.invoke()
    check(pump(root, lambda: not app.full and app.mini_visible), "janela de jogo: tela cheia some, aparece o contador")
    check("Jogar" in app.mini_lbl.cget("text"), f"contador: {app.mini_lbl.cget('text')!r}")
    check(root.state() == "withdrawn", "janela principal escondida durante o jogo")
    shot(root, "13_janela_de_jogo")
    store.grant(10, "teste")
    check(pump(root, lambda: "Liberado" in app.mini_lbl.cget("text")), "liberado: contador mostra o tempo restante")
    store.relock("teste")
    check(pump(root, lambda: app.full), "acabou o tempo: tela cheia volta")
    check(app.sum_res.cget("text") == "" and app.chess_res.cget("text") == "", "mensagens antigas somem quando bloqueia de novo")

    # --- janela reabre sozinha quando o serviço sobe numa versão diferente
    reopened = []
    app.restart_self = lambda launcher: reopened.append(launcher)
    os.environ["PORTAO_UI_LAUNCHER"] = "/x/portao_ui.pyw"
    os.environ["PORTAO_UI_VERSION"] = "1.0.0"
    app.check_version({"version": "9.9.9"})
    pump(root, lambda: bool(reopened), 2.5)
    check(not reopened and not app.restarting, "aberta numa versão fixa (volta automática): não reabre")
    del os.environ["PORTAO_UI_VERSION"]
    app.check_version({"version": __version__})
    pump(root, lambda: bool(reopened), 2.5)
    check(not reopened, "mesma versão do serviço: não reabre")
    app.check_version({"version": "9.9.9"})
    check(pump(root, lambda: bool(reopened), 5) and reopened == ["/x/portao_ui.pyw"], "versão do serviço diferente: reabre pelo lançador")
    app.check_version({"version": "9.9.9"})
    pump(root, lambda: False, 2.0)
    check(len(reopened) == 1, "não reabre duas vezes seguidas")

    # --- tema automático segue o Windows (simulado)
    theme.windows_prefers_dark = lambda: True
    app.theme_mode = "auto"
    app.apply_theme()
    check(theme.P.name == "dark" and root.cget("bg") == theme.DARK["bg"], "automático: Windows escuro -> escuro")
    theme.windows_prefers_dark = lambda: False
    app.poll()
    root.update()
    check(theme.P.name == "light" and root.cget("bg") == theme.LIGHT["bg"] and str(app.text.cget("bg")) == theme.LIGHT["field"], "automático: Windows voltou ao claro -> claro")
    check(str(app.head.cget("foreground")) in (theme.LIGHT["red"], theme.LIGHT["green"], theme.LIGHT["blue"]), "cor do título volta ao claro")
    shot(root, "25_claro_depois_do_escuro")

    server.shutdown()
    server.server_close()
    root.destroy()
    shutil.rmtree(d)
    shutil.rmtree(fake_root, ignore_errors=True)
    print("\nFALHAS:", check.failed)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
