"""Command-line entry point: `pangan <command>` or `python -m pangan <command>`."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .api import PanelClient
from .fetch import fetch
from .report import build_report, render_markdown
from .store import Store

WIB = timezone(timedelta(hours=7))


def today_wib() -> date:
    return datetime.now(WIB).date()


def parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value}") from exc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pangan",
                                description="Track Indonesian food prices per province, day by day.")
    p.add_argument("--db", type=Path, default=Path("data/pangan.sqlite"), help="SQLite database")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)

    f = sub.add_parser("fetch", help="download daily prices (skips days already stored)")
    f.add_argument("--from", dest="start", type=parse_day, help="first day (default: --days before --to)")
    f.add_argument("--to", dest="end", type=parse_day, help="last day (default: today, WIB)")
    f.add_argument("--days", type=int, default=7, help="how many days back when --from is not given")
    f.add_argument("--commodity", type=int, action="append", help="commodity id (repeatable; default all)")
    f.add_argument("--refresh-days", type=int, default=2,
                   help="re-fetch the last N days even if stored, for late provincial reports")
    f.add_argument("--delay", type=float, default=1.5, help="min seconds between requests")

    r = sub.add_parser("report", help="Markdown + JSON report for one day")
    r.add_argument("--day", type=parse_day, help="report day (default: latest day in the database)")
    r.add_argument("--output", type=Path, help="Markdown file (default data/reports/pangan-<day>.md)")

    e = sub.add_parser("export", help="export stored prices as CSV")
    e.add_argument("--output", type=Path, default=Path("data/prices.csv"))
    e.add_argument("--from", dest="start", type=parse_day)
    e.add_argument("--to", dest="end", type=parse_day)

    sub.add_parser("commodities", help="list commodities stored in the database")
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store = Store(args.db)
    try:
        {"fetch": cmd_fetch, "report": cmd_report, "export": cmd_export,
         "commodities": cmd_commodities}[args.command](args, store)
    finally:
        store.close()


def cmd_fetch(args, store: Store) -> None:
    end = args.end or today_wib()
    start = args.start or end - timedelta(days=args.days - 1)
    if start > end:
        sys.exit("error: --from is after --to")
    with PanelClient(delay=args.delay) as client:
        stats = fetch(client, store, start, end, args.commodity, args.refresh_days)
    print(json.dumps({"from": start.isoformat(), "to": end.isoformat(), **stats}))


def cmd_report(args, store: Store) -> None:
    day = args.day or store.latest_day()
    if day is None:
        sys.exit("error: the database is empty; run `pangan fetch` first")
    report = build_report(store, day)
    if not report["commodities"]:
        sys.exit(f"error: no prices stored for {day}")
    output = args.output or Path("data/reports") / f"pangan-{day}.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_markdown(report), encoding="utf-8")
    output.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"report: {output}")


def cmd_export(args, store: Store) -> None:
    sql = ("SELECT p.day, c.name AS commodity, c.unit, p.province, p.price, p.reference_price, p.status "
           "FROM price p JOIN commodity c ON c.id = p.commodity_id WHERE 1=1")
    params = []
    if args.start:
        sql += " AND p.day >= ?"
        params.append(args.start.isoformat())
    if args.end:
        sql += " AND p.day <= ?"
        params.append(args.end.isoformat())
    rows = store.db.execute(sql + " ORDER BY p.day, c.name, p.province", params).fetchall()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["day", "commodity", "unit", "province", "price", "reference_price", "status"])
        w.writerows(tuple(r) for r in rows)
    print(f"{len(rows)} rows -> {args.output}")


def cmd_commodities(args, store: Store) -> None:
    for r in store.db.execute("SELECT id, name, unit FROM commodity ORDER BY name"):
        print(f"{r['id']:5}  {r['name']:40} {r['unit']}")
