"""Database initialization and helper utilities."""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "portfolio.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS holdings (
                fund_code   TEXT PRIMARY KEY,
                fund_name   TEXT NOT NULL,
                bank        TEXT NOT NULL,
                currency    TEXT NOT NULL DEFAULT 'CAD',
                active      INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                date            TEXT NOT NULL,          -- ISO-8601  YYYY-MM-DD
                fund_code       TEXT NOT NULL REFERENCES holdings(fund_code),
                txn_type        TEXT NOT NULL CHECK(txn_type IN ('Buy','Sell')),
                amount_invested REAL NOT NULL,          -- cash in/out (always positive)
                units           REAL NOT NULL,          -- units bought/sold  (always positive)
                nav_at_txn      REAL,                   -- NAV on trade date (optional)
                notes           TEXT
            );

            CREATE TABLE IF NOT EXISTS daily_history (
                date        TEXT NOT NULL,
                fund_code   TEXT NOT NULL REFERENCES holdings(fund_code),
                nav         REAL NOT NULL,
                PRIMARY KEY (date, fund_code)
            );

            CREATE INDEX IF NOT EXISTS idx_txn_fund ON transactions(fund_code);
            CREATE INDEX IF NOT EXISTS idx_hist_fund ON daily_history(fund_code);

            CREATE TABLE IF NOT EXISTS saved_plans (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (date('now')),
                config_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS custom_funds (
                code        TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                avg_return  REAL NOT NULL,
                mer         REAL NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (date('now'))
            );
        """)
    print("[db] Schema ready.")


def seed_sample_data() -> None:
    """Insert demo holdings and transactions (skips if data already present)."""
    with get_conn() as conn:
        if conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0] > 0:
            return  # already seeded

        conn.executemany(
            "INSERT INTO holdings(fund_code, fund_name, bank) VALUES(?,?,?)",
            [
                ("RBF460",  "RBC Canadian Equity Fund",        "RBC"),
                ("TDB900",  "TD Canadian Money Market Fund",   "TD"),
                ("BMO116",  "BMO Balanced Fund",               "BMO"),
            ],
        )

        # Realistic sample transactions spread over ~18 months
        conn.executemany(
            """INSERT INTO transactions(date, fund_code, txn_type, amount_invested, units, nav_at_txn, notes)
               VALUES(?,?,?,?,?,?,?)""",
            [
                # RBC Canadian Equity  – lump sum + monthly SIP
                ("2024-01-15", "RBF460", "Buy", 5000.00, 147.06, 34.00, "Initial lump sum"),
                ("2024-02-15", "RBF460", "Buy",  500.00,  14.37, 34.80, "Monthly SIP"),
                ("2024-03-15", "RBF460", "Buy",  500.00,  14.12, 35.40, "Monthly SIP"),
                ("2024-04-15", "RBF460", "Buy",  500.00,  13.93, 35.90, "Monthly SIP"),
                ("2024-05-15", "RBF460", "Buy",  500.00,  13.70, 36.50, "Monthly SIP"),
                ("2024-06-15", "RBF460", "Buy",  500.00,  13.51, 37.00, "Monthly SIP"),

                # TD Money Market  – conservative cash parking
                ("2024-03-01", "TDB900", "Buy", 3000.00, 299.97,  10.001, "Cash reserve"),
                ("2024-09-01", "TDB900", "Buy", 1000.00,  99.83,  10.017, "Top-up"),

                # BMO Balanced – mid-risk core
                ("2024-06-01", "BMO116", "Buy", 4000.00, 188.68,  21.20, "Initial position"),
                ("2024-12-01", "BMO116", "Buy", 1000.00,  44.84,  22.30, "Year-end addition"),
                ("2025-03-01", "BMO116", "Buy",  500.00,  21.93,  22.80, "Q1 top-up"),
            ],
        )
    print("[db] Sample data seeded.")
