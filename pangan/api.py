"""Client for the public JSON API behind panelharga.badanpangan.go.id.

The dashboard loads its data from api-panelhargav2.badanpangan.go.id. Only
endpoints that the API serves without an API key are used; the endpoints that
answer "Invalid or missing API key" are left alone.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.robotparser
from dataclasses import dataclass
from datetime import date

import httpx

from . import __version__

log = logging.getLogger("pangan")

BASE = "https://api-panelhargav2.badanpangan.go.id"
AGENT_TOKEN = "pangan-tracker"
USER_AGENT = f"{AGENT_TOKEN}/{__version__} (+https://github.com/galangsigma)"
CONSUMER = 3  # level_harga_id for retail (konsumen) prices
MAX_RETRIES = 3


class ApiError(Exception):
    pass


@dataclass(frozen=True)
class Commodity:
    id: int
    name: str
    unit: str


def parse_rupiah(value) -> int | None:
    """'14.900' / 14900 / '-' / None -> 14900 or None. Zero means "no data"."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        n = int(round(value))
    else:
        digits = re.sub(r"\D", "", str(value).split(",")[0])
        if not digits:
            return None
        n = int(digits)
    return n or None


class PanelClient:
    """Sequential, rate-limited client: robots.txt checked, 429/5xx backed off."""

    def __init__(self, delay: float = 1.5, transport: httpx.BaseTransport | None = None):
        self.delay = delay
        self._last = 0.0
        self._http = httpx.Client(
            base_url=BASE,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )
        self._robots = self._load_robots()

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _load_robots(self) -> urllib.robotparser.RobotFileParser:
        rp = urllib.robotparser.RobotFileParser()
        resp = self._send("/robots.txt")
        if resp.status_code >= 500:
            rp.disallow_all = True
        elif resp.status_code >= 400:
            rp.allow_all = True
        else:
            rp.parse(resp.text.splitlines())
            crawl_delay = rp.crawl_delay(AGENT_TOKEN) or rp.crawl_delay("*")
            if crawl_delay and float(crawl_delay) > self.delay:
                self.delay = float(crawl_delay)
        return rp

    def _send(self, path: str, params: dict | None = None) -> httpx.Response:
        for attempt in range(1, MAX_RETRIES + 1):
            wait = self._last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError as exc:  # timeouts, resets, "server disconnected"
                if attempt == MAX_RETRIES:
                    raise ApiError(f"GET {path} failed: {exc}") from exc
                log.warning("GET %s failed (%s), retrying", path, exc)
                time.sleep(0 if self.delay == 0 else 2.0 ** attempt)
                continue
            log.debug("GET %s %s -> %s", path, params or "", resp.status_code)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == MAX_RETRIES:
                    raise ApiError(f"GET {path} -> {resp.status_code}")
                backoff = 5.0 * 2 ** (attempt - 1)
                log.warning("GET %s -> %s, backing off %.0fs", path, resp.status_code, backoff)
                time.sleep(backoff)
                continue
            return resp
        raise AssertionError("unreachable")

    def get_json(self, path: str, params: dict | None = None) -> dict:
        if not self._robots.can_fetch(AGENT_TOKEN, BASE + path):
            raise ApiError(f"robots.txt disallows {path}")
        resp = self._send(path, params)
        try:
            body = resp.json()
        except ValueError as exc:
            raise ApiError(f"GET {path} -> {resp.status_code}, not JSON") from exc
        if resp.status_code != 200 or body.get("status") != "success":
            raise ApiError(f"GET {path} -> {resp.status_code}: {str(body.get('message'))[:200]}")
        return body

    # --- endpoints ------------------------------------------------------------

    def commodities(self) -> list[Commodity]:
        """The consumer-price commodities the panel tracks."""
        body = self.get_json("/api/front/harga-pangan-informasi",
                             {"province_id": "", "city_id": "", "level_harga_id": CONSUMER})
        return [Commodity(int(r["id"]), r["name"].strip(), (r.get("satuan") or "").strip())
                for r in body["data"]]

    def province_prices(self, day: date, commodity_id: int) -> tuple[int | None, list[dict]]:
        """(national average, one row per province) for one commodity on one day."""
        stamp = day.strftime("%d/%m/%Y")
        body = self.get_json("/api/front/harga-peta-provinsi", {
            "period_date": f"{stamp} - {stamp}",
            "level_harga_id": CONSUMER,
            "komoditas_id": commodity_id,
        })
        national = parse_rupiah((body.get("detail") or {}).get("hargaratarata"))
        rows = []
        for r in body.get("data") or []:
            price = parse_rupiah(r.get("rata_rata_geometrik"))
            if price is None:
                continue  # province did not report that day
            rows.append({
                "province_id": int(r["province_id"]),
                "province": r["province_name"].strip(),
                "price": price,
                "reference_price": parse_rupiah(r.get("hpp_hap")),
                "status": r.get("status_map"),
            })
        return national, rows
