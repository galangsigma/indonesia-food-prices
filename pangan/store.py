"""SQLite storage: one row per (day, commodity, province)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from .api import Commodity

SCHEMA = """
CREATE TABLE IF NOT EXISTS commodity (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL,
    unit  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price (
    day              TEXT NOT NULL,     -- YYYY-MM-DD
    commodity_id     INTEGER NOT NULL REFERENCES commodity(id),
    province_id      INTEGER NOT NULL,
    province         TEXT NOT NULL,
    price            INTEGER NOT NULL,  -- rupiah per unit
    reference_price  INTEGER,           -- government ceiling/reference (HET/HAP), if set
    status           TEXT,              -- Aman / Waspada / Intervensi, as the panel labels it
    PRIMARY KEY (day, commodity_id, province_id)
);
CREATE TABLE IF NOT EXISTS national (
    day           TEXT NOT NULL,
    commodity_id  INTEGER NOT NULL REFERENCES commodity(id),
    price         INTEGER,              -- the panel's national average
    provinces     INTEGER NOT NULL,     -- provinces that reported
    fetched_at    TEXT NOT NULL,
    PRIMARY KEY (day, commodity_id)
);
"""


class Store:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def save_commodities(self, items: list[Commodity]) -> None:
        self.db.executemany(
            "INSERT OR REPLACE INTO commodity (id, name, unit) VALUES (?, ?, ?)",
            [(c.id, c.name, c.unit) for c in items],
        )
        self.db.commit()

    def has_day(self, day: date, commodity_id: int) -> bool:
        row = self.db.execute("SELECT 1 FROM national WHERE day = ? AND commodity_id = ?",
                              (day.isoformat(), commodity_id)).fetchone()
        return row is not None

    def save_day(self, day: date, commodity_id: int, national: int | None, rows: list[dict]) -> None:
        """Replace one (day, commodity) snapshot atomically."""
        d = day.isoformat()
        with self.db:
            self.db.execute("DELETE FROM price WHERE day = ? AND commodity_id = ?", (d, commodity_id))
            self.db.executemany(
                "INSERT INTO price VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(d, commodity_id, r["province_id"], r["province"], r["price"], r["reference_price"],
                  r["status"]) for r in rows],
            )
            self.db.execute(
                "INSERT OR REPLACE INTO national VALUES (?, ?, ?, ?, ?)",
                (d, commodity_id, national, len(rows),
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )

    def latest_day(self) -> date | None:
        row = self.db.execute("SELECT MAX(day) FROM national WHERE provinces > 0").fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else None
