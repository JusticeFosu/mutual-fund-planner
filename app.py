"""
Flask web application for the Canadian Mutual Fund Portfolio Dashboard.
Serves the interactive frontend and exposes a JSON API for all data operations.
"""

import datetime
import json
import os
import threading
from flask import Flask, jsonify, render_template, request, abort
from db import get_conn, init_db, seed_sample_data
from scraper import fetch_nav

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


# ── Bootstrap ──────────────────────────────────────────────────────────────────
init_db()
seed_sample_data()


# ── Pages ──────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("index.html")


# ── API: funds ─────────────────────────────────────────────────────────────────
@app.route("/api/custom-funds", methods=["GET"])
def list_custom_funds():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM custom_funds ORDER BY created_at").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/custom-funds", methods=["POST"])
def add_custom_fund():
    data = request.get_json(force=True)
    code = data.get("code", "").strip().upper()
    name = data.get("name", "").strip()
    avg_return = data.get("avg_return")
    mer = data.get("mer")

    if not all([code, name, avg_return is not None, mer is not None]):
        abort(400, "Missing required fields: code, name, avg_return, mer")

    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO custom_funds(code, name, avg_return, mer) VALUES(?,?,?,?)",
            (code, name, float(avg_return), float(mer)),
        )
    return jsonify({"ok": True, "code": code}), 201


@app.route("/api/custom-funds/<code>", methods=["DELETE"])
def delete_custom_fund(code):
    with get_conn() as conn:
        conn.execute("DELETE FROM custom_funds WHERE code=?", (code.upper(),))
    return jsonify({"ok": True})


# ── API: saved plans ───────────────────────────────────────────────────────────
@app.route("/api/plans", methods=["GET"])
def list_plans():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at, config_json FROM saved_plans ORDER BY created_at DESC"
        ).fetchall()
    return jsonify([
        {**dict(r), "config": json.loads(r["config_json"])}
        for r in rows
    ])


@app.route("/api/plans", methods=["POST"])
def save_plan():
    data = request.get_json(force=True)
    name = data.get("name", "").strip()
    config = data.get("config")
    if not name or config is None:
        abort(400, "Missing name or config")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO saved_plans(name, config_json) VALUES(?,?)",
            (name, json.dumps(config)),
        )
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@app.route("/api/plans/<int:plan_id>", methods=["DELETE"])
def delete_plan(plan_id):
    with get_conn() as conn:
        conn.execute("DELETE FROM saved_plans WHERE id=?", (plan_id,))
    return jsonify({"ok": True})


# ── NAV refresh state (in-memory, single-process) ─────────────────────────────
_refresh_lock = threading.Lock()
_refresh_state = {"running": False, "results": [], "finished_at": None}


@app.route("/api/nav-status")
def nav_status():
    """Return the last known NAV date per holding and whether a refresh is running."""
    today = datetime.date.today().isoformat()
    with get_conn() as conn:
        funds = conn.execute(
            "SELECT fund_code FROM holdings WHERE active=1"
        ).fetchall()
        latest = conn.execute("""
            SELECT d.fund_code, d.date, d.nav
            FROM daily_history d
            INNER JOIN (
                SELECT fund_code, MAX(date) AS latest FROM daily_history GROUP BY fund_code
            ) m ON d.fund_code=m.fund_code AND d.date=m.latest
        """).fetchall()

    nav_map = {r["fund_code"]: {"date": r["date"], "nav": r["nav"]} for r in latest}
    stale = any(
        nav_map.get(f["fund_code"], {}).get("date") != today
        for f in funds
    )
    return jsonify({
        "running": _refresh_state["running"],
        "stale": stale,
        "today": today,
        "finished_at": _refresh_state["finished_at"],
        "results": _refresh_state["results"],
        "nav_map": nav_map,
    })


@app.route("/api/refresh-navs", methods=["POST"])
def refresh_navs():
    """Kick off a background NAV scrape for all active holdings."""
    with _refresh_lock:
        if _refresh_state["running"]:
            return jsonify({"ok": False, "message": "Refresh already in progress"}), 409
        _refresh_state["running"] = True
        _refresh_state["results"] = []
        _refresh_state["finished_at"] = None

    def _run():
        today = datetime.date.today().isoformat()
        with get_conn() as conn:
            funds = conn.execute(
                "SELECT fund_code FROM holdings WHERE active=1"
            ).fetchall()

        results = []
        for f in funds:
            code = f["fund_code"]
            nav = fetch_nav(code)
            if nav is not None:
                with get_conn() as conn:
                    conn.execute(
                        "INSERT INTO daily_history(date, fund_code, nav) VALUES(?,?,?) "
                        "ON CONFLICT(date, fund_code) DO UPDATE SET nav=excluded.nav",
                        (today, code, nav),
                    )
                results.append({"fund_code": code, "nav": nav, "ok": True})
            else:
                results.append({"fund_code": code, "nav": None, "ok": False})

        with _refresh_lock:
            _refresh_state["running"] = False
            _refresh_state["results"] = results
            _refresh_state["finished_at"] = datetime.datetime.now().strftime("%H:%M:%S")

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"ok": True, "message": "Refresh started"}), 202


# ── API: portfolio transactions (read-only summary for the dashboard) ──────────
@app.route("/api/portfolio/summary")
def portfolio_summary():
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT
                h.fund_code, h.fund_name, h.bank,
                COALESCE(SUM(CASE WHEN t.txn_type='Buy'  THEN t.units  ELSE 0 END), 0)
                - COALESCE(SUM(CASE WHEN t.txn_type='Sell' THEN t.units ELSE 0 END), 0) AS net_units,
                COALESCE(SUM(CASE WHEN t.txn_type='Buy'  THEN t.amount_invested ELSE 0 END), 0)
                - COALESCE(SUM(CASE WHEN t.txn_type='Sell' THEN t.amount_invested ELSE 0 END), 0) AS net_invested
            FROM holdings h
            LEFT JOIN transactions t ON t.fund_code = h.fund_code
            WHERE h.active = 1
            GROUP BY h.fund_code
        """).fetchall()
        nav_rows = conn.execute("""
            SELECT d.fund_code, d.nav
            FROM daily_history d
            INNER JOIN (
                SELECT fund_code, MAX(date) AS latest FROM daily_history GROUP BY fund_code
            ) m ON d.fund_code=m.fund_code AND d.date=m.latest
        """).fetchall()

    navs = {r["fund_code"]: r["nav"] for r in nav_rows}
    result = []
    for r in rows:
        nav = navs.get(r["fund_code"])
        curr_value = r["net_units"] * nav if nav else None
        result.append({
            "fund_code": r["fund_code"],
            "fund_name": r["fund_name"],
            "bank": r["bank"],
            "net_units": round(r["net_units"], 4),
            "net_invested": round(r["net_invested"], 2),
            "current_nav": nav,
            "current_value": round(curr_value, 2) if curr_value is not None else None,
            "gain_dollar": round(curr_value - r["net_invested"], 2) if curr_value is not None else None,
            "gain_pct": round((curr_value - r["net_invested"]) / r["net_invested"] * 100, 2)
                        if curr_value is not None and r["net_invested"] else None,
        })
    return jsonify(result)


# ── Run ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_ENV") == "development"
    app.run(host="0.0.0.0", port=port, debug=debug)
