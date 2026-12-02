import json
from datetime import date
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from pangan.api import ApiError, PanelClient, parse_rupiah
from pangan.cli import main
from pangan.fetch import fetch
from pangan.report import build_report, render_markdown
from pangan.store import Store

COMMODITIES = {"status": "success", "data": [
    {"id": 27, "name": "Beras Premium", "satuan": "Rp./Kg", "today": 0},
    {"id": 33, "name": "Cabai Rawit Merah", "satuan": "Rp./Kg", "today": 0},
]}

# (commodity, day) -> {province: price}; 0 means "did not report"
PRICES = {
    (27, "2026-11-24"): {"Aceh": 15000, "Papua": 19000},
    (27, "2026-12-01"): {"Aceh": 15100, "Papua": 19500},
    (33, "2026-11-24"): {"Aceh": 50000, "Papua": 90000},
    (33, "2026-12-01"): {"Aceh": 65000, "Papua": 0},
}
PROVINCE_IDS = {"Aceh": 1, "Papua": 33}


def peta(commodity_id: int, day: str) -> dict:
    prices = PRICES.get((commodity_id, day), {})
    reported = [p for p in prices.values() if p]
    return {
        "status": "success",
        "detail": {"hargaratarata": round(sum(reported) / len(reported)) if reported else None},
        "data": [{
            "province_id": PROVINCE_IDS[name], "province_name": name, "rata_rata_geometrik": price,
            "hpp_hap": "15.400" if commodity_id == 27 else None,
            "status_map": "Intervensi" if commodity_id == 27 and price > 15400 else "Aman",
        } for name, price in prices.items()],
    }


class FakePanel:
    def __init__(self, robots="User-agent: *\nDisallow: /login\n"):
        self.robots = robots
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        self.calls.append(url.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert request.headers["User-Agent"].startswith("pangan-tracker/")
        if url.path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        if url.path == "/api/front/harga-pangan-informasi":
            return httpx.Response(200, json=COMMODITIES)
        if url.path == "/api/front/harga-peta-provinsi":
            start, end = q["period_date"].split(" - ")
            assert start == end
            d, m, y = start.split("/")
            return httpx.Response(200, json=peta(int(q["komoditas_id"]), f"{y}-{m}-{d}"))
        return httpx.Response(404, json={"status": "error", "message": "not found"})


def client(panel=None) -> PanelClient:
    return PanelClient(delay=0, transport=httpx.MockTransport(panel or FakePanel()))


@pytest.mark.parametrize("value, expected", [
    ("14.900", 14900), (14900, 14900), (14835.6, 14836), ("Rp 1.250,50", 1250), ("-", None), (0, None),
    (None, None),
])
def test_parse_rupiah(value, expected):
    assert parse_rupiah(value) == expected


def test_province_prices_skips_unreported_provinces():
    national, rows = client().province_prices(date(2026, 12, 1), 33)
    assert national == 65000
    assert [r["province"] for r in rows] == ["Aceh"]


def test_province_prices_parses_reference_and_status():
    _, rows = client().province_prices(date(2026, 12, 1), 27)
    papua = next(r for r in rows if r["province"] == "Papua")
    assert papua == {"province_id": 33, "province": "Papua", "price": 19500,
                     "reference_price": 15400, "status": "Intervensi"}


def test_robots_disallow_is_respected():
    c = client(FakePanel(robots="User-agent: *\nDisallow: /api/\n"))
    with pytest.raises(ApiError, match="robots.txt"):
        c.commodities()


def test_fetch_is_incremental(tmp_path):
    store = Store(tmp_path / "p.sqlite")
    panel = FakePanel()
    stats = fetch(client(panel), store, date(2026, 11, 24), date(2026, 11, 24), refresh_days=0)
    assert stats["fetched"] == 2 and stats["rows"] == 4
    peta_calls = panel.calls.count("/api/front/harga-peta-provinsi")

    stats = fetch(client(panel), store, date(2026, 11, 24), date(2026, 11, 24), refresh_days=0)
    assert stats["skipped"] == 2 and stats.get("fetched", 0) == 0
    assert panel.calls.count("/api/front/harga-peta-provinsi") == peta_calls


def test_fetch_refreshes_recent_days(tmp_path):
    store = Store(tmp_path / "p.sqlite")
    fetch(client(), store, date(2026, 12, 1), date(2026, 12, 1))
    stats = fetch(client(), store, date(2026, 12, 1), date(2026, 12, 1), refresh_days=1)
    assert stats["fetched"] == 2  # re-fetched, and replaced rather than duplicated
    assert store.db.execute("SELECT COUNT(*) FROM price WHERE day = '2026-12-01'").fetchone()[0] == 3


@pytest.fixture
def filled(tmp_path):
    store = Store(tmp_path / "p.sqlite")
    fetch(client(), store, date(2026, 11, 24), date(2026, 12, 1), refresh_days=0)
    return store


def test_report_changes_spikes_and_gaps(filled):
    r = build_report(filled, date(2026, 12, 1))
    by_name = {c["commodity"]: c for c in r["commodities"]}
    assert by_name["Beras Premium"]["change_7d"] == round((17300 - 17000) / 17000 * 100, 1)
    assert by_name["Beras Premium"]["above_reference"] == 1
    assert by_name["Cabai Rawit Merah"]["change_7d"] == round((65000 - 70000) / 70000 * 100, 1)
    assert r["province_spikes"][0] == {"commodity": "Cabai Rawit Merah", "province": "Aceh",
                                       "price": 65000, "week_ago": 50000, "change_7d": 30.0}
    assert r["regional_gaps"][0]["priciest"] == "Papua"
    md = render_markdown(r)
    assert "| Beras Premium | Rp 17.300 /Kg |" in md
    assert "Rising fastest" in md and "Falling fastest" in md


def test_cli_report_and_export(filled, tmp_path, capsys):
    db = tmp_path / "p.sqlite"
    filled.close()
    out = tmp_path / "r.md"
    main(["--db", str(db), "report", "--output", str(out)])
    assert "2026-12-01" in out.read_text(encoding="utf-8")
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["day"] == "2026-12-01"
    csv_path = tmp_path / "prices.csv"
    main(["--db", str(db), "export", "--output", str(csv_path), "--from", "2026-12-01"])
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("day,commodity") and len(lines) == 1 + 3


def test_dropped_connection_is_retried():
    panel = FakePanel()
    attempts = []

    def flaky(request):
        if request.url.path == "/api/front/harga-peta-provinsi" and not attempts:
            attempts.append(1)
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return panel(request)

    c = PanelClient(delay=0, transport=httpx.MockTransport(flaky))
    national, _ = c.province_prices(date(2026, 12, 1), 27)
    assert attempts and national == 17300
