"""Cores da interface: tema claro, escuro ou automático (segue o Windows).

A escolha é por usuário do Windows (arquivo em %APPDATA%\\Portao\\ui.json) e só muda a aparência da
janela: nada aqui toca no serviço nem na configuração do responsável.
"""
import json
import os
import sys

MODES = ("auto", "light", "dark")
LABELS = {"auto": "automático", "light": "claro", "dark": "escuro"}

LIGHT = {
    "name": "light",
    "bg": "#eef1f6", "card": "#ffffff", "field": "#ffffff",
    "fg": "#1c2430", "muted": "#5b6678", "dis": "#8a93a3",
    "red": "#b3261e", "green": "#17733a", "blue": "#2f5fd0",
    "border": "#c5ccd8", "edge": "#9e9a91", "light": "#eeebe7", "dark": "#cfcdc8",
    "sel": "#b7cdf7",
    "btn": "#eef1f6", "btn_hover": "#eeebe7", "btn_press": "#bab5ab", "btn_off": "#dcdad5",
    "accent": "#2f5fd0", "accent_hover": "#244ca8", "accent_off": "#9db0e0", "accent_fg": "#ffffff",
    "tab_off": "#d5dae3", "head": "#dcdad5", "trough": "#d5dae3", "thumb": "#b9c0cc", "arrow": "#1c2430",
}

DARK = {
    "name": "dark",
    "bg": "#14181f", "card": "#1d232d", "field": "#0f1319",
    "fg": "#e6eaf2", "muted": "#9aa5b8", "dis": "#6f7a8c",
    "red": "#ff8a80", "green": "#5fd38a", "blue": "#7aa7ff",
    "border": "#3a4455", "edge": "#4a5568", "light": "#2f3846", "dark": "#0f1319",
    "sel": "#2f4a85",
    "btn": "#262e3a", "btn_hover": "#2f3846", "btn_press": "#1a2029", "btn_off": "#1b212a",
    "accent": "#2f5fd0", "accent_hover": "#3a6ae0", "accent_off": "#2a3a63", "accent_fg": "#ffffff",
    "tab_off": "#1a2029", "head": "#262e3a", "trough": "#0f1319", "thumb": "#3a4455", "arrow": "#e6eaf2",
}

# cores que o código usa para dar sentido a um texto (erro, ok, destaque...): é o que muda de valor ao trocar de tema
TONES = ("fg", "muted", "red", "green", "blue")


class Palette:
    """Objeto único com as cores em uso. O resto do código lê P.bg, P.red... na hora de usar, nunca guarda a cor."""

    def __init__(self):
        self.__dict__.update(LIGHT)
        self.old = dict(LIGHT)

    def set(self, colors):
        self.old = {k: getattr(self, k) for k in LIGHT}
        self.__dict__.update(colors)

    def tone_map(self):
        """{cor do tema anterior: nome} para trocar a cor de textos que já estão na tela."""
        return {self.old[k]: k for k in TONES}


P = Palette()


# ---------------------------------------------------------------- preferência e tema do Windows
def prefs_path():
    env = os.environ.get("PORTAO_UI_PREFS")
    if env:
        return env
    base = os.environ.get("APPDATA")
    if base and sys.platform.startswith("win"):
        return os.path.join(base, "Portao", "ui.json")
    return os.path.join(os.path.expanduser("~"), ".portao_ui_prefs.json")


def load_mode():
    try:
        with open(prefs_path(), encoding="utf-8") as f:
            mode = json.load(f).get("theme", "auto")
        return mode if mode in MODES else "auto"
    except (OSError, ValueError, AttributeError):
        return "auto"


def save_mode(mode):
    if mode not in MODES:
        return False
    path = prefs_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"theme": mode}, f)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def windows_prefers_dark():
    """True se o Windows está no modo escuro para aplicativos. Em outros sistemas, ou se não der para ler: False."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def resolve(mode):
    """'auto' | 'light' | 'dark' -> 'light' | 'dark'."""
    if mode == "dark":
        return "dark"
    if mode == "light":
        return "light"
    return "dark" if windows_prefers_dark() else "light"


def apply(mode):
    """Coloca as cores do modo escolhido em P. Devolve True se as cores mudaram."""
    want = resolve(mode)
    if P.name == want:
        return False
    P.set(DARK if want == "dark" else LIGHT)
    return True


def next_mode(mode):
    return MODES[(MODES.index(mode) + 1) % len(MODES)] if mode in MODES else "auto"


# ---------------------------------------------------------------- contraste (usado nos testes)
def _lin(c):
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_color):
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
