"""Interface do Portão (tkinter): tela de desafio para quem usa o PC e painel do responsável.

A interface não guarda nada importante: ela só mostra o estado e envia pedidos ao serviço.
Mesmo que alguém altere ou feche esta janela, quem decide se o PC está liberado é o serviço.
"""
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from tkinter import messagebox, ttk

from . import __version__, theme
from .client import PORT, ApiClient
from .draughts_check import VARIANTS
from .theme import P

KIND_LABELS = {"Livro": "livro", "Filme": "filme", "Série": "série"}
CHESS_URL = "https://www.chess.com/play/online"
DAMAS_URL = "https://lidraughts.org/"
FONTS = {}


def ui_log(msg):
    try:
        import os
        import traceback

        with open(os.path.join(os.path.expanduser("~"), ".portao_ui.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n" + traceback.format_exc() + "\n")
    except Exception:
        pass


def fmt(sec):
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


LOG_NAMES = {"unlock": "Tempo", "lock": "Bloqueio", "pausa": "Pausa", "resumo": "Resumo", "config": "Opções", "update": "Atualização",
             "lista": "Lista", "jogo": "Jogo", "xadrez": "Xadrez", "damas": "Damas", "acesso": "Painel", "bloqueio": "Programa",
             "sistema": "PC"}


def fmt_ts(ts):
    return time.strftime("%d/%m %H:%M", time.localtime(ts))


def setup_style(root):
    st = ttk.Style(root)
    if "clam" in st.theme_names():
        st.theme_use("clam")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(size=11)
        except tk.TclError:
            pass
    base = tkfont.nametofont("TkDefaultFont")
    for name, size in (("bold", 11), ("mid", 12), ("h1", 26)):
        FONTS[name] = base.copy()
        FONTS[name].configure(size=size, weight="bold")
    apply_style(root)


def apply_style(root):
    """(Re)configura todos os estilos com as cores atuais de P. Chamada na abertura e a cada troca de tema."""
    root.configure(bg=P.bg)
    st = ttk.Style(root)
    c = P
    st.configure(".", background=c.bg, foreground=c.fg, bordercolor=c.edge, darkcolor=c.dark, lightcolor=c.light,
                 troughcolor=c.trough, selectbackground=c.sel, selectforeground=c.fg, insertcolor=c.fg)
    st.map(".", background=[("disabled", c.bg), ("active", c.bg)], foreground=[("disabled", c.dis)],
           selectbackground=[("!focus", c.sel)], selectforeground=[("!focus", c.fg)])
    st.configure("TNotebook", background=c.bg, borderwidth=0)
    st.configure("TNotebook.Tab", padding=(18, 8), background=c.tab_off, foreground=c.fg, lightcolor=c.light, bordercolor=c.edge)
    st.configure("Admin.TNotebook.Tab", padding=(9, 7))  # o painel tem muitas abas: precisam caber todas
    st.map("TNotebook.Tab", background=[("selected", c.card)], foreground=[("selected", c.blue)], lightcolor=[("selected", c.card)])
    st.configure("TButton", padding=(14, 7), background=c.btn, foreground=c.fg)
    st.map("TButton", background=[("disabled", c.btn_off), ("pressed", c.btn_press), ("active", c.btn_hover)],
           foreground=[("disabled", c.dis)], lightcolor=[("pressed", c.btn_press)], darkcolor=[("pressed", c.btn_press)])
    st.configure("Primary.TButton", background=c.accent, foreground=c.accent_fg, padding=(18, 9), font=FONTS["bold"])
    st.map("Primary.TButton", background=[("disabled", c.accent_off), ("pressed", c.accent_hover), ("active", c.accent_hover)],
           foreground=[("disabled", c.accent_fg)], lightcolor=[("pressed", c.accent_hover)], darkcolor=[("pressed", c.accent_hover)])
    st.configure("TLabel", background=c.bg, foreground=c.fg)
    st.configure("Muted.TLabel", foreground=c.muted)
    st.configure("Card.TFrame", background=c.card)
    st.configure("Card.TLabel", background=c.card, foreground=c.fg)
    for name, bg in (("TCheckbutton", c.bg), ("TRadiobutton", c.bg), ("Card.TCheckbutton", c.card)):
        st.configure(name, background=bg, foreground=c.fg, indicatorbackground=c.field, indicatorforeground=c.fg)
        st.map(name, background=[("active", bg)], foreground=[("disabled", c.dis)],
               indicatorbackground=[("disabled", c.btn_off), ("pressed", c.btn_press)], indicatorforeground=[("disabled", c.dis)])
    st.configure("TEntry", fieldbackground=c.field, foreground=c.fg, insertcolor=c.fg, bordercolor=c.edge)
    st.map("TEntry", fieldbackground=[("disabled", c.btn_off)], bordercolor=[("focus", c.blue)],
           lightcolor=[("focus", c.blue)], darkcolor=[("focus", c.blue)])
    st.configure("TCombobox", fieldbackground=c.field, foreground=c.fg, background=c.btn, arrowcolor=c.arrow, insertcolor=c.fg,
                 selectbackground=c.field, selectforeground=c.fg, bordercolor=c.edge)
    st.map("TCombobox", fieldbackground=[("disabled", c.btn_off), ("readonly", c.field)], foreground=[("readonly", c.fg), ("disabled", c.dis)],
           selectbackground=[("readonly", c.field)], selectforeground=[("readonly", c.fg)],
           background=[("active", c.btn_hover), ("pressed", c.btn_hover)], arrowcolor=[("disabled", c.dis)])
    st.configure("Treeview", background=c.field, fieldbackground=c.field, foreground=c.fg, bordercolor=c.edge)
    st.map("Treeview", background=[("selected", c.sel)], foreground=[("selected", c.fg)])
    st.configure("Treeview.Heading", background=c.head, foreground=c.fg, bordercolor=c.edge, lightcolor=c.head, darkcolor=c.head)
    st.map("Treeview.Heading", background=[("active", c.btn_hover)])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        st.configure(name, background=c.thumb, troughcolor=c.trough, arrowcolor=c.arrow, bordercolor=c.edge, lightcolor=c.thumb, darkcolor=c.thumb)
        st.map(name, background=[("active", c.btn_hover), ("pressed", c.btn_press)])
    st.configure("TSeparator", background=c.border)
    # lista que se abre no seletor (Combobox): é um widget comum do Tk, então vem pelo banco de opções
    root.option_add("*TCombobox*Listbox.background", c.field)
    root.option_add("*TCombobox*Listbox.foreground", c.fg)
    root.option_add("*TCombobox*Listbox.selectBackground", c.sel)
    root.option_add("*TCombobox*Listbox.selectForeground", c.fg)


def themed_text(master, **kw):
    w = tk.Text(master, relief="flat", highlightthickness=1, **kw)
    style_widget(w)
    return w


def themed_listbox(master, **kw):
    w = tk.Listbox(master, relief="flat", highlightthickness=1, **kw)
    style_widget(w)
    return w


def style_widget(w):
    """Cores de um widget comum do Tk (os do ttk são cobertos por apply_style)."""
    try:
        if isinstance(w, (tk.Text, tk.Listbox)):
            w.configure(bg=P.field, fg=P.fg, selectbackground=P.sel, selectforeground=P.fg,
                        highlightbackground=P.border, highlightcolor=P.blue)
            if isinstance(w, tk.Text):
                w.configure(insertbackground=P.fg, inactiveselectbackground=P.sel)
        elif isinstance(w, (tk.Tk, tk.Toplevel)):
            w.configure(bg=P.bg)
        elif isinstance(w, (ttk.Label, ttk.Checkbutton, ttk.Radiobutton)):
            cur = str(w.cget("foreground")) if w.winfo_class() == "TLabel" else ""
            name = P.tone_map().get(cur)
            if name:  # texto com cor própria (erro, ok, destaque): troca pela mesma cor no tema novo
                w.configure(foreground=getattr(P, name))
    except tk.TclError:
        pass


def retheme(root):
    """Aplica o tema atual a tudo que já está na tela, inclusive janelas abertas (painel, diálogos)."""
    apply_style(root)

    def walk(w):
        style_widget(w)
        if isinstance(w, ttk.Combobox):
            try:  # a lista suspensa já criada não relê o banco de opções
                pop = str(root.tk.call("ttk::combobox::PopdownWindow", str(w)))
                root.tk.call(pop + ".f.l", "configure", "-background", P.field, "-foreground", P.fg,
                             "-selectbackground", P.sel, "-selectforeground", P.fg)
            except tk.TclError:
                pass
        for ch in w.winfo_children():
            walk(ch)

    walk(root)


def block_paste(widget, allowed):
    """Impede colar texto (Ctrl+V, Shift+Insert, botão do meio, menu). É um desestímulo, não uma garantia."""
    def stop(_e):
        return "break" if not allowed() else None

    for seq in ("<<Paste>>", "<<PasteSelection>>", "<Control-v>", "<Control-V>", "<Shift-Insert>", "<Button-2>", "<Button-3>"):
        widget.bind(seq, stop)


class PasswordDialog(tk.Toplevel):
    def __init__(self, parent, title, prompt, confirm=False):
        super().__init__(parent)
        self.result = None
        self.title(title)
        self.configure(bg=P.bg)
        self.transient(parent)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        f = ttk.Frame(self, padding=20)
        f.pack()
        ttk.Label(f, text=prompt, wraplength=320).grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.e1 = ttk.Entry(f, show="*", width=34)
        self.e1.grid(row=1, column=0, pady=3)
        self.e2 = None
        if confirm:
            ttk.Label(f, text="Repita:").grid(row=2, column=0, sticky="w", pady=(8, 0))
            self.e2 = ttk.Entry(f, show="*", width=34)
            self.e2.grid(row=3, column=0, pady=3)
        self.msg = ttk.Label(f, text="", foreground=P.red)
        self.msg.grid(row=4, column=0, sticky="w")
        b = ttk.Frame(f)
        b.grid(row=5, column=0, sticky="e", pady=(10, 0))
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(b, text="OK", style="Primary.TButton", command=self.ok).pack(side="right")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + max(40, (parent.winfo_height() - self.winfo_height()) // 3)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.e1.focus_force()
        self.grab_set()

    def ok(self):
        v = self.e1.get()
        if self.e2 is not None:
            if len(v) < 6:
                return self.msg.configure(text="Use pelo menos 6 caracteres.")
            if v != self.e2.get():
                return self.msg.configure(text="As senhas não conferem.")
        self.result = v
        self.destroy()


def ask_password(parent, title, prompt, confirm=False):
    d = PasswordDialog(parent, title, prompt, confirm)
    parent.wait_window(d)
    return d.result


class App:
    def __init__(self, root, api):
        self.root, self.api = root, api
        self.q = queue.Queue()
        self.st, self.st_at = {}, time.monotonic()
        self.full = False
        self.modal = 0
        self.admin = None
        self.pw = None
        self.sid = None
        self.shown_tabs = None
        self.last_hits = None
        self.notice = ""
        self.manual_open = False
        self.was_locked = None
        self.restarting = False
        self.lock = None  # trava de instância única (a interface fecha antes de se reabrir)
        self.busy = set()
        self.theme_mode = theme.load_mode()
        theme.apply(self.theme_mode)
        setup_style(root)
        root.title("Portão")
        root.geometry("860x700")
        root.minsize(760, 620)
        self.build_main()
        self.build_mini()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.drain)
        root.after(0, self.poll)
        root.after(1000, self.every_second)

    # ------------------------------------------------------------ infra
    def bg(self, fn, cb):
        def run():
            try:
                res = fn()
            except Exception as e:  # nunca deixar a thread morrer calada
                res = {"ok": False, "message": f"Erro inesperado: {e}"}
            self.q.put((cb, res))

        threading.Thread(target=run, daemon=True).start()

    def drain(self):
        try:
            while True:
                try:
                    cb, res = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    cb(res)
                except Exception as e:  # um erro numa resposta não pode congelar a interface
                    ui_log(f"erro em callback: {e!r}")
        finally:
            self.root.after(100, self.drain)

    def poll(self):
        if self.theme_mode == "auto":
            self.apply_theme()  # acompanha o Windows se ele mudar de claro para escuro
        self.bg(lambda: self.api.status(ui=True), self.on_status)

    def apply_theme(self):
        if theme.apply(self.theme_mode):
            retheme(self.root)
        self.btn_theme.configure(text=f"Tema: {theme.LABELS[self.theme_mode]}")

    def cycle_theme(self):
        self.theme_mode = theme.next_mode(self.theme_mode)
        theme.save_mode(self.theme_mode)
        self.apply_theme()

    def on_status(self, st):
        try:
            if st.get("offline"):
                self.st = {}
                self.set_fullscreen(False)
                self.head.configure(text="Sem conexão com o serviço", foreground=P.red)
                self.sub.configure(text=st["message"])
                self.root.deiconify()
            else:
                self.st, self.st_at = st, time.monotonic()
                self.apply()
                self.check_version(st)
        except Exception as e:
            ui_log(f"erro ao aplicar estado: {e!r}")
        finally:
            self.root.after(2000, self.poll)

    def poll_soon(self):
        self.root.after(300, self.poll)

    # ------------------------------------------------------------ montagem
    def build_main(self):
        r = self.root
        outer = ttk.Frame(r, padding=(28, 22, 28, 12))
        outer.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.outer = outer
        top = ttk.Frame(outer)
        top.pack(fill="x")
        self.head = ttk.Label(top, text="Portão", font=FONTS["h1"], foreground=P.red)
        self.head.pack(side="left")
        self.btn_pause = ttk.Button(top, text="Pausar", style="Primary.TButton", command=self.toggle_pause)
        self.sub = ttk.Label(outer, text="", style="Muted.TLabel", wraplength=760, justify="left")
        self.sub.pack(anchor="w", pady=(2, 14))
        self.nb = ttk.Notebook(outer)
        self.nb.pack(fill="both", expand=True)
        self.build_chess_tab()
        self.build_draughts_tab()
        self.build_summary_tab()
        foot = ttk.Frame(outer)
        foot.pack(fill="x", pady=(10, 0))
        ttk.Label(foot, text=f"Portão {__version__}", style="Muted.TLabel").pack(side="left")
        self.upd_lbl = ttk.Label(foot, text="", foreground=P.blue)
        self.upd_lbl.pack(side="left", padx=14)
        ttk.Button(foot, text="Responsável", command=self.open_admin).pack(side="right")
        self.btn_theme = ttk.Button(foot, text=f"Tema: {theme.LABELS[self.theme_mode]}", command=self.cycle_theme)
        self.btn_theme.pack(side="right", padx=(0, 8))

    def card(self, tab_text):
        f = ttk.Frame(self.nb, style="Card.TFrame", padding=22)
        setattr(self, "tab_" + tab_text, f)
        return f

    def game_tab(self, key, open_text, url, check):
        """Aba de um jogo: explicação, botões (abrir/jogar e verificar) e o resultado."""
        f = self.card(key)
        info = ttk.Label(f, text="", style="Card.TLabel", wraplength=720, justify="left")
        info.pack(anchor="w")
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(anchor="w", pady=18)
        btn_open = ttk.Button(row, text=open_text, command=lambda: webbrowser.open(url))
        btn_open.pack(side="left", padx=(0, 10))
        btn_play = ttk.Button(row, text="Ir jogar", command=lambda: self.play_start(key))
        btn_check = ttk.Button(row, text="Verificar minhas partidas", style="Primary.TButton", command=check)
        btn_check.pack(side="left")
        res = ttk.Label(f, text="", style="Card.TLabel", wraplength=720, justify="left")
        res.pack(anchor="w")
        return info, btn_open, btn_play, btn_check, res

    def build_chess_tab(self):
        self.chess_info, self.btn_open, self.btn_play, self.btn_check, self.chess_res = self.game_tab(
            "chess", "Abrir Chess.com", CHESS_URL, self.chess_check)

    def build_draughts_tab(self):
        self.draughts_info, self.btn_open_d, self.btn_play_d, self.btn_check_d, self.draughts_res = self.game_tab(
            "draughts", "Abrir Lidraughts", DAMAS_URL, self.draughts_check)

    def build_summary_tab(self):
        f = self.card("summary")
        top = ttk.Frame(f, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="Tipo", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(top, text="Título", style="Card.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.kind = ttk.Combobox(top, values=list(KIND_LABELS), state="readonly", width=9)
        self.kind.current(0)
        self.kind.grid(row=1, column=0)
        self.title_e = ttk.Entry(top, width=60)
        self.title_e.grid(row=1, column=1, sticky="we", padx=(12, 0))
        top.columnconfigure(1, weight=1)
        self.sum_hint = ttk.Label(f, text="", style="Card.TLabel", wraplength=720, justify="left")
        self.sum_hint.pack(anchor="w", pady=(12, 4))
        tw = ttk.Frame(f)
        tw.pack(fill="both", expand=True)
        self.text = themed_text(tw, height=8, wrap="word", padx=8, pady=6, undo=True)
        sb = ttk.Scrollbar(tw, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        block_paste(self.text, lambda: not self.st.get("summary", {}).get("block_paste", True))
        self.text.bind("<KeyRelease>", lambda e: self.count_words())
        bar = ttk.Frame(f, style="Card.TFrame")
        bar.pack(fill="x", pady=(8, 0))
        self.words = ttk.Label(bar, text="0 palavras", style="Card.TLabel", foreground=P.muted)
        self.words.pack(side="left")
        self.btn_send = ttk.Button(bar, text="Enviar resumo", style="Primary.TButton", command=self.summary_send)
        self.btn_send.pack(side="right")
        self.qa_frame = ttk.Frame(f, style="Card.TFrame")  # perguntas de acompanhamento (aparece só quando necessário)
        self.qa_boxes = []
        self.sum_res = ttk.Label(f, text="", style="Card.TLabel", wraplength=720, justify="left")
        self.sum_res.pack(anchor="w", pady=(8, 0))

    def build_mini(self):
        m = tk.Toplevel(self.root)
        m.withdraw()
        m.title("Portão")
        m.configure(bg=P.bg)
        m.resizable(False, False)
        m.protocol("WM_DELETE_WINDOW", lambda: None)
        f = ttk.Frame(m, padding=(14, 10))
        f.pack()
        self.mini_lbl = ttk.Label(f, text="", font=FONTS["mid"])
        self.mini_lbl.pack(side="left", padx=(0, 14))
        self.mini_btn = ttk.Button(f, text="Abrir", command=self.mini_open)
        self.mini_btn.pack(side="left")
        self.mini_pause = ttk.Button(f, text="Pausar", command=self.toggle_pause)
        self.mini = m
        self.mini_visible = False

    # ------------------------------------------------------------ estado -> tela
    def apply(self):
        st = self.st
        mode, locked, playing = st["mode"], st["locked"], st["playing"]
        self.refresh_tabs()
        up = st.get("update") or {}
        self.upd_lbl.configure(text=f"Atualização {up['version']} disponível (instala o responsável)" if up.get("available") else "")
        c, s = st["chess"], st["summary"]
        d = st.get("draughts") or {}
        daily = st.get("max_played_minutes_per_day", 0)

        hour = st.get("resets_at")

        def span(k):
            return f"de hoje (a partir das {hour}h)" if hour is not None else f"das últimas {k['window_hours']} horas"

        def played(k):
            if not (k.get("minutes_per_game") and daily):
                return ""
            return (f"\nJogou e não venceu? Soma {min(k['minutes_per_game'], k['minutes_per_win'])} minutos (até {daily} por dia), "
                    f"se a partida tiver pelo menos {k['played_min_moves']} lances e durar {k['played_min_minutes']} minutos.")
        self.chess_info.configure(
            text=(
                f"Cada vitória no Chess.com com a conta \"{c['username'] or '(não configurada)'}\" soma "
                f"{c.get('minutes_per_win', 0)} minutos de uso.\n"
                f"Vale partida {'valendo ranking, ' if c['rated_only'] else ''}com pelo menos {c['min_moves']} lances, "
                f"{span(c)}. Se o rival abandonar a partida, a vitória conta. Cada partida só vale uma vez."
                f"{played(c)}"
            )
        )
        if d.get("enabled"):
            names = ", ".join(VARIANTS[v] for v in d["variants"] if v in VARIANTS) or "(nenhuma escolhida)"
            against = []
            if d["rated_only"]:
                against.append("contra pessoas, só valendo ranking")
            against.append(f"contra o computador, do nível {d['min_computer_level']} para cima" if d["allow_computer"]
                           else "contra o computador não vale")
            self.draughts_info.configure(
                text=(
                    f"Cada vitória no Lidraughts com a conta \"{d['username'] or '(não configurada)'}\" soma "
                    f"{d['minutes_per_win']} minutos de uso.\n"
                    f"Vale: {names}. Pelo menos {d['min_moves']} lances, {span(d)}; "
                    f"{'; '.join(against)}. Se o rival sair da partida, a vitória conta. Cada partida só vale uma vez."
                    f"{played(d)}"
                )
            )
        self.sum_hint.configure(
            text=(
                f"Conte com as suas palavras o que acontece: personagens, principais acontecimentos, o final e o que você achou "
                f"(mínimo {s['min_words']} palavras). Depois de enviar, a IA pode fazer perguntas sobre detalhes. "
                f"Soma {s['unlock_minutes']} minutos."
                + (" Não é possível colar texto." if s["block_paste"] else "")
            )
        )
        self.count_words()
        screen = mode == "screen"
        for btn_open, btn_play, btn_check in ((self.btn_open, self.btn_play, self.btn_check),
                                              (self.btn_open_d, self.btn_play_d, self.btn_check_d)):
            if screen:
                btn_open.pack_forget()
                if not btn_play.winfo_ismapped():
                    btn_play.pack(side="left", padx=(0, 10), before=btn_check)
                left = st["play_windows_left"]
                btn_play.configure(
                    text=f"Ir jogar ({left} janela(s) hoje)",
                    state="normal" if (left > 0 and not playing and locked and not st.get("paused")) else "disabled",
                )
            else:
                btn_play.pack_forget()
                if not btn_open.winfo_ismapped():
                    btn_open.pack(side="left", padx=(0, 10), before=btn_check)
        if locked and self.was_locked is False:  # o bloqueio voltou: some a mensagem de "liberado" antiga
            self.chess_res.configure(text="")
            self.draughts_res.configure(text="")
            self.sum_res.configure(text="")
        self.was_locked = locked
        hits = st["blocked_hits"]
        if self.last_hits is not None and hits > self.last_hits and locked:
            hint = "O tempo está pausado: clique em Retomar." if st.get("paused") else "Complete um desafio para usar."
            self.notice = f"Bloqueado: {st['last_blocked']}. {hint}"
            if not screen:
                self.pop_up()
        self.last_hits = hits
        if not locked:
            self.notice = ""
        if screen:
            want_full = locked and not playing
            if want_full:
                self.mini_hide()
                self.manual_open = False
                self.set_fullscreen(True)
            else:
                self.set_fullscreen(False)
                if not self.manual_open:
                    self.root.withdraw()
                self.mini_show()
        else:
            self.mini_hide()
            self.set_fullscreen(False)
            if self.root.state() == "withdrawn":
                self.root.deiconify()
        self.render_header()

    def refresh_tabs(self):
        want = []
        if self.st["chess"]["enabled"]:
            want.append("chess")
        if (self.st.get("draughts") or {}).get("enabled"):
            want.append("draughts")
        if self.st["summary"]["enabled"]:
            want.append("summary")
        if tuple(want) == self.shown_tabs:
            return
        for t in self.nb.tabs():
            self.nb.forget(t)
        names = {"chess": "  ♞  Xadrez  ", "draughts": "  ⛀  Damas  ", "summary": "  Resumo de livro ou filme  "}
        for w in want:
            self.nb.add(getattr(self, "tab_" + w), text=names[w])
        self.shown_tabs = tuple(want)

    def time_left(self):
        """Saldo mostrado na tela: entre duas consultas ao serviço só diminui se o tempo estiver contando."""
        st = self.st
        el = time.monotonic() - self.st_at if st.get("counting", not st["locked"]) else 0
        return max(0, st["remaining"] - el)

    @staticmethod
    def reset_note(st):
        hour = st.get("resets_at")
        return "" if hour is None else f" O que sobrar vale só até as {hour}h."

    def render_header(self):
        st = self.st
        if not st:
            return
        if st.get("paused"):
            left = st["remaining"]
            self.head.configure(text=f"Pausado  {fmt(left)}", foreground=P.blue)
            self.sub.configure(text=self.notice or "Seu tempo está guardado. Os bloqueios ficam ligados até você clicar em Retomar." + self.reset_note(st))
            self.mini_lbl.configure(text=f"Pausado: {fmt(left)}", foreground=P.blue)
            self.mini_btn.configure(text="Abrir")
            self.show_pause("Retomar")
        elif not st["locked"]:
            left = self.time_left()
            self.head.configure(text=f"Liberado  {fmt(left)}", foreground=P.green)
            self.sub.configure(text="O tempo só é gasto enquanto o computador está em uso. Vai parar de usar? Clique em Pausar. "
                                    "Outros desafios somam mais tempo." + self.reset_note(st))
            self.mini_lbl.configure(text=f"Liberado: {fmt(left)}", foreground=P.green)
            self.mini_btn.configure(text="Abrir")
            self.show_pause("Pausar")
        elif st["playing"]:
            left = st["play_remaining"] - (time.monotonic() - self.st_at)
            self.head.configure(text=f"Hora de jogar  {fmt(left)}", foreground=P.blue)
            self.sub.configure(text="Jogue a sua partida. Quando terminar, volte aqui e clique em \"Verificar minhas partidas\".")
            self.mini_lbl.configure(text=f"Jogar: faltam {fmt(left)}", foreground=P.blue)
            self.mini_btn.configure(text="Verificar")
            self.show_pause(None)
        else:
            self.head.configure(text="Computador bloqueado", foreground=P.red)
            self.sub.configure(text=self.notice or "Escolha um desafio abaixo para ganhar tempo.")
            self.show_pause(None)

    def show_pause(self, text):
        """Mostra o botão com o texto 'Pausar' ou 'Retomar' (None = esconde)."""
        for btn, pack in ((self.btn_pause, {"side": "right"}), (self.mini_pause, {"side": "left", "padx": (8, 0)})):
            if text is None:
                btn.pack_forget()
            else:
                btn.configure(text=text)
                if not btn.winfo_manager():
                    btn.pack(**pack)

    def toggle_pause(self):
        if "pause" in self.busy:
            return
        paused = bool(self.st.get("paused"))
        if not paused:
            parent = self.root if self.root.winfo_viewable() else self.mini
            self.modal += 1
            try:
                ok = messagebox.askyesno(
                    "Pausar o tempo",
                    "Pausar guarda o seu tempo e liga o bloqueio: programas bloqueados serão fechados.\n\n"
                    "Já salvou o que estava fazendo? Pausar agora?",
                    parent=parent,
                )
            finally:
                self.modal -= 1
            if not ok:
                return
        self.busy.add("pause")

        def done(r):
            self.busy.discard("pause")
            if not r.get("ok"):
                messagebox.showerror("Portão", r.get("message", "Não deu certo."), parent=self.root)
            self.bg(lambda: self.api.status(ui=True), self.on_status_once)

        self.bg(lambda: self.api.call("/api/resume" if paused else "/api/pause", {}), done)

    def on_status_once(self, st):
        """Atualiza a tela na hora sem criar um segundo ciclo de consultas."""
        if not st.get("offline"):
            self.st, self.st_at = st, time.monotonic()
            self.apply()

    def every_second(self):
        try:
            st = self.st
            if st:
                if not st["locked"] and self.time_left() <= 0:
                    st["locked"] = True
                    self.apply()
                    self.poll_soon()
                elif st["playing"] and st["play_remaining"] - (time.monotonic() - self.st_at) <= 0:
                    st["playing"] = False
                    self.apply()
                    self.poll_soon()
                else:
                    self.render_header()
                if self.full and not self.modal:
                    self.root.lift()
                    self.root.attributes("-topmost", True)
        except Exception as e:
            ui_log(f"erro no relógio: {e!r}")
        finally:
            self.root.after(1000, self.every_second)

    # ------------------------------------------------------------ janelas
    def set_fullscreen(self, on):
        if on == self.full:
            return
        self.full = on
        self.root.deiconify()
        self.root.attributes("-fullscreen", on)
        self.root.attributes("-topmost", on)
        self.outer.place_forget()
        if on:  # em tela cheia o conteúdo fica centralizado, com largura confortável
            w = min(920, self.root.winfo_screenwidth())
            h = min(760, self.root.winfo_screenheight() - 60)
            self.outer.place(relx=0.5, rely=0.5, anchor="center", width=w, height=h)
            self.root.lift()
            self.root.focus_force()
        else:
            self.outer.place(relx=0, rely=0, relwidth=1, relheight=1)

    def pop_up(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(900, lambda: self.root.attributes("-topmost", self.full))

    def show_from_other(self):
        self.manual_open = True
        self.pop_up()

    def mini_show(self):
        if not self.mini_visible:
            self.mini.deiconify()
            self.mini.attributes("-topmost", True)
            self.mini.update_idletasks()
            w = self.mini.winfo_reqwidth()
            self.mini.geometry(f"+{self.root.winfo_screenwidth() - w - 24}+{self.root.winfo_screenheight() - 130}")
            self.mini_visible = True

    def mini_hide(self):
        if self.mini_visible:
            self.mini.withdraw()
            self.mini_visible = False

    def mini_open(self):
        self.manual_open = True
        self.pop_up()
        if self.st.get("playing") and self.shown_tabs:
            self.nb.select(getattr(self, "tab_" + self.shown_tabs[0]))

    def on_close(self):
        if self.full:
            return
        if self.st.get("mode") == "screen":
            self.manual_open = False
            self.root.withdraw()
        else:
            self.root.iconify()

    # ------------------------------------------------------------ xadrez
    def set_busy(self, key, btn, on, text=None):
        (self.busy.add if on else self.busy.discard)(key)
        btn.configure(state="disabled" if on else "normal")
        if text:
            btn.configure(text=text)

    def game_check(self, key, path, site, button, result):
        if key in self.busy:
            return
        self.set_busy(key, button, True)
        result.configure(text=f"Verificando suas partidas no {site}...", foreground=P.muted)

        def done(r):
            self.set_busy(key, button, False)
            result.configure(text=r.get("message", ""), foreground=P.green if r.get("ok") else P.red)
            if r.get("ok"):
                self.poll_soon()

        self.bg(lambda: self.api.call(path, {}), done)

    def chess_check(self):
        self.game_check("chess", "/api/chess/check", "Chess.com", self.btn_check, self.chess_res)

    def draughts_check(self):
        self.game_check("draughts", "/api/draughts/check", "Lidraughts", self.btn_check_d, self.draughts_res)

    def play_start(self, key="chess"):
        url, result = (DAMAS_URL, self.draughts_res) if key == "draughts" else (CHESS_URL, self.chess_res)

        def done(r):
            result.configure(text=r.get("message", ""), foreground=P.blue if r.get("ok") else P.red)
            if r.get("ok"):
                self.poll_soon()
                self.root.after(900, lambda: webbrowser.open(url))

        self.bg(lambda: self.api.call("/api/play/start", {}), done)

    # ------------------------------------------------------------ resumo
    def count_words(self):
        n = len(self.text.get("1.0", "end").split())
        need = self.st.get("summary", {}).get("min_words", 0)
        self.words.configure(text=f"{n} palavras" + (f" (mínimo {need})" if need else ""), foreground=P.green if n >= need else P.muted)

    def summary_send(self):
        if "sum" in self.busy:
            return
        body = {"kind": KIND_LABELS.get(self.kind.get(), "livro"), "title": self.title_e.get().strip(), "text": self.text.get("1.0", "end").strip()}
        self.set_busy("sum", self.btn_send, True, "Avaliando...")
        self.sum_res.configure(text="A IA está lendo o seu resumo. Pode levar até 1 minuto.", foreground=P.muted)

        def done(r):
            self.set_busy("sum", self.btn_send, False, "Enviar resumo")
            self.on_summary_result(r)

        self.bg(lambda: self.api.call("/api/summary/start", body), done)

    def lock_inputs(self, locked):
        state = "disabled" if locked else "normal"
        self.text.configure(state=state)
        self.title_e.configure(state=state)
        self.kind.configure(state="disabled" if locked else "readonly")
        self.btn_send.configure(state=state)

    def on_summary_result(self, r):
        dec = r.get("decision")
        if dec == "followup":
            self.sid = r["session_id"]
            self.lock_inputs(True)
            self.show_questions(r["questions"], r.get("message", ""))
            self.sum_res.configure(text="", foreground=P.muted)
        elif r.get("ok"):
            self.finish_summary(r.get("message", "Aprovado!"), P.green)
            self.poll_soon()
        else:
            self.sum_res.configure(text=r.get("message", "Não foi possível avaliar."), foreground=P.red)

    def show_questions(self, questions, intro):
        for w in self.qa_frame.winfo_children():
            w.destroy()
        self.qa_boxes = []
        ttk.Label(self.qa_frame, text=intro or "Quase lá! Responda estas perguntas sobre a história:", style="Card.TLabel", wraplength=700, justify="left").pack(anchor="w", pady=(10, 4))
        for i, q in enumerate(questions, 1):
            ttk.Label(self.qa_frame, text=f"{i}. {q}", style="Card.TLabel", wraplength=700, justify="left", font=FONTS["bold"]).pack(anchor="w", pady=(6, 2))
            box = themed_text(self.qa_frame, height=3, wrap="word", padx=8, pady=4)
            box.pack(fill="x")
            block_paste(box, lambda: not self.st.get("summary", {}).get("block_paste", True))
            self.qa_boxes.append(box)
        self.btn_ans = ttk.Button(self.qa_frame, text="Enviar respostas", style="Primary.TButton", command=self.answers_send)
        self.btn_ans.pack(anchor="e", pady=(8, 0))
        self.text.configure(height=3)  # abre espaço para as perguntas
        self.qa_frame.pack(fill="x", before=self.sum_res)

    def answers_send(self):
        if "ans" in self.busy:
            return
        body = {"session_id": self.sid, "answers": [b.get("1.0", "end").strip() for b in self.qa_boxes]}
        self.set_busy("ans", self.btn_ans, True, "Avaliando...")

        def done(r):
            self.set_busy("ans", self.btn_ans, False, "Enviar respostas")
            if r.get("ok"):
                self.finish_summary(r.get("message", "Aprovado!"), P.green)
                self.poll_soon()
            elif r.get("decision") == "reject" or "expirou" in r.get("message", ""):
                self.reset_summary_form()
                self.sum_res.configure(text=(r.get("message") or "Reprovado.") + " Escreva um novo resumo para tentar de novo.", foreground=P.red)
            else:
                self.sum_res.configure(text=r.get("message", "Erro."), foreground=P.red)  # erro temporário: pode reenviar

        self.bg(lambda: self.api.call("/api/summary/answer", body), done)

    def reset_summary_form(self):
        self.qa_frame.pack_forget()
        self.text.configure(height=8)
        self.qa_boxes = []
        self.sid = None
        self.lock_inputs(False)

    def finish_summary(self, msg, color):
        self.reset_summary_form()
        self.text.delete("1.0", "end")
        self.title_e.delete(0, "end")
        self.count_words()
        self.sum_res.configure(text=msg, foreground=color)

    # ------------------------------------------------------------ versão nova
    def check_version(self, st):
        """O serviço subiu numa versão diferente da desta janela (atualização ou volta): reabre na versão certa."""
        v = st.get("version")
        if not v or v == __version__ or self.restarting:
            return
        if os.environ.get("PORTAO_UI_VERSION"):
            return  # esta janela foi aberta de propósito numa versão específica (volta automática)
        launcher = os.environ.get("PORTAO_UI_LAUNCHER")
        if not launcher:
            return
        try:
            last = float(os.environ.get("PORTAO_UI_RESTARTED", "0") or 0)
        except ValueError:
            last = 0
        if time.time() - last < 120:
            return  # nunca em laço: no máximo uma reabertura a cada 2 minutos
        self.restarting = True
        self.root.after(1500, lambda: self.restart_self(launcher))

    def restart_self(self, launcher):
        try:
            if self.lock is not None:
                self.lock.close()
            subprocess.Popen([sys.executable, launcher], env=dict(os.environ, PORTAO_UI_RESTARTED=str(time.time())), cwd=os.path.dirname(launcher))
        except OSError as e:
            ui_log(f"não consegui reabrir a interface: {e!r}")
            self.restarting = False
            return
        self.root.destroy()

    # ------------------------------------------------------------ responsável
    def open_admin(self):
        if self.admin is not None:
            return self.admin.top.lift()
        self.modal += 1
        try:
            pw = ask_password(self.root, "Responsável", "Digite a senha do responsável:")
        finally:
            self.modal -= 1
        if pw is None:
            return
        self.modal += 1

        def done(r):
            if not r.get("ok"):
                self.modal -= 1
                return messagebox.showerror("Responsável", r.get("message", "Erro."), parent=self.root)
            self.pw = pw
            self.admin = AdminWindow(self, r["config"])

        self.bg(lambda: self.api.call("/api/admin/config", {"password": pw}), done)

    def admin_closed(self):
        self.admin = None
        self.pw = None
        self.modal = max(0, self.modal - 1)
        self.poll_soon()


class AdminWindow:
    def __init__(self, app, cfg):
        self.app, self.api = app, app.api
        self.alive = True
        self.upd = {}
        self.top = tk.Toplevel(app.root)
        t = self.top
        t.title("Portão - Responsável")
        t.configure(bg=P.bg)
        t.geometry("900x680")
        t.attributes("-topmost", True)
        t.protocol("WM_DELETE_WINDOW", self.close)
        f = ttk.Frame(t, padding=16)
        f.pack(fill="both", expand=True)
        bar = ttk.Frame(f)  # a barra de baixo existe antes das abas (algumas abas já pedem dados ao abrir)
        bar.pack(side="bottom", fill="x", pady=(12, 0))
        self.status = ttk.Label(bar, text="", style="Muted.TLabel", wraplength=470, justify="left")
        self.status.pack(side="left")
        ttk.Button(bar, text="Fechar", command=self.close).pack(side="right")
        ttk.Button(bar, text="Salvar", style="Primary.TButton", command=self.save).pack(side="right", padx=8)
        self.nb = ttk.Notebook(f, style="Admin.TNotebook")
        self.nb.pack(fill="both", expand=True)
        self.v = {}
        self.build_general(cfg)
        self.build_chess(cfg)
        self.build_draughts(cfg)
        self.build_summary(cfg)
        self.build_ai(cfg)
        self.build_blocks(cfg)
        self.build_remote(cfg)
        self.build_history()
        self.build_summaries()
        self.build_update(cfg)
        t.focus_force()

    # -- utilidades
    def tab(self, title):
        fr = ttk.Frame(self.nb, padding=18)
        self.nb.add(fr, text=title)
        return fr

    def var(self, key, value, kind="str"):
        v = tk.BooleanVar(value=bool(value)) if kind == "bool" else tk.StringVar(value=str(value))
        self.v[key] = v
        return v

    def field(self, parent, r, label, key, value, width=10, hint="", show=None):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=5, padx=(0, 14))
        e = ttk.Entry(parent, textvariable=self.var(key, value), width=width, show=show)
        e.grid(row=r, column=1, sticky="w")
        if hint:
            ttk.Label(parent, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=10)
        return e

    def check(self, parent, r, label, key, value):
        ttk.Checkbutton(parent, text=label, variable=self.var(key, value, "bool")).grid(row=r, column=0, columnspan=3, sticky="w", pady=4)

    def say(self, msg, color=None):
        self.status.configure(text=msg, foreground=color or P.muted)

    def call(self, path, extra=None, cb=None, busy="Aguarde..."):
        body = {"password": self.app.pw, **(extra or {})}
        self.say(busy)

        def done(r):
            if not self.alive:  # a janela já foi fechada
                return
            self.say(r.get("message", ""), P.green if r.get("ok") else P.red)
            if cb:
                cb(r)

        self.app.bg(lambda: self.api.call(path, body), done)

    # -- abas
    def build_general(self, c):
        f = self.tab("Geral")
        ttk.Label(f, text="Como bloquear", font=FONTS["bold"]).grid(row=0, column=0, columnspan=3, sticky="w")
        self.var("mode", c["mode"])
        ttk.Radiobutton(f, text="Bloquear programas e sites da lista (recomendado)", variable=self.v["mode"], value="programs").grid(row=1, column=0, columnspan=3, sticky="w", pady=2)
        ttk.Radiobutton(f, text="Tela cheia: nada funciona até liberar (o login do Windows volta se fecharem o Portão)", variable=self.v["mode"], value="screen").grid(row=2, column=0, columnspan=3, sticky="w", pady=2)
        self.field(f, 3, "Máximo de tempo guardado (min)", "max_unlock_minutes", c["max_unlock_minutes"], hint="vitórias e resumos somam, até esse teto")
        self.field(f, 4, "Máximo por dia sem vencer (min)", "max_played_minutes_per_day", c["max_played_minutes_per_day"], hint="partidas jogadas; 0 = desligado")
        self.field(f, 5, "Janela para jogar (min)", "play_window_minutes", c["play_window_minutes"], hint="só no modo tela cheia")
        self.field(f, 6, "Janelas de jogo por dia", "play_windows_per_day", c["play_windows_per_day"], hint="só no modo tela cheia")
        self.check(f, 7, "Zerar todo dia o tempo que sobrar (não guarda para o dia seguinte)", "daily_reset.enabled", c["daily_reset"]["enabled"])
        self.field(f, 8, "Hora em que zera (0 a 23)", "daily_reset.hour", c["daily_reset"]["hour"], hint="3 = três da manhã")
        ttk.Separator(f).grid(row=9, column=0, columnspan=3, sticky="we", pady=14)
        ttk.Label(f, text="Agora", font=FONTS["bold"]).grid(row=10, column=0, sticky="w")
        row = ttk.Frame(f)
        row.grid(row=11, column=0, columnspan=3, sticky="w", pady=6)
        self.grant_min = tk.StringVar(value="30")
        ttk.Button(row, text="Dar mais", command=self.grant).pack(side="left")
        ttk.Entry(row, textvariable=self.grant_min, width=6).pack(side="left", padx=6)
        ttk.Label(row, text="min").pack(side="left", padx=(0, 18))
        ttk.Button(row, text="Zerar tempo e bloquear", command=lambda: self.call("/api/admin/lock", cb=lambda r: self.app.poll_soon())).pack(side="left", padx=(0, 18))
        ttk.Button(row, text="Trocar senha...", command=self.change_password).pack(side="left")

    def build_chess(self, c):
        k = c["chess"]
        f = self.tab("Xadrez")
        self.check(f, 0, "Ativar desafio de xadrez", "chess.enabled", k["enabled"])
        e = self.field(f, 1, "Usuário no Chess.com", "chess.username", k["username"], width=24)
        ttk.Button(f, text="Testar conta", command=self.test_chess).grid(row=1, column=2, sticky="w", padx=10)
        self.field(f, 2, "Cada vitória soma (min)", "chess.minutes_per_win", k["minutes_per_win"])
        self.played_fields(f, 3, "chess", k)
        self.field(f, 6, "Contar partidas das últimas (h)", "chess.window_hours", k["window_hours"])
        self.field(f, 7, "Vitória: mínimo de lances", "chess.min_moves", k["min_moves"], hint="evita vitórias de 3 lances")
        self.check(f, 8, "Só partidas valendo ranking (rated)", "chess.rated_only", k["rated_only"])
        ttk.Label(f, text="Ritmos que valem:").grid(row=9, column=0, sticky="w", pady=(10, 2))
        r = ttk.Frame(f)
        r.grid(row=10, column=0, columnspan=3, sticky="w")
        for i, (tc, lab) in enumerate((("bullet", "Bullet"), ("blitz", "Blitz"), ("rapid", "Rápida"), ("daily", "Diária"))):
            ttk.Checkbutton(r, text=lab, variable=self.var("tc." + tc, tc in k["time_classes"], "bool")).grid(row=0, column=i, padx=(0, 14))

    def played_fields(self, f, row, game, k):
        """Os três campos do tempo por partida jogada sem vitória."""
        self.field(f, row, "Jogou sem vencer soma (min)", game + ".minutes_per_game", k["minutes_per_game"], hint="0 = não soma")
        self.field(f, row + 1, "  só se tiver (lances)", game + ".played_min_moves", k["played_min_moves"])
        self.field(f, row + 2, "  e durar (min)", game + ".played_min_minutes", k["played_min_minutes"], hint="evita perder de propósito")

    def build_draughts(self, c):
        k = c["draughts"]
        f = self.tab("Damas")
        self.check(f, 0, "Ativar desafio de damas (lidraughts.org)", "draughts.enabled", k["enabled"])
        self.field(f, 1, "Usuário no Lidraughts", "draughts.username", k["username"], width=24)
        ttk.Button(f, text="Testar conta", command=self.test_draughts).grid(row=1, column=2, sticky="w", padx=10)
        self.field(f, 2, "Cada vitória soma (min)", "draughts.minutes_per_win", k["minutes_per_win"])
        self.played_fields(f, 3, "draughts", k)
        self.field(f, 6, "Contar partidas das últimas (h)", "draughts.window_hours", k["window_hours"])
        self.field(f, 7, "Vitória: mínimo de lances", "draughts.min_moves", k["min_moves"])
        self.check(f, 8, "Contra pessoas, só partidas valendo ranking (rated)", "draughts.rated_only", k["rated_only"])
        self.check(f, 9, "Vitória contra o computador também vale", "draughts.allow_computer", k["allow_computer"])
        self.field(f, 10, "Nível mínimo do computador (1 a 8)", "draughts.min_computer_level", k["min_computer_level"])
        ttk.Label(f, text="Tipos de damas que valem:").grid(row=11, column=0, sticky="w", pady=(10, 2))
        r = ttk.Frame(f)
        r.grid(row=12, column=0, columnspan=3, sticky="w")
        for i, (key, lab) in enumerate(VARIANTS.items()):
            ttk.Checkbutton(r, text=lab, variable=self.var("dv." + key, key in k["variants"], "bool")).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 14))
        ttk.Label(f, text="No site, o computador não joga a brasileira nem a russa: essas só contra pessoas.",
                  style="Muted.TLabel").grid(row=13, column=0, columnspan=3, sticky="w", pady=(8, 0))

    def build_summary(self, c):
        k = c["summary"]
        f = self.tab("Resumo")
        self.check(f, 0, "Ativar desafio de resumo (livro, filme ou série)", "summary.enabled", k["enabled"])
        self.field(f, 1, "Mínimo de palavras", "summary.min_words", k["min_words"])
        self.field(f, 2, "Cada resumo aprovado soma (min)", "summary.unlock_minutes", k["unlock_minutes"])
        self.field(f, 3, "Não repetir a mesma obra por (dias)", "summary.avoid_repeat_days", k["avoid_repeat_days"], hint="0 = pode repetir")
        self.field(f, 4, "Idade de quem escreve (anos)", "summary.age", k["age"], hint="a IA avalia pensando nessa idade (10 = criança de 10 anos)")
        self.check(f, 5, "A IA faz 2 perguntas de acompanhamento antes de aprovar (muito mais difícil enganar)", "summary.followup", k["followup"])
        self.check(f, 6, "Bloquear colar texto no campo do resumo", "summary.block_paste", k["block_paste"])

    def build_ai(self, c):
        k = c["ai"]
        f = self.tab("IA")
        ttk.Label(f, text="Quem avalia os resumos", font=FONTS["bold"]).grid(row=0, column=0, columnspan=3, sticky="w")
        self.var("ai.provider", k["provider"])
        ttk.Radiobutton(f, text="Anthropic (Claude) - precisa de chave de API", variable=self.v["ai.provider"], value="anthropic").grid(row=1, column=0, columnspan=3, sticky="w", pady=2)
        ttk.Radiobutton(f, text="Compatível com OpenAI (ex.: Ollama no próprio PC, sem custo)", variable=self.v["ai.provider"], value="openai_compatible").grid(row=2, column=0, columnspan=3, sticky="w", pady=2)
        self.field(f, 3, "Modelo", "ai.model", k["model"], width=34)
        self.field(f, 4, "Chave de API", "ai.api_key", "", width=34, show="*", hint="já salva" if k.get("api_key_set") else "ainda não salva")
        ttk.Label(f, text="(deixe vazio para manter a chave atual)", style="Muted.TLabel").grid(row=5, column=1, sticky="w")
        self.field(f, 6, "Endereço (só compatível OpenAI)", "ai.base_url", k["base_url"], width=34)
        self.field(f, 7, "Máximo de avaliações por dia", "ai.max_per_day", k["max_per_day"], hint="protege o seu limite e o custo")
        ttk.Button(f, text="Salvar e testar IA", command=lambda: self.save(then=self.test_ai)).grid(row=8, column=1, sticky="w", pady=14)

    def build_blocks(self, c):
        f = self.tab("Bloqueios")
        f.columnconfigure((0, 1), weight=1)
        f.rowconfigure(1, weight=1)
        ttk.Label(f, text="Programas (um por linha)\nex.: discord.exe, steam.exe", font=FONTS["bold"]).grid(row=0, column=0, sticky="w")
        ttk.Label(f, text="Sites (um por linha)\nex.: youtube.com, tiktok.com", font=FONTS["bold"]).grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.procs = themed_text(f, width=30, height=9, padx=6, pady=4)
        self.doms = themed_text(f, width=30, height=9, padx=6, pady=4)
        self.procs.grid(row=1, column=0, sticky="nsew", pady=6)
        self.doms.grid(row=1, column=1, sticky="nsew", pady=6, padx=(12, 0))
        self.procs.insert("1.0", "\n".join(c["blocked_processes"]))
        self.doms.insert("1.0", "\n".join(c["blocked_domains"]))
        ttk.Label(
            f,
            text="O nome do programa aparece no Gerenciador de Tarefas > Detalhes. Para sites, o Portão bloqueia o domínio e o www. "
            "(subdomínios, como m.site.com, precisam ser listados). Programas do Windows são protegidos e não podem entrar na lista.",
            style="Muted.TLabel", wraplength=740, justify="left",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Separator(f).grid(row=3, column=0, columnspan=2, sticky="we", pady=10)
        self.check(f, 4, "Somar a lista do arquivo bloqueios.txt do GitHub (a mesma conta da aba Atualização)", "blocklist.enabled", c["blocklist"]["enabled"])
        self.bl_info = {}
        self.bl_lbl = ttk.Label(f, text="", wraplength=740, justify="left")
        self.bl_lbl.grid(row=5, column=0, columnspan=2, sticky="w")
        row = ttk.Frame(f)
        row.grid(row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(row, text="Atualizar agora", command=lambda: self.save(then=self.blocklist_refresh)).pack(side="left", padx=(0, 10))
        ttk.Button(row, text="Abrir o arquivo no GitHub", command=self.blocklist_open).pack(side="left")
        self.load_blocklist()

    def build_history(self):
        f = self.tab("Histórico")
        cols = ("quando", "tipo", "ok", "detalhe")
        self.tree = ttk.Treeview(f, columns=cols, show="headings", height=16)
        for col, w, txt in (("quando", 110, "Quando"), ("tipo", 80, "Tipo"), ("ok", 50, "OK"), ("detalhe", 480, "Detalhe")):
            self.tree.heading(col, text=txt)
            self.tree.column(col, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        ttk.Button(f, text="Atualizar", command=self.load_history).pack(anchor="e", pady=(8, 0))
        self.load_history()

    def build_summaries(self):
        f = self.tab("Textos")
        f.columnconfigure(1, weight=1)
        f.rowconfigure(0, weight=1)
        self.sum_list = themed_listbox(f, width=34, exportselection=False)
        self.sum_list.grid(row=0, column=0, sticky="ns")
        self.sum_view = themed_text(f, wrap="word", state="disabled", padx=8, pady=6)
        self.sum_view.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.sum_data = []
        self.sum_list.bind("<<ListboxSelect>>", self.show_summary)
        ttk.Button(f, text="Atualizar", command=self.load_summaries).grid(row=1, column=0, columnspan=2, sticky="e", pady=(8, 0))
        self.load_summaries()

    def build_update(self, c):
        k = c["update"]
        f = self.tab("Atualização")
        f.columnconfigure(1, weight=1)
        f.rowconfigure(5, weight=1)
        self.ver_lbl = ttk.Label(f, text="", font=FONTS["bold"])
        self.ver_lbl.grid(row=0, column=0, columnspan=3, sticky="w")
        self.prev_lbl = ttk.Label(f, text="", style="Muted.TLabel")
        self.prev_lbl.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.field(f, 2, "Repositório no GitHub", "update.repo", k["repo"], width=34, hint="ex.: seuusuario/portao")
        self.check(f, 3, "Verificar sozinho a cada 6 horas e avisar (instalar sempre pede esta senha)", "update.enabled", k["enabled"])
        self.upd_banner = ttk.Label(f, text="", wraplength=720, justify="left", font=FONTS["bold"])
        self.upd_banner.grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 4))
        self.notes = themed_text(f, height=9, wrap="word", state="disabled", padx=8, pady=6)
        self.notes.grid(row=5, column=0, columnspan=3, sticky="nsew")
        row = ttk.Frame(f)
        row.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Button(row, text="Verificar agora", command=lambda: self.save(then=self.update_check)).pack(side="left", padx=(0, 10))
        self.btn_install = ttk.Button(row, text="Instalar atualização", style="Primary.TButton", command=self.update_install, state="disabled")
        self.btn_install.pack(side="left", padx=(0, 10))
        self.btn_back = ttk.Button(row, text="Voltar para a versão anterior", command=self.update_rollback, state="disabled")
        self.btn_back.pack(side="left")
        self.load_update()

    def build_remote(self, c):
        k = c["remote"]
        f = self.tab("Remoto")
        f.columnconfigure(2, weight=1)
        ttk.Label(f, text="Ver e controlar o Portão pelo celular ou outro computador", font=FONTS["bold"]).grid(row=0, column=0, columnspan=3, sticky="w")
        self.remote_lbl = ttk.Label(f, text="", wraplength=760, justify="left")
        self.remote_lbl.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 10))
        # estes campos não entram no "Salvar": só valem ao clicar em Conectar
        self.r_url, self.r_code, self.r_pw, self.r_pw2 = (tk.StringVar(value=v) for v in (k["url"], "", "", ""))
        ttk.Label(f, text="Endereço do site").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 14))
        ttk.Entry(f, textvariable=self.r_url, width=52).grid(row=2, column=1, columnspan=2, sticky="w")
        ttk.Label(f, text="ex.: https://portao-remoto.SEUNOME.workers.dev", style="Muted.TLabel").grid(row=3, column=1, columnspan=2, sticky="w")
        rows = (("Código de ativação", self.r_code, "segredo CODIGO_ATIVACAO da Cloudflare"),
                ("Senha do site", self.r_pw, "10 caracteres ou mais"),
                ("Repita a senha do site", self.r_pw2, ""))
        for i, (label, var, hint) in enumerate(rows, start=4):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 14))
            ttk.Entry(f, textvariable=var, width=24, show="*").grid(row=i, column=1, sticky="w")
            ttk.Label(f, text=hint, style="Muted.TLabel").grid(row=i, column=2, sticky="w", padx=10)
        row = ttk.Frame(f)
        row.grid(row=7, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Button(row, text="Conectar", style="Primary.TButton", command=self.remote_pair).pack(side="left", padx=(0, 10))
        self.btn_unpair = ttk.Button(row, text="Desconectar", command=self.remote_unpair, state="disabled")
        self.btn_unpair.pack(side="left", padx=(0, 10))
        self.btn_site = ttk.Button(row, text="Abrir o site", command=lambda: webbrowser.open(self.remote_url), state="disabled")
        self.btn_site.pack(side="left")
        self.remote_url = ""
        self.r_sum = tk.BooleanVar(value=bool(k["send_summaries"]))
        ttk.Checkbutton(f, text="Mostrar no site os textos dos resumos (aprovados e reprovados)", variable=self.r_sum,
                        command=lambda: self.call("/api/admin/remote_options", {"send_summaries": self.r_sum.get()})
                        ).grid(row=8, column=0, columnspan=3, sticky="w", pady=(14, 4))
        ttk.Label(
            f,
            text="O PC envia ao site a situação, as opções e o registro de atividade. Não envia a senha do responsável nem a chave da IA. "
            "Conectar de novo troca a senha do site (serve também se você esquecer).",
            style="Muted.TLabel", wraplength=760, justify="left",
        ).grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.load_remote()

    def load_remote(self):
        def fill(r):
            if not r.get("ok"):
                return
            self.remote_url = r["url"]
            if not r["enabled"]:
                text, color = "Desligado. Para ligar, preencha os campos abaixo e clique em Conectar.", P.muted
            elif r["error"]:
                text, color = f"Ligado, mas com problema: {r['error']}", P.red
            elif r["last_ok"]:
                text, color = f"Ligado. Último contato com o site: {fmt_ts(r['last_ok'])}.", P.green
            else:
                text, color = "Ligado. Aguardando o primeiro contato...", P.muted
            self.remote_lbl.configure(text=text, foreground=color)
            self.btn_unpair.configure(state="normal" if r["enabled"] else "disabled")
            self.btn_site.configure(state="normal" if r["enabled"] else "disabled")

        self.call("/api/admin/remote_info", cb=fill, busy="")

    def remote_pair(self):
        if self.r_pw.get() != self.r_pw2.get():
            return self.say("As duas senhas do site estão diferentes.", P.red)

        def done(r):
            if r.get("ok"):
                for var in (self.r_code, self.r_pw, self.r_pw2):
                    var.set("")
                self.top.after(2500, lambda: self.alive and self.load_remote())
            self.load_remote_keep_message(r)

        self.call("/api/admin/remote_pair", {"url": self.r_url.get(), "code": self.r_code.get(), "site_password": self.r_pw.get()},
                  cb=done, busy="Conectando ao site...")

    def load_remote_keep_message(self, result):
        """Atualiza o quadro de situação sem apagar a resposta que acabou de chegar."""
        self.load_remote()
        self.top.after(600, lambda: self.alive and self.say(result.get("message", ""), P.green if result.get("ok") else P.red))

    def remote_unpair(self):
        if not messagebox.askyesno("Desconectar", "Desligar o acesso pelo site? Os dados guardados no site serão apagados.", parent=self.top):
            return
        self.call("/api/admin/remote_unpair", cb=self.load_remote_keep_message, busy="Desconectando...")

    # -- ações
    def load_blocklist(self):
        def short(items):
            text = ", ".join(items) or "nenhum"
            return text if len(text) <= 110 else text[:107] + "..."

        def fill(r):
            if not r.get("ok"):
                return
            self.bl_info = r
            if not r["enabled"]:
                self.bl_lbl.configure(text="Desligado: só vale a lista acima.", foreground=P.muted)
            elif not r["repo"]:
                self.bl_lbl.configure(text="Informe o repositório (usuario/nome) na aba Atualização e salve para usar o arquivo bloqueios.txt.", foreground=P.muted)
            else:
                lines = []
                if r["checked"]:
                    lines.append(f"Do GitHub (verificado em {fmt_ts(r['checked'])}): programas: {short(r['programs'])}. Sites: {short(r['sites'])}.")
                else:
                    lines.append("Ainda não consultei o GitHub.")
                if r["ignored"]:
                    lines.append(f"{len(r['ignored'])} linha(s) ignorada(s). Primeira: {r['ignored'][0]}")
                if r["error"]:
                    lines.append(r["error"])
                self.bl_lbl.configure(text="\n".join(lines), foreground=P.red if r["error"] else P.fg)

        self.call("/api/admin/blocklist", cb=fill, busy="")

    def blocklist_refresh(self):
        self.call("/api/admin/blocklist_refresh", cb=lambda r: self.load_blocklist(), busy="Lendo o arquivo no GitHub...")

    def blocklist_open(self):
        url = self.bl_info.get("edit_url")
        if not url:
            return self.say("Informe o repositório (usuario/nome) na aba Atualização e salve.", P.red)
        webbrowser.open(url)

    def load_update(self):
        def fill(r):
            if not r.get("ok"):
                return
            self.upd = r
            self.ver_lbl.configure(text=f"Versão instalada: {r['current']}")
            self.prev_lbl.configure(text=(f"Versão anterior guardada: {r['previous']} (dá para voltar a ela com um clique)" if r["previous"] else "Nenhuma versão anterior guardada ainda."))
            if r["available"] and r["needs_reinstall"]:
                text, color = f"A versão {r['latest']} existe, mas precisa do instalador (instalar.ps1) como administrador.", P.red
            elif r["available"]:
                text, color = f"Atualização disponível: versão {r['latest']}", P.blue
            elif r["error"]:
                text, color = r["error"], P.red
            elif r["checked"]:
                text, color = f"Você está na versão mais recente (verificado em {fmt_ts(r['checked'])}).", P.green
            else:
                text, color = "Ainda não verificado." + ("" if r["can_install"] else " (A atualização só funciona na instalação do Windows.)"), P.muted
            self.upd_banner.configure(text=text, foreground=color)
            self.notes.configure(state="normal")
            self.notes.delete("1.0", "end")
            if r["available"]:
                self.notes.insert("1.0", r["notes"] or "(sem notas)")
            self.notes.configure(state="disabled")
            self.btn_install.configure(state="normal" if (r["available"] and not r["needs_reinstall"] and r["can_install"]) else "disabled")
            self.btn_back.configure(state="normal" if (r["previous"] and r["can_install"]) else "disabled")

        self.call("/api/admin/update_info", cb=fill, busy="")

    def update_check(self):
        self.call("/api/admin/update_check", cb=lambda r: self.load_update(), busy="Consultando o GitHub...")

    def update_install(self):
        v, cur = self.upd.get("latest", ""), self.upd.get("current", "")
        if not messagebox.askyesno(
            "Instalar atualização",
            f"Instalar a versão {v}?\n\nO Portão testa a versão nova antes de trocar e reinicia sozinho. "
            f"Se algo der errado, ele volta para a versão {cur} automaticamente, e você também pode voltar por aqui a qualquer momento.",
            parent=self.top,
        ):
            return
        self.btn_install.configure(state="disabled")
        self.call("/api/admin/update_install", cb=lambda r: self.load_update(), busy="Baixando e testando a versão nova (até 1 minuto)...")

    def update_rollback(self):
        prev = self.upd.get("previous", "")
        if not messagebox.askyesno("Voltar de versão", f"Voltar para a versão {prev}?\n\nO Portão reinicia sozinho. Sua configuração e histórico não mudam.", parent=self.top):
            return
        self.btn_back.configure(state="disabled")
        self.call("/api/admin/update_rollback", cb=lambda r: self.load_update(), busy="Voltando de versão...")

    def load_history(self):
        def fill(r):
            self.tree.delete(*self.tree.get_children())
            for h in r.get("history", []):
                self.tree.insert("", "end", values=(fmt_ts(h["ts"]), LOG_NAMES.get(h["kind"], h["kind"]), "sim" if h["ok"] else "não", h["detail"]))

        self.call("/api/admin/history", cb=fill, busy="")

    def load_summaries(self):
        def fill(r):
            self.sum_data = r.get("summaries", [])
            self.sum_list.delete(0, "end")
            for s in self.sum_data:
                mark = "" if s.get("ok", True) else "✗ "
                self.sum_list.insert("end", f"{fmt_ts(s['ts'])}  {mark}{s['title'][:28]}")

        self.call("/api/admin/summaries", cb=fill, busy="")

    def show_summary(self, _e):
        sel = self.sum_list.curselection()
        if not sel:
            return
        s = self.sum_data[sel[0]]
        out = f"{s['kind'].capitalize()}: {s['title']}\n"
        if not s.get("ok", True):
            out += f"REPROVADO. {s.get('feedback', '')}\n"
        out += f"\n{s['text']}\n"
        for q, a in s["qa"]:
            out += f"\nPergunta: {q}\nResposta: {a}\n"
        self.sum_view.configure(state="normal")
        self.sum_view.delete("1.0", "end")
        self.sum_view.insert("1.0", out)
        self.sum_view.configure(state="disabled")

    def collect(self):
        g = lambda k: self.v[k].get()
        return {
            "mode": g("mode"),
            "max_unlock_minutes": g("max_unlock_minutes"),
            "max_played_minutes_per_day": g("max_played_minutes_per_day"),
            "daily_reset": {"enabled": g("daily_reset.enabled"), "hour": g("daily_reset.hour")},
            "play_window_minutes": g("play_window_minutes"),
            "play_windows_per_day": g("play_windows_per_day"),
            "blocked_processes": self.procs.get("1.0", "end").splitlines(),
            "blocked_domains": self.doms.get("1.0", "end").splitlines(),
            "chess": {
                "enabled": g("chess.enabled"), "username": g("chess.username"), "minutes_per_win": g("chess.minutes_per_win"),
                "window_hours": g("chess.window_hours"),
                "min_moves": g("chess.min_moves"), "rated_only": g("chess.rated_only"),
                **{key: g("chess." + key) for key in ("minutes_per_game", "played_min_moves", "played_min_minutes")},
                "time_classes": [tc for tc in ("bullet", "blitz", "rapid", "daily") if g("tc." + tc)],
            },
            "draughts": {
                **{key: g("draughts." + key) for key in (
                    "enabled", "username", "minutes_per_win", "window_hours", "min_moves", "rated_only",
                    "allow_computer", "min_computer_level", "minutes_per_game", "played_min_moves", "played_min_minutes")},
                "variants": [v for v in VARIANTS if g("dv." + v)],
            },
            "summary": {
                "enabled": g("summary.enabled"), "min_words": g("summary.min_words"), "unlock_minutes": g("summary.unlock_minutes"),
                "avoid_repeat_days": g("summary.avoid_repeat_days"), "followup": g("summary.followup"), "block_paste": g("summary.block_paste"),
                "age": g("summary.age"),
            },
            "ai": {"provider": g("ai.provider"), "model": g("ai.model"), "api_key": g("ai.api_key"), "base_url": g("ai.base_url"),
                   "max_per_day": g("ai.max_per_day")},
            "blocklist": {"enabled": g("blocklist.enabled")},
            "update": {"enabled": g("update.enabled"), "repo": g("update.repo")},
        }

    def save(self, then=None):
        def done(r):
            if r.get("warnings"):
                messagebox.showwarning("Atenção", "\n".join(r["warnings"]), parent=self.top)
            if r.get("ok"):
                c = r["config"]
                self.procs.delete("1.0", "end")
                self.procs.insert("1.0", "\n".join(c["blocked_processes"]))
                self.doms.delete("1.0", "end")
                self.doms.insert("1.0", "\n".join(c["blocked_domains"]))
                self.v["ai.api_key"].set("")
                self.app.poll_soon()
                if then:
                    then()

        self.call("/api/admin/save", {"config": self.collect()}, cb=done, busy="Salvando...")

    def grant(self):
        self.call("/api/admin/grant", {"minutes": self.grant_min.get()}, cb=lambda r: self.app.poll_soon())

    def test_chess(self):
        self.call("/api/admin/test_chess", {"username": self.v["chess.username"].get()}, busy="Consultando o Chess.com...")

    def test_draughts(self):
        self.call("/api/admin/test_draughts", {"username": self.v["draughts.username"].get()}, busy="Consultando o Lidraughts...")

    def test_ai(self):
        self.call("/api/admin/test_ai", busy="Testando a IA...")

    def change_password(self):
        new = ask_password(self.top, "Trocar senha", "Nova senha do responsável:", confirm=True)
        if new is None:
            return

        def done(r):
            if r.get("ok"):
                self.app.pw = new

        self.call("/api/admin/password", {"new_password": new}, cb=done)

    def close(self):
        self.alive = False
        self.top.destroy()
        self.app.admin_closed()


# ---------------------------------------------------------------- inicialização
def single_instance(app_holder):
    """Só uma interface por vez. Uma segunda tentativa apenas traz a primeira para a frente."""
    port = PORT + 1
    try:
        srv = socket.socket()
        srv.bind(("127.0.0.1", port))
        srv.listen(2)
    except OSError:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return None

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
                conn.close()
                if "app" in app_holder:
                    app_holder["queue"].put((lambda _r: app_holder["app"].show_from_other(), None))
            except OSError:
                return

    threading.Thread(target=serve, daemon=True).start()
    return srv


def run(port=None):
    holder = {}
    lock = single_instance(holder)
    if lock is None:
        return
    root = tk.Tk()
    app = App(root, ApiClient(port))
    holder["app"], holder["queue"] = app, app.q
    app.lock = lock
    root.mainloop()
