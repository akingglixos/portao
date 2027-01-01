"use strict";
// Painel do responsável. Todo texto que vem do PC entra na página por textContent (nunca como HTML).

const $ = (id) => document.getElementById(id);
const POLL_MS = 5000;
const ONLINE_SECONDS = 75;

let data = null;        // última resposta de /api/panel
let logs = { rev: null, history: [], summaries: [] };  // só vêm de novo quando mudam
let receivedAt = 0;     // relógio do navegador quando ela chegou
let timer = null;
let login = null;       // sal e repetições para a senha
let tab = "home";
let formBase = null;    // opções como estavam quando o formulário foi montado
let armed = null;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

async function api(path, body) {
  const options = { credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-Portao-Web": "1" };
    options.body = JSON.stringify(body);
  }
  let response, result;
  try {
    response = await fetch(path, options);
    result = await response.json();
  } catch {
    throw Object.assign(new Error("Sem conexão com o site. Confira a internet."), { status: 0 });
  }
  if (!response.ok || !result.ok) throw Object.assign(new Error(result.message || "Não deu certo."), { status: response.status });
  return result;
}

function show(view) {
  for (const id of ["loading", "unpaired", "login", "app"]) $(id).hidden = id !== view;
  $("logout").hidden = view !== "app";
  if (view !== "app") $("conn").textContent = "";
}

// ------------------------------------------------------------------ entrar
async function start() {
  clearTimeout(timer);
  try {
    const session = await api("/api/session");
    if (!session.paired) return show("unpaired");
    login = session;
    if (!session.logged) return showLogin();
    show("app");
    await refresh();
  } catch (error) {
    show("loading");
    $("loading").textContent = error.message + " Tentando de novo...";
    timer = setTimeout(start, POLL_MS);
  }
}

function showLogin() {
  clearTimeout(timer);
  data = null;
  logs = { rev: null, history: [], summaries: [] };
  historyKey = summariesKey = "";
  for (const id of ["usage", "history", "summaries"]) $(id).replaceChildren();
  formBase = null;
  $("options").replaceChildren();
  show("login");
  $("password").focus();
}

const toHex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");

/** A senha não sai do aparelho: vai só o resultado de uma conta demorada feita com ela. */
async function derive(password, salt, iterations) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  const bytes = new Uint8Array(salt.match(/../g).map((h) => parseInt(h, 16)));
  return toHex(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: bytes, iterations }, key, 256));
}

$("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.target.querySelector("button");
  button.disabled = true;
  $("login-msg").textContent = "";
  button.textContent = "Conferindo...";
  try {
    login = await api("/api/session");
    if (!login.paired) return show("unpaired");
    await api("/api/login", { verifier: await derive($("password").value, login.salt, login.iterations) });
    $("password").value = "";
    await start();
  } catch (error) {
    $("login-msg").textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = "Entrar";
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", {});
  } catch (error) {
    return notice(error.message, true);
  }
  showLogin();
});
$("recheck").addEventListener("click", start);

// ------------------------------------------------------------------ atualização da tela
async function refresh() {
  clearTimeout(timer);
  try {
    data = await api(`/api/panel?rev=${logs.rev ?? ""}`);
    if (data.history) logs = { rev: data.rev, history: data.history, summaries: data.summaries };
    receivedAt = Date.now();
    render();
  } catch (error) {
    if (error.status === 401) return start();
    $("conn").textContent = error.message;
  }
  if (!document.hidden) timer = setTimeout(refresh, POLL_MS);
}

document.addEventListener("visibilitychange", () => {
  if (!$("app").hidden && !document.hidden) refresh();
});

const serverNow = () => data.now + (Date.now() - receivedAt) / 1000;
const online = () => data.seen > 0 && serverNow() - data.seen < ONLINE_SECONDS;

function when(ts) {
  const d = new Date(ts * 1000);
  const time = d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? `hoje às ${time}` : `${d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })} às ${time}`;
}

function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

function render() {
  const pc = data.status;
  $("conn").textContent = !data.seen ? "Esperando o primeiro contato do PC..."
    : online() ? `PC ligado (Portão ${pc.version})` : `PC desligado ou sem internet desde ${when(data.seen)}`;
  renderState(pc);
  renderCommands();
  if (tab === "log") renderLog();
  if (tab === "opts" && !$("options").childElementCount) buildForm();
}

function renderState(pc) {
  const hero = document.querySelector(".hero");
  let label = "Sem informações ainda", time = "--", sub = "", color = "off";
  if (pc) {
    const live = online() && pc.counting;
    const left = pc.remaining - (live ? serverNow() - data.seen : 0);
    time = duration(left);
    if (pc.paused) [label, color, sub] = ["Pausado", "blue", "O tempo está guardado e os bloqueios ligados."];
    else if (pc.playing) [label, color, sub, time] = ["Jogando", "blue", "Janela de jogo aberta.", duration(pc.play_remaining)];
    else if (pc.locked) [label, color, sub] = ["Bloqueado", "red", "Sem tempo disponível."];
    else [label, color, sub] = ["Liberado", "green", pc.counting ? "Em uso." : "Tela do Windows bloqueada: o tempo não está sendo gasto."];
    if (pc.resets_at != null && pc.remaining > 0) sub += ` O que sobrar zera às ${pc.resets_at}h.`;
    if (!online()) [label, color, sub] = [`Último estado: ${label.toLowerCase()}`, "off", "Comandos ficam guardados por 24 horas até o PC ligar."];
    if (pc.last_blocked && online()) sub += ` Último bloqueio: ${pc.last_blocked}.`;
  }
  hero.className = `card hero ${color}`;
  $("state-label").textContent = label;
  $("state-time").textContent = time;
  $("state-sub").textContent = sub;
}

const KIND_NAMES = { grant: "Dar tempo", lock: "Bloquear (zerar)", pause: "Pausar", resume: "Retomar", config: "Mudar opções" };

function renderCommands() {
  $("cmd-card").hidden = !data.commands.length;
  $("commands").replaceChildren(...data.commands.map((c) => {
    const name = KIND_NAMES[c.kind] + (c.kind === "grant" ? ` (${c.args.minutes} min)` : "");
    const state = { pending: "esperando o PC...", done: c.result || "feito", failed: `não deu certo: ${c.result}`,
      cancelled: "cancelado", expired: "vencido: o PC não ligou a tempo" }[c.status];
    return el("li", {},
      el("div", { class: "grow" }, el("time", { textContent: when(c.created) }), `${name}: `,
        el("span", { class: c.status === "done" ? "ok" : c.status === "failed" ? "error" : "muted", textContent: state })),
      c.status === "pending" ? el("button", { type: "button", textContent: "Cancelar", onclick: () => cancel(c.id) }) : null);
  }));
}

const LOG_NAMES = { unlock: "Tempo", lock: "Bloqueio", pausa: "Pausa", resumo: "Resumo", config: "Opções", update: "Atualização",
  lista: "Lista", jogo: "Jogo", xadrez: "Xadrez", damas: "Damas", acesso: "Painel do responsável", bloqueio: "Programa bloqueado", sistema: "PC" };
const FILTERS = [
  ["all", "Tudo", () => true],
  ["time", "Tempo", (h) => ["unlock", "lock", "pausa"].includes(h.kind)],
  ["games", "Jogos", (h) => ["xadrez", "damas", "jogo"].includes(h.kind) || (h.kind === "unlock" && /^(xadrez|damas):/.test(h.detail))],
  ["summary", "Resumos", (h) => h.kind === "resumo" || (h.kind === "unlock" && h.detail.startsWith("resumo:"))],
  ["parent", "Responsável", (h) => ["config", "acesso"].includes(h.kind) || h.detail.startsWith("responsável")],
  ["pc", "PC", (h) => ["sistema", "update", "bloqueio", "lista"].includes(h.kind)],
];
const PAGE = 60;
let filter = "all", shown = PAGE;
let historyKey = "", summariesKey = "";

const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** "Hoje", "Ontem" ou "qua., 30/12", comparando com o dia de referência. */
function dayName(day, today) {
  const yesterday = new Date(`${today}T12:00:00`);
  yesterday.setDate(yesterday.getDate() - 1);
  if (day === today) return "Hoje";
  if (day === isoDay(yesterday)) return "Ontem";
  return new Date(`${day}T12:00:00`).toLocaleDateString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit" });
}

function renderUsage() {
  const pc = data.status;
  // o "dia" do uso vira na hora em que o tempo zera, não à meia-noite
  const today = isoDay(new Date(serverNow() * 1000 - (pc?.day_hour || 0) * 3600000));
  const usage = [...(pc?.usage || [])].reverse();
  $("usage").replaceChildren(...(usage.length ? usage.map((u) =>
    el("li", {}, el("div", { class: "grow", textContent: dayName(u.day, today) }),
      el("div", { class: "right" }, el("b", { textContent: `usou ${duration(u.used)}` }),
        el("time", { textContent: `ganhou ${duration(u.earned)}` })))) : [el("li", { class: "muted", textContent: "Sem uso registrado ainda." })]));
}

function renderHistory() {
  const today = isoDay(new Date(serverNow() * 1000));
  const key = JSON.stringify([logs.rev, filter, shown, today]);
  if (key === historyKey && $("history").childElementCount) return;
  historyKey = key;
  const matches = logs.history.filter(FILTERS.find(([id]) => id === filter)[2]);
  const rows = [];
  let lastDay = "";
  for (const x of matches.slice(0, shown)) {
    const when_ = new Date(x.ts * 1000), day = isoDay(when_);
    if (day !== lastDay) rows.push(el("li", { class: "day", textContent: dayName(day, today) }));
    lastDay = day;
    const alert = !x.ok && (x.kind === "acesso" || /falhou|reprovad|não avaliou/.test(x.detail));
    rows.push(el("li", {}, el("div", { class: "grow" },
      el("time", { textContent: `${when_.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })} · ${LOG_NAMES[x.kind] || x.kind}` }),
      el("span", { class: alert ? "detail error" : "detail", textContent: x.detail.replaceAll(" | ", "\n") }))));
  }
  $("history").replaceChildren(...(rows.length ? rows : [el("li", { class: "muted", textContent: "Nada registrado aqui." })]));
  $("more").hidden = matches.length <= shown;
}

function renderSummaries() {
  // a lista só é refeita quando muda; o resumo que está aberto continua aberto
  if (String(logs.rev) === summariesKey && $("summaries").childElementCount) return;
  summariesKey = String(logs.rev);
  const open = new Set([...$("summaries").querySelectorAll("details[open]")].map((d) => d.dataset.ts));
  $("summaries").replaceChildren(...(logs.summaries.length ? logs.summaries.map((x) => {
    const approved = x.ok !== false;
    return el("details", { "data-ts": x.ts, open: open.has(String(x.ts)) },
      el("summary", {}, el("span", { class: approved ? "ok" : "error", textContent: approved ? "Aprovado" : "Reprovado" }),
        ` · ${x.title} (${x.kind}, ${when(x.ts)})`),
      x.feedback ? el("p", { class: "muted", textContent: `Resposta da IA: ${x.feedback}` }) : null,
      el("p", { textContent: x.text }),
      ...(x.qa || []).map(([q, a]) => el("p", { textContent: `Pergunta: ${q}\nResposta: ${a}` })));
  }) : [el("p", { class: "muted", textContent: "Nenhum resumo aqui ainda. O envio dos textos pode ser desligado no PC, na aba Remoto." })]));
}

function renderLog() {
  renderUsage();
  renderHistory();
  renderSummaries();
}

$("filters").append(...FILTERS.map(([id, label]) => el("button", {
  type: "button", textContent: label, class: id === "all" ? "on" : "",
  onclick: (event) => {
    filter = id;
    shown = PAGE;
    for (const b of $("filters").children) b.classList.toggle("on", b === event.target);
    if (data) renderHistory();
  },
})));
$("more").addEventListener("click", () => {
  shown += PAGE;
  if (data) renderHistory();
});

// ------------------------------------------------------------------ comandos
let noticeTimer = null;

function notice(text, bad) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  $("notice").className = bad ? "notice bad" : "notice";
  $("notice").hidden = false;
  noticeTimer = setTimeout(() => ($("notice").hidden = true), 6000);
}

async function send(kind, args) {
  try {
    await api("/api/command", { kind, args });
    notice(online() ? "Enviado. O PC aplica em alguns segundos." : "Guardado. O PC aplica quando ligar (vale por 24 horas).");
    await refresh();
    return true;
  } catch (error) {
    if (error.status === 401) start();
    else notice(error.message, true);
    return false;
  }
}

async function cancel(id) {
  try {
    await api("/api/cancel", { id });
  } catch (error) {
    notice(error.message, true);
  }
  await refresh();
}

/** Botão que está mandando um pedido fica desligado, para um toque duplo não valer duas vezes. */
async function busy(button, work) {
  button.disabled = true;
  try {
    return await work();
  } finally {
    button.disabled = false;
  }
}

$("quick").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-min]");
  if (button) busy(button, () => send("grant", { minutes: Number(button.dataset.min) }));
});
$("grant").addEventListener("submit", (event) => {
  event.preventDefault();
  busy(event.target.querySelector("button"), async () => {
    if (await send("grant", { minutes: Number($("minutes").value) })) $("minutes").value = "";
  });
});
$("pause").addEventListener("click", (event) => busy(event.target, () => send("pause", {})));
$("resume").addEventListener("click", (event) => busy(event.target, () => send("resume", {})));

function disarm() {
  clearTimeout(armed);
  armed = null;
  $("lock").classList.remove("armed");
  $("lock").textContent = "Bloquear agora (zera o tempo)";
}

$("lock").addEventListener("click", (event) => {
  if (!armed) {
    event.target.classList.add("armed");
    event.target.textContent = "Toque de novo para zerar o tempo";
    armed = setTimeout(disarm, 5000);
    return;
  }
  disarm();
  busy(event.target, () => send("lock", {}));
});

document.querySelector("nav").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-tab]");
  if (!button) return;
  tab = button.dataset.tab;
  for (const b of document.querySelectorAll("nav button")) b.classList.toggle("on", b === button);
  for (const name of ["home", "log", "opts"]) $(`tab-${name}`).hidden = name !== tab;
  if (tab === "opts" && !changed()) $("options").replaceChildren();  // sem nada digitado, mostra o que o PC tem agora
  if (data) render();
});

// ------------------------------------------------------------------ opções
const VARIANTS = [["brazilian", "Brasileira (64 casas)"], ["standard", "Internacional (100 casas)"], ["russian", "Russa"], ["frisian", "Frísia"]];
const TIME_CLASSES = [["bullet", "Bullet"], ["blitz", "Blitz"], ["rapid", "Rápida"], ["daily", "Diária"]];
const played = (game) => [
  [`${game}.minutes_per_game`, "Jogou sem vencer soma (min)", "int", "0 = não soma"],
  [`${game}.played_min_moves`, "...só se a partida tiver (lances)", "int"],
  [`${game}.played_min_minutes`, "...e durar (min)", "int"],
];
const SECTIONS = [
  ["Geral", [
    ["mode", "Como bloquear", "select", "", [["programs", "Programas e sites da lista"], ["screen", "Tela cheia"]]],
    ["max_unlock_minutes", "Máximo de tempo guardado (min)", "int"],
    ["max_played_minutes_per_day", "Máximo por dia sem vencer (min)", "int", "0 = desligado"],
    ["daily_reset.enabled", "Zerar todo dia o tempo que sobrar", "bool"],
    ["daily_reset.hour", "Hora em que zera (0 a 23)", "int", "3 = três da manhã"],
    ["play_window_minutes", "Janela para jogar (min)", "int", "Só no modo tela cheia"],
    ["play_windows_per_day", "Janelas de jogo por dia", "int", "Só no modo tela cheia"],
  ]],
  ["Bloqueios", [
    ["blocked_processes", "Programas bloqueados (um por linha)", "lines", "ex.: discord.exe"],
    ["blocked_domains", "Sites bloqueados (um por linha)", "lines", "ex.: youtube.com"],
    ["blocklist.enabled", "Somar a lista do arquivo bloqueios.txt do GitHub", "bool"],
  ]],
  ["Xadrez (Chess.com)", [
    ["chess.enabled", "Ativar", "bool"],
    ["chess.username", "Usuário", "text"],
    ["chess.minutes_per_win", "Cada vitória soma (min)", "int"],
    ...played("chess"),
    ["chess.window_hours", "Contar partidas das últimas (h)", "int"],
    ["chess.min_moves", "Vitória: mínimo de lances", "int"],
    ["chess.rated_only", "Só partidas valendo ranking", "bool"],
    ["chess.time_classes", "Ritmos que valem", "multi", "", TIME_CLASSES],
  ]],
  ["Damas (Lidraughts)", [
    ["draughts.enabled", "Ativar", "bool"],
    ["draughts.username", "Usuário", "text"],
    ["draughts.minutes_per_win", "Cada vitória soma (min)", "int"],
    ...played("draughts"),
    ["draughts.window_hours", "Contar partidas das últimas (h)", "int"],
    ["draughts.min_moves", "Vitória: mínimo de lances", "int"],
    ["draughts.rated_only", "Contra pessoas, só valendo ranking", "bool"],
    ["draughts.allow_computer", "Vitória contra o computador vale", "bool"],
    ["draughts.min_computer_level", "Nível mínimo do computador (1 a 8)", "int"],
    ["draughts.variants", "Tipos que valem", "multi", "", VARIANTS],
  ]],
  ["Resumo", [
    ["summary.enabled", "Ativar", "bool"],
    ["summary.min_words", "Mínimo de palavras", "int"],
    ["summary.unlock_minutes", "Cada resumo aprovado soma (min)", "int"],
    ["summary.avoid_repeat_days", "Não repetir a mesma obra por (dias)", "int"],
    ["summary.age", "Idade de quem escreve", "int"],
    ["summary.followup", "A IA faz 2 perguntas antes de aprovar", "bool"],
    ["summary.block_paste", "Bloquear colar texto", "bool"],
  ]],
];

const get = (obj, path) => path.split(".").reduce((o, k) => (o ? o[k] : undefined), obj);
const inputs = new Map(); // caminho -> função que lê o valor do formulário

function buildField([path, label, type, hint, choices], value) {
  const id = "f-" + path.replace(".", "-");
  const small = hint ? el("small", { textContent: hint }) : null;
  if (type === "bool") {
    const box = el("input", { type: "checkbox", id, checked: Boolean(value) });
    inputs.set(path, () => box.checked);
    return el("label", { class: "check" }, box, el("span", { textContent: label }));
  }
  if (type === "multi") {
    const boxes = choices.map(([key]) => el("input", { type: "checkbox", value: key, checked: (value || []).includes(key) }));
    inputs.set(path, () => boxes.filter((b) => b.checked).map((b) => b.value));
    return el("fieldset", { class: "field" }, el("legend", { textContent: label }),
      ...boxes.map((box, i) => el("label", { class: "check" }, box, el("span", { textContent: choices[i][1] }))));
  }
  let control;
  if (type === "select") {
    control = el("select", { id }, ...choices.map(([key, text]) => el("option", { value: key, textContent: text })));
    control.value = value;
    inputs.set(path, () => control.value);
  } else if (type === "lines") {
    control = el("textarea", { id, value: (value || []).join("\n"), spellcheck: false, autocapitalize: "off" });
    inputs.set(path, () => control.value.split("\n").map((s) => s.trim()).filter(Boolean));
  } else if (type === "int") {
    control = el("input", { id, type: "number", inputMode: "numeric", min: "0", value: String(value) });
    inputs.set(path, () => (control.value.trim() === "" ? value : Math.max(0, Math.trunc(Number(control.value)))));
  } else {
    control = el("input", { id, type: "text", value: value || "", autocapitalize: "off", spellcheck: false });
    inputs.set(path, () => control.value.trim());
  }
  return el("div", { class: "field" }, el("label", { htmlFor: id, textContent: label }), control, small);
}

function buildForm() {
  inputs.clear();
  formBase = null;
  if (!data || !data.config) {
    return $("options").replaceChildren(el("p", { class: "card muted", textContent: "As opções aparecem depois do primeiro contato do PC." }));
  }
  const sections = SECTIONS.map(([title, fields]) => el("section", { class: "card" }, el("h2", { textContent: title }),
    ...fields.map((f) => buildField(f, get(data.config, f[0])))));
  formBase = new Map([...inputs].map(([path, read]) => [path, JSON.stringify(read())]));
  $("options").replaceChildren(...sections,
    el("p", { class: "muted small", textContent: "Senha, chave da IA e atualizações só podem ser mudadas no próprio PC." }),
    el("div", { class: "savebar" },
      el("button", { type: "button", textContent: "Descartar", onclick: () => buildForm() }),
      el("button", { type: "submit", class: "primary", textContent: "Enviar ao PC" })));
}

/** Só o que foi mexido: o resto continua como está no PC. */
function changed() {
  if (!formBase) return null;
  const patch = {};
  for (const [path, read] of inputs) {
    const value = read();
    if (JSON.stringify(value) === formBase.get(path)) continue;
    const [first, second] = path.split(".");
    if (second) (patch[first] ||= {})[second] = value;
    else patch[first] = value;
  }
  return Object.keys(patch).length ? patch : null;
}

$("options").addEventListener("submit", (event) => {
  event.preventDefault();
  const patch = changed();
  if (!patch) return notice("Nada foi mudado.");
  busy(event.target.querySelector("button[type=submit]"), async () => {
    if (await send("config", { config: patch })) {
      formBase = new Map([...inputs].map(([path, read]) => [path, JSON.stringify(read())]));
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  });
});

start();
