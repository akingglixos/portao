-- Banco do site "Portão remoto" (Cloudflare D1). Uma família só: um PC, uma senha.
-- Aplicar no banco local de testes:  npx wrangler d1 execute portao-remoto --local --file schema.sql
CREATE TABLE IF NOT EXISTS account (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  salt TEXT NOT NULL,
  iterations INTEGER NOT NULL,
  verifier_hash TEXT NOT NULL,   -- SHA-256 do PBKDF2 da senha (a senha nunca chega aqui)
  device_hash TEXT NOT NULL,     -- SHA-256 do código secreto do PC
  created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pc (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  seen INTEGER NOT NULL,
  watch_until INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  config TEXT NOT NULL,
  history TEXT,
  summaries TEXT,
  logs_at INTEGER NOT NULL DEFAULT 0   -- quando o registro ou os resumos mudaram
);
CREATE TABLE IF NOT EXISTS commands (
  id TEXT PRIMARY KEY,
  created INTEGER NOT NULL,
  kind TEXT NOT NULL,
  args TEXT NOT NULL,
  status TEXT NOT NULL,          -- pending | done | failed | cancelled | expired
  result TEXT NOT NULL DEFAULT '',
  done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS attempts (
  kind TEXT NOT NULL,
  who TEXT NOT NULL,
  ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS attempts_kind_ts ON attempts (kind, ts);
