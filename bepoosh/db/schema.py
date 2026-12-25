"""Tables. A new column goes in ADDED_COLUMNS, so that existing databases get it too."""

# users.consent_at, person_file and person_at are from before Telegram: read once to fill `accounts`, then unused.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, created_at REAL NOT NULL, consent_at REAL,
  phone TEXT, phone_at REAL,
  person_file TEXT, person_at REAL,
  free INTEGER NOT NULL DEFAULT 0 CHECK(free >= 0),
  balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0));
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL,
  consent_at REAL, person_file TEXT, person_at REAL);
CREATE INDEX IF NOT EXISTS accounts_user ON accounts(user_id);
CREATE TABLE IF NOT EXISTS phones(
  phone TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT, created_at REAL NOT NULL, finished_at REAL,
  charged INTEGER NOT NULL DEFAULT 0,
  cost_toman INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user_id, created_at);
CREATE TABLE IF NOT EXISTS orders(
  payload TEXT PRIMARY KEY, user_id INTEGER NOT NULL, toman INTEGER NOT NULL,
  rial INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS payments(
  charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT NOT NULL,
  rial INTEGER NOT NULL, toman INTEGER NOT NULL, provider_id TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shops(
  code TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, name TEXT NOT NULL, created_at REAL NOT NULL,
  quota INTEGER NOT NULL DEFAULT 0 CHECK(quota >= 0), expires_at REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS payouts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, toman INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS grants(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, free INTEGER NOT NULL,
  toman INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS samples(
  job_id INTEGER PRIMARY KEY, account INTEGER NOT NULL, person_file TEXT NOT NULL, garment_file TEXT NOT NULL,
  result_file TEXT NOT NULL, created_at REAL NOT NULL, agreed_at REAL, shown_at REAL);
CREATE TABLE IF NOT EXISTS shown(
  chat INTEGER NOT NULL, message_id INTEGER NOT NULL, job_id INTEGER NOT NULL, account INTEGER NOT NULL,
  sent_at REAL NOT NULL, delete_at REAL NOT NULL, PRIMARY KEY(chat, message_id));
CREATE TABLE IF NOT EXISTS looks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account INTEGER NOT NULL, result TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Columns added after the first version; added to an existing database on start.
ADDED_COLUMNS = {
    "accounts": ("person_check TEXT",),  # JSON from the first look at person_file; empty = not looked at yet
    "users": ("ref TEXT", "ref_at REAL", "blocked INTEGER NOT NULL DEFAULT 0"),
    "jobs": ("shop TEXT", "ref TEXT", "commission INTEGER NOT NULL DEFAULT 0",
             "account INTEGER",
             "liked INTEGER"),  # what the customer said about the picture: 1 good, 0 bad, empty = nothing
    "shops": ("channel INTEGER", "claim TEXT",  # unused since a shop is made for a phone number
              "owner_phone TEXT"),
    "orders": ("shop TEXT", "tries INTEGER NOT NULL DEFAULT 0"),
    "grants": ("job INTEGER",),  # the try-on whose photos were shared; empty = given by the admin
    "payments": ("ref TEXT", "commission INTEGER NOT NULL DEFAULT 0"),
}
