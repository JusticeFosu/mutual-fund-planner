#!/usr/bin/env python3
"""
Mutual Fund Portfolio Dashboard
================================
Tracks Canadian mutual funds (Fundserv), calculates returns, and projects
future growth.  Reads from / writes to a local SQLite database.

Usage:
    python main.py              # full dashboard + refresh prices
    python main.py --no-scrape  # dashboard only, use last known NAVs
    python main.py --project    # run interactive growth projection
"""

import argparse
import datetime
import logging
import sys
from typing import Optional

from db import get_conn, init_db, seed_sample_data
from scraper import fetch_nav

logging.basicConfig(
    filename="logs/portfolio.log",
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

TODAY = datetime.date.today().isoformat()

# ------------------------------------------------------------------------------
# Terminal colour helpers (graceful fallback on Windows without ANSI support)
# ------------------------------------------------------------------------------
try:
    import colorama
    colorama.init(autoreset=True)
    GREEN  = colorama.Fore.GREEN
    RED    = colorama.Fore.RED
    CYAN   = colorama.Fore.CYAN
    YELLOW = colorama.Fore.YELLOW
    BOLD   = colorama.Style.BRIGHT
    RESET  = colorama.Style.RESET_ALL
except ImportError:
    GREEN = RED = CYAN = YELLOW = BOLD = RESET = ""


# ------------------------------------------------------------------------------
# Portfolio calculations
# ------------------------------------------------------------------------------

def get_fund_positions() -> list[dict]:
    """
    Return one row per active holding with aggregated transaction data.
    """
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT
                h.fund_code,
                h.fund_name,
                h.bank,
                h.currency,
                COALESCE(SUM(CASE WHEN t.txn_type='Buy'  THEN  t.units ELSE 0 END), 0)
                - COALESCE(SUM(CASE WHEN t.txn_type='Sell' THEN t.units ELSE 0 END), 0)
                    AS net_units,
                COALESCE(SUM(CASE WHEN t.txn_type='Buy'  THEN  t.amount_invested ELSE 0 END), 0)
                - COALESCE(SUM(CASE WHEN t.txn_type='Sell' THEN t.amount_invested ELSE 0 END), 0)
                    AS net_invested
            FROM holdings h
            LEFT JOIN transactions t ON t.fund_code = h.fund_code
            WHERE h.active = 1
            GROUP BY h.fund_code
            ORDER BY h.bank, h.fund_code
        """).fetchall()
    return [dict(r) for r in rows]


def get_last_nav(fund_code: str) -> Optional[float]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT nav FROM daily_history WHERE fund_code=? ORDER BY date DESC LIMIT 1",
            (fund_code,),
        ).fetchone()
    return row["nav"] if row else None


def upsert_nav(fund_code: str, nav: float, date: str = TODAY) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO daily_history(date, fund_code, nav) VALUES(?,?,?) "
            "ON CONFLICT(date, fund_code) DO UPDATE SET nav=excluded.nav",
            (date, fund_code, nav),
        )


def refresh_prices(positions: list[dict]) -> dict[str, Optional[float]]:
    """Scrape live NAVs and store them; fall back to last known if scrape fails."""
    navs: dict[str, Optional[float]] = {}
    print(f"\n{CYAN}[{TODAY}] Refreshing NAVs from Globe and Mail...{RESET}\n")
    for pos in positions:
        code = pos["fund_code"]
        nav = fetch_nav(code)
        if nav is not None:
            upsert_nav(code, nav)
            navs[code] = nav
            print(f"  {GREEN}+{RESET}  {code:<10} NAV = {nav:>10.4f} CAD")
        else:
            fallback = get_last_nav(code)
            navs[code] = fallback
            tag = f"{fallback:.4f} (last known)" if fallback else "N/A"
            print(f"  {YELLOW}!{RESET}  {code:<10} NAV = {tag:>20} CAD  [scrape failed]")
    return navs


# ------------------------------------------------------------------------------
# Dashboard renderer
# ------------------------------------------------------------------------------

def _fmt_cad(value: float) -> str:
    return f"${value:>12,.2f}"


def _colour_return(value: float, formatted: str) -> str:
    if value >= 0:
        return f"{GREEN}{formatted}{RESET}"
    return f"{RED}{formatted}{RESET}"


def print_dashboard(positions: list[dict], navs: dict[str, Optional[float]]) -> dict:
    """Print the portfolio table and return aggregate totals."""
    col_w = [12, 34, 6, 14, 14, 14, 14, 10]
    headers = ["Fund Code", "Fund Name", "Bank", "Net Units", "Principal", "Curr. Value", "Return $", "Return %"]
    sep = "=" * sum(col_w + [len(col_w) * 3 - 1 + 4])

    print(f"\n{BOLD}{sep}{RESET}")
    print(f"{BOLD}  CANADIAN MUTUAL FUND PORTFOLIO  --  {TODAY}{RESET}")
    print(f"{BOLD}{sep}{RESET}\n")

    header_line = "  ".join(h.ljust(col_w[i]) for i, h in enumerate(headers))
    print(f"  {BOLD}{header_line}{RESET}")
    print(f"  {sep}")

    total_invested = 0.0
    total_value    = 0.0

    for pos in positions:
        code       = pos["fund_code"]
        nav        = navs.get(code)
        net_units  = pos["net_units"]
        invested   = pos["net_invested"]
        curr_value = net_units * nav if nav is not None else None

        if curr_value is not None:
            ret_dollar  = curr_value - invested
            ret_pct     = (ret_dollar / invested * 100) if invested else 0.0
            total_invested += invested
            total_value    += curr_value
            val_str  = _fmt_cad(curr_value).strip()
            ret_d_str = _colour_return(ret_dollar, f"{'$':}{ret_dollar:>+,.2f}")
            ret_p_str = _colour_return(ret_pct,    f"{ret_pct:>+.2f}%")
        else:
            val_str = ret_d_str = ret_p_str = "N/A"

        row = [
            code.ljust(col_w[0]),
            pos["fund_name"][:col_w[1]].ljust(col_w[1]),
            pos["bank"].ljust(col_w[2]),
            f"{net_units:>12.4f}  ",
            _fmt_cad(invested).strip().rjust(col_w[4]),
            val_str.rjust(col_w[5]),
            ret_d_str,
            ret_p_str,
        ]
        print("  " + "  ".join(row))

    print(f"  {sep}")

    # Totals row
    total_ret    = total_value - total_invested
    total_ret_pct = (total_ret / total_invested * 100) if total_invested else 0.0

    totals = [
        "TOTAL".ljust(col_w[0]),
        "".ljust(col_w[1]),
        "".ljust(col_w[2]),
        "".rjust(col_w[3]),
        _fmt_cad(total_invested).strip().rjust(col_w[4]),
        _fmt_cad(total_value).strip().rjust(col_w[5]),
        _colour_return(total_ret,     f"${total_ret:>+,.2f}"),
        _colour_return(total_ret_pct, f"{total_ret_pct:>+.2f}%"),
    ]
    print(f"  {BOLD}" + "  ".join(totals) + RESET)
    print(f"\n{BOLD}{sep}{RESET}\n")

    return {"total_invested": total_invested, "total_value": total_value}


# ------------------------------------------------------------------------------
# Per-fund return breakdown
# ------------------------------------------------------------------------------

def print_fund_breakdown(positions: list[dict], navs: dict[str, Optional[float]]) -> None:
    """Print a detailed return breakdown for every fund, including transaction history."""
    print(f"{BOLD}-- Per-Fund Return Breakdown ------------------------------------------{RESET}\n")
    with get_conn() as conn:
        for pos in positions:
            code = pos["fund_code"]
            nav  = navs.get(code)
            print(f"  {BOLD}{CYAN}{code}{RESET}  {pos['fund_name']}  [{pos['bank']}]")

            txns = conn.execute(
                "SELECT date, txn_type, amount_invested, units, nav_at_txn, notes "
                "FROM transactions WHERE fund_code=? ORDER BY date",
                (code,),
            ).fetchall()

            if txns:
                print(f"  {'Date':<12} {'Type':<5} {'Amount':>12} {'Units':>12} {'NAV @ Txn':>10}  Notes")
                print(f"  {'-'*12} {'-'*5} {'-'*12} {'-'*12} {'-'*10}  {'-'*20}")
                for t in txns:
                    nav_str = f"{t['nav_at_txn']:.4f}" if t['nav_at_txn'] else "--"
                    note    = (t['notes'] or "")[:22]
                    sign    = "+" if t['txn_type'] == "Buy" else "-"
                    print(f"  {t['date']:<12} {t['txn_type']:<5} "
                          f"{sign}${t['amount_invested']:>10,.2f} "
                          f"{t['units']:>12.4f} {nav_str:>10}  {note}")

            if nav is not None:
                curr  = pos["net_units"] * nav
                cost  = pos["net_invested"]
                ret_d = curr - cost
                ret_p = (ret_d / cost * 100) if cost else 0.0
                colour = GREEN if ret_d >= 0 else RED
                print(f"\n  Units held : {pos['net_units']:.4f}")
                print(f"  Current NAV: ${nav:.4f}")
                print(f"  Curr. Value: ${curr:,.2f}")
                print(f"  Principal  : ${cost:,.2f}")
                print(f"  Return     : {colour}${ret_d:+,.2f}  ({ret_p:+.2f}%){RESET}")
            else:
                print(f"  {YELLOW}  NAV unavailable -- cannot compute current return.{RESET}")
            print()


# ------------------------------------------------------------------------------
# Growth Projection Engine
# ------------------------------------------------------------------------------

def run_projection(current_value: float) -> None:
    print(f"\n{BOLD}-- Portfolio Growth Projection ----------------------------------------{RESET}\n")

    try:
        years = float(input("  Target horizon (years) [e.g. 10]: ").strip() or "10")
        rate  = float(input("  Assumed annual growth rate % [e.g. 7]: ").strip() or "7")
        monthly_contrib = float(input("  Monthly new contributions CAD [0 = none]: ").strip() or "0")
    except (ValueError, EOFError):
        print(f"  {RED}Invalid input -- skipping projection.{RESET}")
        return

    r = rate / 100

    # Future value of current lump sum
    fv_lump = current_value * ((1 + r) ** years)

    # Future value of monthly contributions (annuity)
    if monthly_contrib > 0 and r > 0:
        monthly_r = r / 12
        n_months  = int(years * 12)
        fv_annuity = monthly_contrib * (((1 + monthly_r) ** n_months - 1) / monthly_r)
    else:
        fv_annuity = monthly_contrib * years * 12

    fv_total    = fv_lump + fv_annuity
    total_added = monthly_contrib * years * 12
    total_gain  = fv_total - current_value - total_added

    sep = "-" * 52
    print(f"\n  {sep}")
    print(f"  {'PROJECTION SUMMARY':^52}")
    print(f"  {sep}")
    print(f"  {'Starting portfolio value':<34} {_fmt_cad(current_value)}")
    print(f"  {'Annual growth rate':<34} {rate:.2f}%")
    print(f"  {'Horizon':<34} {years:.0f} years")
    print(f"  {'Monthly contributions':<34} {_fmt_cad(monthly_contrib)}")
    print(f"  {sep}")
    print(f"  {'Future value (lump sum only)':<34} {_fmt_cad(fv_lump)}")
    print(f"  {'Future value (contributions)':<34} {_fmt_cad(fv_annuity)}")
    print(f"  {BOLD}{'Projected total value':<34} {_fmt_cad(fv_total)}{RESET}")
    print(f"  {'Total new capital added':<34} {_fmt_cad(total_added)}")
    print(f"  {GREEN}{'Total investment gains':<34} {_fmt_cad(total_gain)}{RESET}")
    print(f"  {sep}\n")

    # Year-by-year schedule
    print(f"  {'Year':<6} {'Portfolio Value':>16}  {'Cumul. Added':>14}  {'Gain':>14}")
    print(f"  {'-'*6} {'-'*16}  {'-'*14}  {'-'*14}")
    for yr in range(1, int(years) + 1):
        fv_l = current_value * ((1 + r) ** yr)
        if monthly_contrib > 0 and r > 0:
            mr   = r / 12
            nm   = yr * 12
            fv_a = monthly_contrib * (((1 + mr) ** nm - 1) / mr)
        else:
            fv_a = monthly_contrib * yr * 12
        total    = fv_l + fv_a
        added    = monthly_contrib * yr * 12
        gain     = total - current_value - added
        col      = GREEN if gain >= 0 else RED
        print(f"  {yr:<6} ${total:>14,.2f}  ${added:>13,.2f}  {col}${gain:>+13,.2f}{RESET}")
    print()


# ------------------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Canadian Mutual Fund Portfolio Tracker")
    parser.add_argument("--no-scrape", action="store_true", help="Skip live NAV refresh; use last known prices")
    parser.add_argument("--project",   action="store_true", help="Run interactive growth projection after dashboard")
    args = parser.parse_args()

    # Bootstrap
    init_db()
    seed_sample_data()

    positions = get_fund_positions()
    if not positions:
        print("No active holdings found. Add funds via the insert_transaction CLI.")
        sys.exit(0)

    if args.no_scrape:
        navs = {pos["fund_code"]: get_last_nav(pos["fund_code"]) for pos in positions}
        print(f"\n{YELLOW}[--no-scrape] Using cached NAVs.{RESET}")
    else:
        navs = refresh_prices(positions)

    totals = print_dashboard(positions, navs)
    print_fund_breakdown(positions, navs)

    if args.project or input("  Run growth projection? [y/N]: ").strip().lower() == "y":
        run_projection(totals["total_value"])


if __name__ == "__main__":
    main()
