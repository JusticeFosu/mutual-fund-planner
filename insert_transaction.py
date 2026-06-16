#!/usr/bin/env python3
"""
CLI for inserting your real transaction history into the database.

Usage examples
--------------
# Add a fund if not already registered
python insert_transaction.py add-fund --code RBF460 --name "RBC Canadian Equity Fund" --bank RBC

# Record a purchase
python insert_transaction.py buy --fund RBF460 --date 2024-01-15 --amount 5000 --units 147.06 --nav 34.00

# Record a redemption
python insert_transaction.py sell --fund RBF460 --date 2025-01-10 --amount 1000 --units 27.50 --nav 36.40

# Bulk-import from a CSV file
python insert_transaction.py import-csv transactions.csv

# List all recorded transactions
python insert_transaction.py list
"""

import argparse
import csv
import sys
from datetime import datetime

from db import get_conn, init_db


def _validate_date(s: str) -> str:
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        print(f"ERROR: date must be YYYY-MM-DD, got '{s}'")
        sys.exit(1)


def cmd_add_fund(args) -> None:
    with get_conn() as conn:
        existing = conn.execute("SELECT fund_code FROM holdings WHERE fund_code=?", (args.code,)).fetchone()
        if existing:
            print(f"Fund {args.code} already exists — skipping.")
            return
        conn.execute(
            "INSERT INTO holdings(fund_code, fund_name, bank, currency) VALUES(?,?,?,?)",
            (args.code.upper(), args.name, args.bank.upper(), args.currency.upper()),
        )
    print(f"✓ Added fund {args.code} – {args.name} [{args.bank}]")


def cmd_record_txn(txn_type: str, args) -> None:
    date = _validate_date(args.date)
    code = args.fund.upper()
    with get_conn() as conn:
        holding = conn.execute("SELECT fund_code FROM holdings WHERE fund_code=?", (code,)).fetchone()
        if not holding:
            print(f"ERROR: Fund '{code}' not in holdings table. Run 'add-fund' first.")
            sys.exit(1)
        conn.execute(
            "INSERT INTO transactions(date, fund_code, txn_type, amount_invested, units, nav_at_txn, notes) "
            "VALUES(?,?,?,?,?,?,?)",
            (date, code, txn_type, args.amount, args.units, args.nav, args.notes),
        )
    print(f"✓ Recorded {txn_type} {code}  {date}  ${args.amount:.2f}  {args.units:.4f} units")


def cmd_import_csv(args) -> None:
    """
    CSV must have columns (order flexible, headers required):
        date, fund_code, txn_type, amount_invested, units, nav_at_txn, notes

    Example row:
        2024-01-15,RBF460,Buy,5000.00,147.06,34.00,Initial purchase
    """
    inserted = 0
    skipped  = 0
    with open(args.file, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        required = {"date", "fund_code", "txn_type", "amount_invested", "units"}
        if not required.issubset(set(reader.fieldnames or [])):
            print(f"ERROR: CSV must contain columns: {required}")
            sys.exit(1)
        with get_conn() as conn:
            for row in reader:
                code = row["fund_code"].strip().upper()
                date = _validate_date(row["date"].strip())
                txn  = row["txn_type"].strip().capitalize()
                if txn not in ("Buy", "Sell"):
                    print(f"  SKIP row – txn_type must be Buy/Sell, got '{txn}'")
                    skipped += 1
                    continue
                holding = conn.execute("SELECT fund_code FROM holdings WHERE fund_code=?", (code,)).fetchone()
                if not holding:
                    print(f"  SKIP {code} – not in holdings. Add it with 'add-fund' first.")
                    skipped += 1
                    continue
                conn.execute(
                    "INSERT INTO transactions(date, fund_code, txn_type, amount_invested, units, nav_at_txn, notes) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        date, code, txn,
                        float(row["amount_invested"]),
                        float(row["units"]),
                        float(row["nav_at_txn"]) if row.get("nav_at_txn") else None,
                        row.get("notes", "").strip() or None,
                    ),
                )
                inserted += 1
    print(f"✓ Imported {inserted} transactions ({skipped} skipped).")


def cmd_list(_args) -> None:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT t.date, t.fund_code, h.fund_name, t.txn_type, t.amount_invested, t.units, t.nav_at_txn "
            "FROM transactions t JOIN holdings h ON h.fund_code=t.fund_code ORDER BY t.date, t.fund_code"
        ).fetchall()
    if not rows:
        print("No transactions recorded yet.")
        return
    print(f"\n  {'Date':<12} {'Code':<10} {'Fund':<34} {'Type':<5} {'Amount':>12} {'Units':>12} {'NAV':>10}")
    print(f"  {'─'*12} {'─'*10} {'─'*34} {'─'*5} {'─'*12} {'─'*12} {'─'*10}")
    for r in rows:
        nav_s = f"{r['nav_at_txn']:.4f}" if r['nav_at_txn'] else "—"
        print(f"  {r['date']:<12} {r['fund_code']:<10} {r['fund_name'][:34]:<34} "
              f"{r['txn_type']:<5} ${r['amount_invested']:>10,.2f} {r['units']:>12.4f} {nav_s:>10}")
    print(f"\n  {len(rows)} transaction(s)\n")


def main() -> None:
    init_db()
    parser = argparse.ArgumentParser(description="Mutual Fund Transaction Manager")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # add-fund
    p_fund = sub.add_parser("add-fund", help="Register a new fund")
    p_fund.add_argument("--code",     required=True)
    p_fund.add_argument("--name",     required=True)
    p_fund.add_argument("--bank",     required=True)
    p_fund.add_argument("--currency", default="CAD")

    # buy
    p_buy = sub.add_parser("buy", help="Record a purchase")
    for p in [p_buy]:
        p.add_argument("--fund",   required=True)
        p.add_argument("--date",   required=True, help="YYYY-MM-DD")
        p.add_argument("--amount", required=True, type=float, help="Cash invested")
        p.add_argument("--units",  required=True, type=float)
        p.add_argument("--nav",    type=float,    help="NAV on trade date")
        p.add_argument("--notes",  default=None)

    # sell
    p_sell = sub.add_parser("sell", help="Record a redemption")
    p_sell.add_argument("--fund",   required=True)
    p_sell.add_argument("--date",   required=True, help="YYYY-MM-DD")
    p_sell.add_argument("--amount", required=True, type=float, help="Cash redeemed")
    p_sell.add_argument("--units",  required=True, type=float)
    p_sell.add_argument("--nav",    type=float)
    p_sell.add_argument("--notes",  default=None)

    # import-csv
    p_csv = sub.add_parser("import-csv", help="Bulk import from CSV")
    p_csv.add_argument("file")

    # list
    sub.add_parser("list", help="List all transactions")

    args = parser.parse_args()
    dispatch = {
        "add-fund":   cmd_add_fund,
        "buy":        lambda a: cmd_record_txn("Buy",  a),
        "sell":       lambda a: cmd_record_txn("Sell", a),
        "import-csv": cmd_import_csv,
        "list":       cmd_list,
    }
    dispatch[args.cmd](args)


if __name__ == "__main__":
    main()
