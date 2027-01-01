// Portão remoto: o PC liga para cá de tempos em tempos (nada entra na rede da casa),
// manda a situação e busca os comandos que o responsável deixou pelo painel.
//
// Segredo CODIGO_ATIVACAO (criado no painel da Cloudflare): só quem o sabe liga um PC a este site.

const SESSION_SECONDS = 14 * 24 * 3600;
const COMMAND_SECONDS = 24 * 3600;   // comando que o PC não buscou nesse prazo é descartado
const WATCH_SECONDS = 45;            // painel aberto: o PC passa a perguntar mais vezes
const MAX_BODY = 600_000;
const MAX_PENDING = 20;
const MIN_ITERATIONS = 600_000;
const COOKIE = "__Host-portao";
const KINDS = ["grant", "lock", "pause", "resume", "config"];
// Opções que o painel pode mudar. O PC confere de novo: senha, chave da IA e atualização ficam só no PC.
const CONFIG_KEYS = [
  "mode", "max_unlock_minutes", "max_played_minutes_per_day", "daily_reset", "play_window_minutes", "play_windows_per_day",
  "blocked_processes", "blocked_domains", "chess", "draughts", "summary", "blocklist",
];

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const now = () => Math.floor(Date.now() / 1000);

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      ...headers,
    },
  });
}

const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha256 = async (text) => hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
const randomHex = (bytes) => hex(crypto.getRandomValues(new Uint8Array(bytes)));

/** Compara sem deixar o tempo de resposta contar quantas letras acertaram. */
async function same(a, b) {
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([a, b].map((s) => crypto.subtle.digest("SHA-256", enc.encode(s))));
  return crypto.subtle.timingSafeEqual(x, y);
}

const isHex = (s, len) => typeof s === "string" && s.length === len && /^[0-9a-f]+$/.test(s);
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

async function readBody(request) {
  if (Number(request.headers.get("Content-Length") || 0) > MAX_BODY) throw new HttpError(413, "Pedido grande demais.");
  const reader = request.body?.getReader();
  if (!reader) return {};
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY) {
      await reader.cancel();
      throw new HttpError(413, "Pedido grande demais.");
    }
    chunks.push(value);
  }
  let data;
  try {
    data = JSON.parse((await new Blob(chunks).text()) || "{}");
  } catch {
    throw new HttpError(400, "Pedido inválido.");
  }
  if (!isObject(data)) throw new HttpError(400, "Pedido inválido.");
  return data;
}

// ------------------------------------------------------------------ limite de tentativas
const WINDOW = 10 * 60;

/** Conta a tentativa antes de conferir (pedidos simultâneos não furam o limite). */
async function countAttempt(env, request, kind) {
  const who = await sha256(request.headers.get("CF-Connecting-IP") || "local");
  const since = now() - WINDOW;
  const query = env.DB.prepare(
    "SELECT COUNT(*) AS total, COALESCE(SUM(who = ?1), 0) AS mine FROM attempts WHERE kind = ?2 AND ts > ?3",
  ).bind(who, kind, since);
  const blocked = (c, extra) => c.mine >= 5 + extra || c.total >= 60 + extra;
  const wait = new HttpError(429, "Muitas tentativas. Espere 10 minutos.");
  if (blocked(await query.first(), 0)) throw wait;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM attempts WHERE ts <= ?1").bind(since),
    env.DB.prepare("INSERT INTO attempts (kind, who, ts) VALUES (?1, ?2, ?3)").bind(kind, who, now()),
  ]);
  if (blocked(await query.first(), 1)) throw wait;
  return () => env.DB.prepare("DELETE FROM attempts WHERE kind = ?1 AND who = ?2").bind(kind, who).run();
}

// ------------------------------------------------------------------ PC
async function pair(request, env) {
  const body = await readBody(request);
  const secret = String(env.CODIGO_ATIVACAO || "").trim();
  if (secret.length < 8) {
    throw new HttpError(503, "O site ainda não tem o código de ativação. Crie na Cloudflare o segredo CODIGO_ATIVACAO (8 caracteres ou mais).");
  }
  const clear = await countAttempt(env, request, "pair");
  if (!(await same(String(body.code || "").trim(), secret))) throw new HttpError(403, "Código de ativação errado.");
  const iterations = Number(body.iterations);
  if (!isHex(body.salt, 32) || !isHex(body.verifier, 64) || !Number.isInteger(iterations) || iterations < MIN_ITERATIONS || iterations > 2_000_000) {
    throw new HttpError(400, "Dados de pareamento inválidos.");
  }
  const token = randomHex(32);
  await env.DB.batch([
    env.DB.prepare("DELETE FROM sessions"),
    env.DB.prepare("DELETE FROM commands"),
    env.DB.prepare("DELETE FROM pc"),
    env.DB.prepare(
      "INSERT OR REPLACE INTO account (id, salt, iterations, verifier_hash, device_hash, created) VALUES (1, ?1, ?2, ?3, ?4, ?5)",
    ).bind(body.salt, iterations, await sha256(body.verifier), await sha256(token), now()),
  ]);
  await clear();
  return json({ ok: true, token });
}

async function requireDevice(request, env) {
  const auth = request.headers.get("Authorization") || "";
  const account = await env.DB.prepare("SELECT device_hash FROM account WHERE id = 1").first();
  if (!account || !auth.startsWith("Bearer ") || !(await same(await sha256(auth.slice(7)), account.device_hash))) {
    throw new HttpError(401, "Este PC não está mais ligado ao site. Conecte de novo pelo painel do responsável.");
  }
}

async function sync(request, env) {
  await requireDevice(request, env);
  const body = await readBody(request);
  if (!isObject(body.status) || !isObject(body.config)) throw new HttpError(400, "Pedido inválido.");
  const t = now();
  const results = Array.isArray(body.results) ? body.results.slice(0, 50) : [];
  const list = (v) => (Array.isArray(v) ? JSON.stringify(v.slice(0, 600)) : null);

  const statements = results
    .filter((r) => isObject(r) && typeof r.id === "string")
    .map((r) =>
      // um comando cancelado ou vencido que o PC já tinha executado aparece como executado
      env.DB.prepare("UPDATE commands SET status = ?1, result = ?2, done = ?3 WHERE id = ?4 AND status NOT IN ('done', 'failed')")
        .bind(r.ok ? "done" : "failed", String(r.message || "").slice(0, 600), t, r.id),
    );
  statements.push(
    env.DB.prepare("UPDATE commands SET status = 'expired', done = ?1 WHERE status = 'pending' AND created < ?2").bind(t, t - COMMAND_SECONDS),
    env.DB.prepare(
      // logs_at muda só quando o registro ou os resumos chegam: o painel não baixa tudo de novo a cada 5 s
      `INSERT INTO pc (id, seen, status, config, history, summaries, logs_at) VALUES (1, ?1, ?2, ?3, ?4, ?5, ?6)
       ON CONFLICT (id) DO UPDATE SET seen = ?1, status = ?2, config = ?3,
         history = COALESCE(?4, pc.history), summaries = COALESCE(?5, pc.summaries),
         logs_at = CASE WHEN ?4 IS NULL AND ?5 IS NULL THEN pc.logs_at ELSE ?6 END`,
    ).bind(t, JSON.stringify(body.status), JSON.stringify(body.config), list(body.history), list(body.summaries), Date.now()),
  );
  await env.DB.batch(statements);

  const [pending, pc] = await env.DB.batch([
    env.DB.prepare("SELECT id, kind, args FROM commands WHERE status = 'pending' ORDER BY created, rowid"),
    env.DB.prepare("SELECT watch_until, history IS NULL OR summaries IS NULL AS missing FROM pc WHERE id = 1"),
  ]);
  return json({
    ok: true,
    commands: pending.results.map((c) => ({ id: c.id, kind: c.kind, args: JSON.parse(c.args) })),
    watching: pc.results[0].watch_until > t,
    need_full: Boolean(pc.results[0].missing),
  });
}

async function unpair(request, env) {
  await requireDevice(request, env);
  await env.DB.batch(["account", "sessions", "commands", "pc"].map((name) => env.DB.prepare(`DELETE FROM ${name}`)));
  return json({ ok: true });
}

// ------------------------------------------------------------------ responsável (navegador)
function sessionToken(request) {
  const found = (request.headers.get("Cookie") || "").match(new RegExp(`(?:^|;\\s*)${COOKIE}=([0-9a-f]{64})`));
  return found ? found[1] : "";
}

const cookie = (value, maxAge) => `${COOKIE}=${value}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Strict`;

async function loggedIn(request, env) {
  const token = sessionToken(request);
  if (!token) return false;
  const row = await env.DB.prepare("SELECT expires FROM sessions WHERE token_hash = ?1").bind(await sha256(token)).first();
  return Boolean(row && row.expires > now());
}

async function requireLogin(request, env) {
  if (!(await loggedIn(request, env))) throw new HttpError(401, "Entre com a senha.");
}

/** Só o próprio painel pode mandar pedidos que mudam coisas (proteção contra outros sites). */
function requireSameSite(request, url) {
  if (request.headers.get("Origin") !== url.origin || request.headers.get("X-Portao-Web") !== "1") {
    throw new HttpError(403, "Pedido recusado.");
  }
}

async function login(request, env) {
  const body = await readBody(request);
  const clear = await countAttempt(env, request, "login");
  const account = await env.DB.prepare("SELECT verifier_hash FROM account WHERE id = 1").first();
  if (!account || !isHex(body.verifier, 64) || !(await same(await sha256(body.verifier), account.verifier_hash))) {
    throw new HttpError(403, "Senha errada.");
  }
  const token = randomHex(32);
  await env.DB.batch([
    env.DB.prepare("DELETE FROM sessions WHERE expires <= ?1").bind(now()),
    env.DB.prepare("INSERT INTO sessions (token_hash, expires) VALUES (?1, ?2)").bind(await sha256(token), now() + SESSION_SECONDS),
  ]);
  await clear();
  return json({ ok: true }, 200, { "Set-Cookie": cookie(token, SESSION_SECONDS) });
}

async function logout(request, env) {
  const token = sessionToken(request);
  if (token) await env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?1").bind(await sha256(token)).run();
  return json({ ok: true }, 200, { "Set-Cookie": cookie("", 0) });
}

async function panel(request, env, url) {
  await requireLogin(request, env);
  const t = now();
  const [, , pc, commands] = await env.DB.batch([
    env.DB.prepare("UPDATE pc SET watch_until = ?1 WHERE id = 1 AND watch_until < ?2").bind(t + WATCH_SECONDS, t + WATCH_SECONDS / 2),
    env.DB.prepare("UPDATE commands SET status = 'expired', done = ?1 WHERE status = 'pending' AND created < ?2").bind(t, t - COMMAND_SECONDS),
    env.DB.prepare("SELECT seen, status, config, history, summaries, logs_at FROM pc WHERE id = 1"),
    env.DB.prepare("SELECT id, created, kind, args, status, result FROM commands ORDER BY created DESC, rowid DESC LIMIT 12"),
  ]);
  const row = pc.results[0];
  const parse = (text, empty) => (text ? JSON.parse(text) : empty);
  const rev = row ? row.logs_at : 0;
  const unchanged = url.searchParams.get("rev") === String(rev);
  return json({
    ok: true,
    now: t,
    seen: row ? row.seen : 0,
    status: row ? parse(row.status, null) : null,
    config: row ? parse(row.config, null) : null,
    rev,
    ...(unchanged ? {} : { history: row ? parse(row.history, []) : [], summaries: row ? parse(row.summaries, []) : [] }),
    commands: commands.results.map((c) => ({ ...c, args: JSON.parse(c.args) })),
  });
}

function checkArgs(kind, args) {
  if (kind === "grant") {
    const minutes = Number(args.minutes);
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) throw new HttpError(400, "Escolha entre 1 e 1440 minutos.");
    return { minutes };
  }
  if (kind === "config") {
    const patch = args.config;
    if (!isObject(patch) || !Object.keys(patch).length || Object.keys(patch).some((k) => !CONFIG_KEYS.includes(k))) {
      throw new HttpError(400, "Essa opção não pode ser mudada pelo site.");
    }
    if (JSON.stringify(patch).length > 30_000) throw new HttpError(413, "Lista grande demais.");
    return { config: patch };
  }
  return {};
}

async function addCommand(request, env) {
  await requireLogin(request, env);
  const body = await readBody(request);
  if (!KINDS.includes(body.kind)) throw new HttpError(400, "Comando desconhecido.");
  const args = checkArgs(body.kind, isObject(body.args) ? body.args : {});
  const { n } = await env.DB.prepare("SELECT COUNT(*) AS n FROM commands WHERE status = 'pending'").first();
  if (n >= MAX_PENDING) throw new HttpError(429, "Há muitos comandos esperando o PC. Cancele algum antes.");
  const id = crypto.randomUUID();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM commands WHERE status != 'pending' AND created < ?1").bind(now() - 7 * 24 * 3600),
    env.DB.prepare("INSERT INTO commands (id, created, kind, args, status) VALUES (?1, ?2, ?3, ?4, 'pending')")
      .bind(id, now(), body.kind, JSON.stringify(args)),
  ]);
  return json({ ok: true, id });
}

async function cancelCommand(request, env) {
  await requireLogin(request, env);
  const body = await readBody(request);
  const done = await env.DB.prepare("UPDATE commands SET status = 'cancelled', done = ?1 WHERE id = ?2 AND status = 'pending'")
    .bind(now(), String(body.id || "")).run();
  if (!done.meta.changes) throw new HttpError(409, "Tarde demais: o PC já recebeu esse comando.");
  return json({ ok: true });
}

// ------------------------------------------------------------------ rotas
async function route(request, env, url) {
  const key = `${request.method} ${url.pathname}`;

  if (url.pathname.startsWith("/api/pc/")) {
    if (request.headers.get("Origin")) throw new HttpError(403, "Pedido recusado."); // só o programa do PC usa estas
    if (key === "POST /api/pc/pair") return pair(request, env);
    if (key === "POST /api/pc/sync") return sync(request, env);
    if (key === "POST /api/pc/unpair") return unpair(request, env);
    throw new HttpError(404, "Não encontrado.");
  }

  if (key === "GET /api/session") {
    const account = await env.DB.prepare("SELECT salt, iterations FROM account WHERE id = 1").first();
    return json({ ok: true, paired: Boolean(account), logged: await loggedIn(request, env), ...(account || {}) });
  }
  if (key === "GET /api/panel") return panel(request, env, url);
  if (request.method === "POST") {
    requireSameSite(request, url);
    if (url.pathname === "/api/login") return login(request, env);
    if (url.pathname === "/api/logout") return logout(request, env);
    if (url.pathname === "/api/command") return addCommand(request, env);
    if (url.pathname === "/api/cancel") return cancelCommand(request, env);
  }
  throw new HttpError(404, "Não encontrado.");
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    try {
      return await route(request, env, url);
    } catch (error) {
      if (error instanceof HttpError) return json({ ok: false, message: error.message }, error.status);
      console.error(JSON.stringify({ level: "error", path: url.pathname, message: String(error?.message || error) }));
      return json({ ok: false, message: "Erro interno do site." }, 500);
    }
  },
};
