"""Teste de ponta a ponta do acesso remoto: site rodando local + serviço do Portão + navegador de verdade.

Não roda junto dos outros testes. Em um terminal, dentro de site/ (banco local limpo):
    npx wrangler d1 execute portao-remoto --local --persist-to /tmp/e2e --file schema.sql
    npx wrangler dev --local --port 8787 --persist-to /tmp/e2e --var CODIGO_ATIVACAO:codigo-de-teste
Em outro (precisa do pacote playwright e de um Chrome):
    python tests/site_e2e.py [pasta_para_capturas]
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from playwright.sync_api import expect, sync_playwright  # noqa: E402
from test_all import FakeAI, FakeOps  # noqa: E402

from portao import remote  # noqa: E402
from portao.core import Store  # noqa: E402
from portao.guard import Guard  # noqa: E402

SITE = os.environ.get("SITE", "http://127.0.0.1:8787")
CODE, PASSWORD = "codigo-de-teste", "senha-do-site-boa"
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
failed = 0


def check(cond, msg):
    global failed
    print(("OK    " if cond else "FALHOU ") + msg)
    failed += 0 if cond else 1


def wait(cond, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return cond()


def call(path, body=None, headers=None, method=None):
    req = urllib.request.Request(SITE + path, data=None if body is None else json.dumps(body).encode(),
                                 headers=headers or {}, method=method or ("GET" if body is None else "POST"))
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


d = tempfile.mkdtemp()
store = Store(d)
store.set_password("senha-forte")
store.update_config({"chess": {"username": "kid"}, "blocked_domains": ["youtube.com"], "ai": {"api_key": "sk-segredo"}})
store.log("unlock", True, "vitória no xadrez: +30 min")
store.keep_summary("livro", "O Pequeno Príncipe <img src=x onerror=alert(1)>", "Era uma vez um piloto. <script>alert(2)</script>",
                   [("O que a raposa ensina?", "A cativar.")])
guard = Guard(store, ops=FakeOps(), ai=FakeAI(), hosts_path=os.path.join(d, "hosts"))

code, session = call("/api/session")
check(code == 200 and session["ok"], "site local responde")

try:
    guard.link.pair(SITE, "codigo-errado", PASSWORD)
    check(False, "código errado recusado")
except remote.RemoteError as e:
    check(e.code == 403, f"código de ativação errado é recusado ({e})")
guard.link.pair(SITE, CODE, PASSWORD)
guard.link.set_send_summaries(True)
check(bool(store.config["remote"]["token"]), "PC conectado")


def loop():
    while True:
        guard.tick()
        time.sleep(1)


threading.Thread(target=loop, daemon=True).start()
threading.Thread(target=guard.link.run, daemon=True).start()
check(wait(lambda: guard.link.last_ok > 0), f"primeiro contato ({guard.link.error})")

# pedidos que não deveriam passar
H = {"Content-Type": "application/json"}
check(call("/api/panel")[0] == 401, "painel sem entrar: recusado")
check(call("/api/command", {"kind": "grant", "args": {"minutes": 5}}, H)[0] == 403, "comando sem cabeçalho do painel: recusado")
check(call("/api/command", {"kind": "grant", "args": {"minutes": 5}}, {**H, "Origin": "https://mal.exemplo", "X-Portao-Web": "1"})[0] == 403,
      "comando vindo de outro site: recusado")
check(call("/api/command", {"kind": "grant", "args": {"minutes": 5}}, {**H, "Origin": SITE, "X-Portao-Web": "1"})[0] == 401,
      "comando sem entrar: recusado")
check(call("/api/pc/sync", {"status": {}, "config": {}}, {**H, "Authorization": "Bearer " + "0" * 64})[0] == 401,
      "PC falso: recusado")
check(call("/api/pc/sync", {"status": {}, "config": {}}, {**H, "Origin": SITE})[0] == 403, "navegador nas rotas do PC: recusado")

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=shutil.which("google-chrome") or None)
    context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="pt-BR")
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "status of 4" not in m.text and problems.append(m.text))
    page.on("dialog", lambda dlg: (problems.append("abriu alerta: " + dlg.message), dlg.dismiss()))

    def shot(name, full=True):
        if SHOTS:
            page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=full)

    page.goto(SITE)
    page.wait_for_selector("#login:visible")
    shot("1-entrar")
    page.fill("#password", "senha-errada-123")
    page.click("#login button")
    expect(page.locator("#login-msg")).to_contain_text("Senha errada", timeout=30000)
    check(True, "senha errada mostra aviso")
    page.fill("#password", PASSWORD)
    page.click("#login button")
    page.wait_for_selector("#app:visible", timeout=30000)
    expect(page.locator("#state-label")).to_have_text("Bloqueado", timeout=30000)
    check("PC ligado" in page.text_content("#conn"), "entrou e mostra o PC ligado e bloqueado")
    cookies = context.cookies()
    check(len(cookies) == 1 and cookies[0]["httpOnly"] and cookies[0]["secure"] and cookies[0]["sameSite"] == "Strict",
          "cookie protegido")

    page.click("#quick button[data-min='30']")
    check(wait(lambda: store.remaining() > 1750), "dar 30 min chega ao PC")
    expect(page.locator("#state-label")).to_have_text("Liberado", timeout=30000)
    expect(page.locator("#commands")).to_contain_text("Somei 30 min", timeout=30000)
    check(True, "painel mostra liberado e a resposta do PC")
    shot("2-inicio")
    page.click("#pause")
    check(wait(lambda: store.state["paused"]), "pausar chega ao PC")
    page.click("#resume")
    check(wait(lambda: not store.state["paused"]), "retomar chega ao PC")
    page.fill("#minutes", "7")
    page.click("#grant button")
    check(wait(lambda: store.remaining() > 2150), "outro valor de tempo")
    page.click("#lock")
    time.sleep(1.5)
    check(store.remaining() > 0, "um toque só não zera")
    page.click("#lock")
    check(wait(lambda: store.remaining() == 0), "dois toques zeram o tempo")

    page.click("nav button[data-tab='log']")
    page.wait_for_selector("#summaries summary")
    page.click("#summaries summary")
    check("Aprovado" in page.text_content("#summaries summary"), "resumo marcado como aprovado")
    expect(page.locator("#usage")).to_contain_text("Hoje")
    check("usou" in page.text_content("#usage") and "ganhou" in page.text_content("#usage"), "uso por dia")
    page.click("#filters button:text-is('Responsável')")
    parent = page.text_content("#history")
    check("liberação pelo site" in parent and "vitória no xadrez" not in parent, "filtro Responsável")
    page.click("#filters button:text-is('Jogos')")
    expect(page.locator("#history")).not_to_contain_text("liberação pelo site")
    page.click("#filters button:text-is('Tudo')")
    again = page.evaluate("""async () => {
        const first = await (await fetch('/api/panel')).json();
        return await (await fetch('/api/panel?rev=' + first.rev)).json();
    }""")
    check("history" not in again and "status" in again, "registro sem mudança não é baixado de novo")
    check("<script>" in page.text_content("#summaries"), "texto da criança aparece como texto, não como página")
    check(page.locator("#summaries img, #summaries script").count() == 0, "nenhum HTML injetado")
    time.sleep(6)
    check(page.locator("#summaries details[open]").count() == 1, "resumo aberto não fecha sozinho")
    shot("3-registro")

    page.click("nav button[data-tab='opts']")
    page.wait_for_selector("#f-chess-minutes_per_win")
    shot("4-opcoes")
    page.click("#options button[type=submit]")
    expect(page.locator("#notice")).to_contain_text("Nada foi mudado")
    page.fill("#f-chess-minutes_per_win", "12")
    page.fill("#f-blocked_domains", "youtube.com\ntiktok.com")
    page.check("#options input[value='russian']")
    page.uncheck("#f-daily_reset-enabled")
    time.sleep(6)  # a atualização automática não pode apagar o que está sendo digitado
    check(page.input_value("#f-chess-minutes_per_win") == "12", "formulário não é sobrescrito")
    page.click("#options button[type=submit]")
    check(wait(lambda: store.config["chess"]["minutes_per_win"] == 12), "opções chegam ao PC")
    check(store.config["blocked_domains"] == ["youtube.com", "tiktok.com"], "lista de sites atualizada")
    check("russian" in store.config["draughts"]["variants"], "caixas de marcar")
    check(store.config["daily_reset"] == {"enabled": False, "hour": 3}, "opção de zerar por dia muda pelo site")
    page.click("nav button[data-tab='log']")
    expect(page.locator("#history")).to_contain_text("mudou pelo site", timeout=30000)
    check("Zerar por dia: ligado: sim → não" in page.text_content("#history"), "registro diz o que mudou")
    shot("3b-registro-depois")
    page.click("nav button[data-tab='opts']")
    check(store.config["ai"]["api_key"] == "sk-segredo" and store.config["chess"]["username"] == "kid", "o resto não mudou")

    # PC desligado: o comando espera e pode ser cancelado
    real_send, guard.link.send = guard.link.send, lambda *a: (_ for _ in ()).throw(remote.RemoteError("desligado"))
    time.sleep(1)
    page.click("nav button[data-tab='home']")
    page.click("#quick button[data-min='15']")
    page.wait_for_selector("#commands button")
    shot("5-esperando", full=False)
    page.click("#commands button")
    expect(page.locator("#commands")).to_contain_text("cancelado", timeout=30000)
    guard.link.send = real_send
    guard.link.wake.set()
    time.sleep(3)
    check(store.remaining() == 0, "comando cancelado não é executado")

    page.emulate_media(color_scheme="dark")
    shot("6-escuro")
    page.set_viewport_size({"width": 320, "height": 700})
    for name in ("home", "log", "opts"):
        page.click(f"nav button[data-tab='{name}']")
        check(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"tela estreita sem rolagem de lado ({name})")
    page.click("#logout")
    page.wait_for_selector("#login:visible")
    check(context.cookies() == [], "sair apaga o acesso")
    check(not problems, f"sem erros no navegador {problems}")
    browser.close()

# limite de tentativas (fica por último: trava este computador por 10 minutos)
codes = [call("/api/login", {"verifier": "0" * 64}, {**H, "Origin": SITE, "X-Portao-Web": "1"})[0] for _ in range(8)]
check(codes[-1] == 429 and codes.count(403) <= 5, f"muitas senhas erradas travam ({codes})")

guard.link.wake.set()
check(guard.link.unpair(), "desconectar avisa o site")
check(call("/api/session")[1]["paired"] is False, "site fica vazio")
shutil.rmtree(d, ignore_errors=True)
print(f"\n{failed} falha(s)")
sys.exit(1 if failed else 0)
