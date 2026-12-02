"""Download daily province prices into the store, skipping what is already there."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, timedelta

from .api import ApiError, PanelClient
from .store import Store

log = logging.getLogger("pangan")


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def fetch(client: PanelClient, store: Store, start: date, end: date,
          commodity_ids: list[int] | None = None, refresh_days: int = 2) -> Counter:
    """Fetch every (day, commodity) in [start, end] that is not stored yet.

    The last `refresh_days` days before `end` are fetched again even when stored,
    because provinces keep reporting for a day or two after the date itself.
    """
    commodities = client.commodities()
    store.save_commodities(commodities)
    wanted = [c for c in commodities if not commodity_ids or c.id in commodity_ids]
    refresh_from = end - timedelta(days=refresh_days - 1) if refresh_days > 0 else end + timedelta(days=1)

    stats = Counter()
    for day in days_between(start, end):
        for c in wanted:
            if day < refresh_from and store.has_day(day, c.id):
                stats["skipped"] += 1
                continue
            try:
                national, rows = client.province_prices(day, c.id)
            except ApiError as exc:
                log.warning("%s %s: %s", day, c.name, exc)
                stats["errors"] += 1
                continue
            store.save_day(day, c.id, national, rows)
            stats["fetched"] += 1
            stats["rows"] += len(rows)
        log.info("%s done (%s)", day, dict(stats))
    return stats
