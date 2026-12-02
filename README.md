# indonesia-food-prices

[![CI](https://github.com/galangsigma/indonesia-food-prices/actions/workflows/ci.yml/badge.svg)](https://github.com/galangsigma/indonesia-food-prices/actions/workflows/ci.yml)

Daily retail prices of **27 staple foods in every Indonesian province**, collected into a
local SQLite database and turned into a daily report: which prices are rising fastest, where
prices jumped this week, how far apart provinces are, and how many provinces sell above the
government reference price.

```bash
pangan fetch --days 30     # download the last 30 days (only what is missing)
pangan report              # Markdown + JSON report for the latest day
pangan export              # everything as CSV for Excel, pandas or a BI tool
```

## Why

Food prices drive inflation in Indonesia, and they differ a lot between provinces. Rice,
chillies, shallots and eggs can cost far more in Papua than in Java, and a price spike in
one region often shows up days before it reaches the national average. Economists, bank
analysts, local governments and journalists follow these numbers closely.

The government publishes them on the [Panel Harga Pangan](https://panelharga.badanpangan.go.id)
dashboard of Badan Pangan Nasional (the National Food Agency), but only as a map and charts
for one commodity at a time. There is no bulk download and no history across all commodities.
This project builds that history: one row per day, commodity and province.

## Where the data comes from

The dashboard is a single-page app that loads its numbers from a JSON API at
`api-panelhargav2.badanpangan.go.id`. The endpoints were found by watching the dashboard's
network requests and reading its JavaScript bundle:

| Endpoint | Used for |
|---|---|
| `GET /api/front/harga-pangan-informasi?level_harga_id=3` | the list of consumer commodities and their units |
| `GET /api/front/harga-peta-provinsi?period_date=DD/MM/YYYY - DD/MM/YYYY&level_harga_id=3&komoditas_id=…` | price per province for one commodity, plus the national average, the reference price (HET/HAP) and the panel's status (Aman / Waspada / Intervensi) |

Things worth knowing about this API:

- A date range returns **one averaged value per province**, not a daily series, so the
  crawler asks for one day at a time.
- Provinces that have not reported yet come back with price `0`, and the dashboard then shows
  a "-100%" drop. The crawler treats `0` as missing data, never as a price.
- Provinces keep reporting for a day or two after the date, so the last two days are
  re-fetched on every run (`--refresh-days`).
- Several other endpoints answer `Unauthorized. Invalid or missing API key`. Those are access
  controlled and are **not** used, even though the dashboard itself can call them.

## Responsible use

- Checks `robots.txt` on the API host before every request (it only disallows `/login` and
  `/cms-panel`) and honours `Crawl-delay`.
- One request at a time, at least 1.5 s apart by default, with back-off on 429/5xx and on
  dropped connections.
- Honest User-Agent: `pangan-tracker/<version> (+https://github.com/galangsigma)`.
- Incremental: days already in the database are never downloaded again.

## Install

Requires Python 3.10+.

```bash
git clone https://github.com/galangsigma/indonesia-food-prices
cd indonesia-food-prices
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

## Usage

```bash
# Last 7 days (default), or any range
pangan fetch
pangan fetch --from 2026-01-01 --to 2026-03-31

# Only some commodities (ids from `pangan commodities`)
pangan fetch --days 30 --commodity 33 --commodity 32

# Report for the latest day in the database, or a given day
pangan report
pangan report --day 2026-12-01

# CSV export
pangan export --from 2026-11-01 --output data/november.csv
```

A full day is 27 requests (one per commodity), about a minute. Run `pangan fetch` once a day,
e.g. with cron or Task Scheduler, and the database grows into a complete daily history.

## The database

`data/pangan.sqlite` (gitignored):

| Table | One row per | Columns |
|---|---|---|
| `price` | day × commodity × province | `day`, `commodity_id`, `province_id`, `province`, `price`, `reference_price`, `status` |
| `national` | day × commodity | `day`, `commodity_id`, `price` (the panel's national average), `provinces` (how many reported), `fetched_at` |
| `commodity` | commodity | `id`, `name`, `unit` |

Prices are whole rupiah per unit (mostly per kg; cooking oil per litre).

## The report

`pangan report` writes `data/reports/pangan-<day>.md` and a `.json` with the same numbers:

- **Week at a glance**: the commodities rising and falling fastest nationally over 7 days
- **National prices**: price, 1/7/30-day change, and how many provinces sell above the
  reference price (HET/HAP), for all 27 commodities
- **Biggest provincial price jumps**: the largest 7-day increases for any commodity in any province
- **Widest regional price gaps**: cheapest vs priciest province per commodity

Excerpt from the real report for 2 December 2026, built from 35,080 price rows covering
38 days ([full report](docs/sample-report.md)):

> **Rising fastest (7 days):** Bawang Merah ▲ +2.1%, Telur Ayam Ras ▲ +1.5%, Kedelai Biji Kering (Impor) ▲ +1.3%
>
> **Falling fastest (7 days):** Cabai Merah Keriting ▼ -2.9%, Cabai Rawit Merah ▼ -1.6%

| Commodity | Province | Week ago | Now | Change |
|---|---|--:|--:|--:|
| Cabai Merah Keriting | Papua Selatan | Rp 75.000 | Rp 145.000 | ▲ +93.3% |
| Minyakita | Papua Selatan | Rp 15.350 | Rp 27.333 | ▲ +78.1% |
| Cabai Rawit Merah | Papua Selatan | Rp 102.500 | Rp 165.000 | ▲ +61.0% |

| Commodity | Cheapest | Priciest | Priciest ÷ cheapest |
|---|---|---|--:|
| Cabai Merah Besar | Bali (Rp 29.190) | Maluku Utara (Rp 150.000) | 5.14× |
| Cabai Merah Keriting | Bali (Rp 45.756) | Papua Selatan (Rp 145.000) | 3.17× |
| Telur Ayam Ras | Sulawesi Barat (Rp 24.213) | Papua Selatan (Rp 54.000) | 2.23× |

The 38-day backfill (1,026 requests) took about 35 minutes at the default pace, with no
errors.

## Project layout

```
pangan/
  api.py       PanelClient: robots.txt, pacing, retries, response parsing
  fetch.py     Incremental day × commodity download with refresh window
  store.py     SQLite schema and writes (one atomic snapshot per day and commodity)
  report.py    National changes, provincial spikes, regional gaps, reference breaches
  cli.py       fetch / report / export / commodities
tests/         pytest suite against a fake API (no network)
```

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

## Known limitations

- Only consumer (retail) prices. Producer prices use a different set of commodity ids and
  were left out of this version.
- Provinces with few reporting markets (often in Papua and Maluku) swing much more from day
  to day, so a large provincial jump is a signal to look closer, not proof of a price shock.
- National figures are the panel's own averages. Province figures are as reported by the
  panel, without any re-weighting.
- The API is not documented or versioned. If the dashboard changes, the endpoint or its
  parameters may change too; the tests pin down the response shape this code expects.

## License

Code: [MIT](LICENSE). The price data belongs to Badan Pangan Nasional and is published by them
as public information.
