"""Daily price report: national movers, provincial spikes, regional gaps, ceiling breaches."""

from __future__ import annotations

from datetime import date, timedelta

from .store import Store

LOOKBACK = {"1d": 1, "7d": 7, "30d": 30}
TOLERANCE_DAYS = 3  # use the nearest earlier day with data if the exact day is missing


def _pct(new: float | None, old: float | None) -> float | None:
    if not new or not old:
        return None
    return round((new - old) / old * 100, 1)


def _nearest(series: dict[str, int], target: date) -> int | None:
    for back in range(TOLERANCE_DAYS + 1):
        value = series.get((target - timedelta(days=back)).isoformat())
        if value:
            return value
    return None


def build_report(store: Store, day: date, top: int = 10) -> dict:
    db = store.db
    commodities = {r["id"]: dict(r) for r in db.execute("SELECT * FROM commodity ORDER BY id")}

    national: dict[int, dict[str, int]] = {}
    for r in db.execute("SELECT day, commodity_id, price FROM national WHERE price IS NOT NULL"):
        national.setdefault(r["commodity_id"], {})[r["day"]] = r["price"]

    def province_map(d: date) -> dict[tuple[int, int], dict]:
        rows = db.execute("SELECT * FROM price WHERE day = ?", (d.isoformat(),))
        return {(r["commodity_id"], r["province_id"]): dict(r) for r in rows}

    today = province_map(day)
    week_ago = {}
    for back in range(TOLERANCE_DAYS + 1):
        week_ago = province_map(day - timedelta(days=7 + back))
        if week_ago:
            break

    summary = []
    for cid, c in commodities.items():
        series = national.get(cid, {})
        price = series.get(day.isoformat())
        if not price:
            continue
        rows = [r for (k, _), r in today.items() if k == cid]
        summary.append({
            "commodity": c["name"], "unit": c["unit"], "price": price,
            **{f"change_{k}": _pct(price, _nearest(series, day - timedelta(days=n)))
               for k, n in LOOKBACK.items()},
            "provinces": len(rows),
            "above_reference": sum(
                1 for r in rows if r["reference_price"] and r["price"] > r["reference_price"]),
            "intervention": sum(1 for r in rows if r["status"] == "Intervensi"),
        })

    spikes = []
    for key, r in today.items():
        old = week_ago.get(key)
        change = _pct(r["price"], old["price"] if old else None)
        if change is not None:
            spikes.append({"commodity": commodities[r["commodity_id"]]["name"], "province": r["province"],
                           "price": r["price"], "week_ago": old["price"], "change_7d": change})
    spikes.sort(key=lambda s: s["change_7d"], reverse=True)

    gaps = []
    for cid, c in commodities.items():
        rows = sorted((r for (k, _), r in today.items() if k == cid), key=lambda r: r["price"])
        if len(rows) >= 2:
            lo, hi = rows[0], rows[-1]
            gaps.append({"commodity": c["name"], "cheapest": lo["province"], "cheapest_price": lo["price"],
                         "priciest": hi["province"], "priciest_price": hi["price"],
                         "ratio": round(hi["price"] / lo["price"], 2)})
    gaps.sort(key=lambda g: g["ratio"], reverse=True)

    movers = [s for s in summary if s["change_7d"] is not None]
    movers.sort(key=lambda s: s["change_7d"], reverse=True)
    return {
        "day": day.isoformat(),
        "commodities": summary,
        "national_up": [m for m in movers if m["change_7d"] > 0][:5],
        "national_down": [m for m in reversed(movers) if m["change_7d"] < 0][:5],
        "province_spikes": [s for s in spikes if s["change_7d"] > 0][:top],
        "regional_gaps": gaps[:top],
    }


def _rp(n: int | None) -> str:
    return "-" if n is None else "Rp " + f"{n:,}".replace(",", ".")


def _chg(p: float | None) -> str:
    if p is None:
        return "-"
    arrow = "▲" if p > 0 else "▼" if p < 0 else "="
    return f"{arrow} {p:+.1f}%"


def render_markdown(r: dict) -> str:
    lines = [f"# Indonesian food prices, {r['day']}", "",
             "Retail (consumer) prices from the Badan Pangan Nasional price panel. National figures are "
             "the panel's own average; changes compare with the nearest earlier day that has data.", ""]

    def movers(title, items):
        if items:
            lines.extend([f"**{title}:** " + ", ".join(
                f"{m['commodity']} {_chg(m['change_7d'])}" for m in items), ""])

    lines += ["## Week at a glance", ""]
    movers("Rising fastest (7 days)", r["national_up"])
    movers("Falling fastest (7 days)", r["national_down"])

    lines += ["## National prices", "",
              "| Commodity | Price | 1 day | 7 days | 30 days | Provinces above reference price |",
              "|---|--:|--:|--:|--:|--:|"]
    for c in r["commodities"]:
        unit = c["unit"].replace("Rp./", "/").replace("Rp/", "/").replace("Rp ", "")
        lines.append(f"| {c['commodity']} | {_rp(c['price'])} {unit} | {_chg(c['change_1d'])} | "
                     f"{_chg(c['change_7d'])} | {_chg(c['change_30d'])} | "
                     f"{c['above_reference']}/{c['provinces']} |")
    lines.append("")

    if r["province_spikes"]:
        lines += ["## Biggest provincial price jumps (7 days)", "",
                  "| Commodity | Province | Week ago | Now | Change |", "|---|---|--:|--:|--:|"]
        lines += [f"| {s['commodity']} | {s['province']} | {_rp(s['week_ago'])} | {_rp(s['price'])} | "
                  f"{_chg(s['change_7d'])} |" for s in r["province_spikes"]]
        lines.append("")

    if r["regional_gaps"]:
        lines += ["## Widest regional price gaps", "",
                  "| Commodity | Cheapest | Priciest | Priciest ÷ cheapest |", "|---|---|---|--:|"]
        lines += [f"| {g['commodity']} | {g['cheapest']} ({_rp(g['cheapest_price'])}) | "
                  f"{g['priciest']} ({_rp(g['priciest_price'])}) | {g['ratio']:.2f}× |"
                  for g in r["regional_gaps"]]
        lines.append("")
    return "\n".join(lines)
