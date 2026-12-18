# Garmin Unified (Garmin → Notion & Cloudflare D1)

**English** | [繁體中文](./README.zh-TW.md)

An automated Garmin Connect data synchronization and training resilience analytics pipeline writing to **Notion** (API `2025-09-03`) and **Cloudflare D1** (SQLite).

> **Origin & Attribution**: This repository was originally forked from **[chloevoyer/garmin-to-notion](https://github.com/chloevoyer/garmin-to-notion)** (MIT License preserved in [LICENSE](./LICENSE)) and extended with expanded health/wellness metrics, mental resilience / training load models (Monotony, Strain, CTL/ATL/TSB, Sleep Debt, Recovery Baselines), and dual-write backup to Cloudflare D1.

---

## ⚠️ Important Notice: Database Column Naming & Roadmap

To preserve 100% backward compatibility with existing Notion views and downstream consumers:
- **Some Cloudflare D1 tables and Notion properties currently use Traditional Chinese column names**:
  - In D1 ([sql/schema.sql](./sql/schema.sql)): `weekly_resilience_metrics`, `daily_training_load`, `daily_recovery_metrics`, and `pr_events` use **Traditional Chinese** column names (the other 7 tables use English `snake_case`).
  - In Notion ([docs/NOTION_SETUP.md](./docs/NOTION_SETUP.md)): Core sync and resilience databases use Traditional Chinese property names, while `Health Metrics` uses English property names.
- **Planned Refactoring**: Migrating all remaining Traditional Chinese D1 columns (and internal adapter layers) to unified English `snake_case` is planned for the next major version. If you are starting fresh or customizing this project, feel free to fork and adapt the column names in `src/resilience/` and `sql/schema.sql`.
- **Dashboard coupling**: The companion dashboard ([garmin-mental-resilience-dashboard](https://github.com/lijing94588/garmin-mental-resilience-dashboard)) queries these four tables **by column name**. When the columns are renamed to English `snake_case`, this repository and the dashboard will be updated together (both READMEs, the schema, and the dashboard queries). If you fork and rename columns yourself, update the dashboard's queries to match.

---

## Architecture & Pipeline Stages

The repository consolidates two pipelines executed in sequence:

```text
Garmin Connect API (Shared Token via D1 `credentials`)
   │
   ├── 1. Core Sync (`src/workflows/`)
   │      Activities, Personal Records, Daily Steps, Sleep, Health Metrics (VO2max/HRV/BMI), Wellness
   │      ──▶ Notion (6 DBs) + Cloudflare D1 (7 tables)
   │
   └── 2. Mental Resilience & Recovery (`src/resilience/notion_analysis.py`)
          Foster Monotony/Strain, Banister CTL/ATL/TSB, PR Pre-Window Patterns,
          Intensity Distribution, Running Form & EF Trends, Sleep Debt, 7d/28d HRV & RHR Baselines
          ──▶ Notion (3 DBs) + Cloudflare D1 (4 tables)
                                   │
                                   ▼  (optional, separate repository)
                       Dashboard: Cloudflare Worker reading the 4 resilience tables
                       ──▶ charts + rule-based risk level + AI summary
```

The two stages above write the data. The optional dashboard only **reads** D1 and lives in its own repository — see [Dashboard](#dashboard-optional).

---

## Prerequisites & Setup

- **Python**: `>= 3.13`
- **Package Manager**: [`uv`](https://docs.astral.sh/uv/)
- **Notion**: Integration Secret (`NOTION_TOKEN`, API version `2025-09-03`)
- **Cloudflare D1**: Account ID, Database ID, and API Token with `D1:Edit` permission

### 1. Install Dependencies
```bash
uv sync --frozen
```

### 2. Set Up Cloudflare D1 & Garmin Token
Follow **[docs/D1_SETUP.md](./docs/D1_SETUP.md)** to:
1. Create your Cloudflare D1 database and apply [sql/schema.sql](./sql/schema.sql) (creates all 11 tables).
2. Generate your Garmin OAuth token locally and push it into D1's `credentials` table:
   ```bash
   uv run python scripts/generate-garmin-token.py
   # Copy the printed JSON into .env as GARMIN_AUTH_TOKEN=...
   uv run python scripts/push-garmin-token-to-d1.py
   ```

### 3. Set Up Notion Databases
Follow **[docs/NOTION_SETUP.md](./docs/NOTION_SETUP.md)** to configure your Notion Integration and create the 9 required databases.

### 4. Configure Environment Variables
```bash
cp .env.example .env
```
Fill in `.env` with your Notion Database IDs, Cloudflare D1 credentials, `HEIGHT_CM` (e.g., `175`), and `NOTION_DATE_START` (your training history start date, e.g., `2026-06-01`).

> **Note on Environment Variable Separation**: Because `Personal Records` and `PR Events` are separate databases, keep `NOTION_PR_DB_ID` vs `NOTION_PR_EVENTS_DB_ID` distinct.

---

## Running Locally

Run the two stages in order:

```bash
# Stage 1: Core Garmin Sync
uv run python -m src.workflows.garmin-activities
uv run python -m src.workflows.personal-records
uv run python -m src.workflows.daily-steps
uv run python -m src.workflows.sleep-data
uv run python -m src.workflows.health-metrics
uv run python -m src.workflows.wellness

# Stage 2: Mental Resilience & Daily Recovery Analysis
uv run python -m src.resilience.notion_analysis
```

---

## GitHub Actions Workflows (`.github/workflows/`)

Two workflow definitions are included under `.github/workflows/` (`sync_garmin_to_notion.yml`, `notion_sync.yml`, scheduled sequentially at 20:30 and 20:45 UTC+8).

- If you only run scripts locally or host automation in a separate private repository, **disable Actions** in your public fork (`Settings → Actions → Disable actions` or remove `.github/workflows/`).
- If you enable Actions on GitHub, configure all required secrets listed in `.env.example` under `Settings → Secrets and variables → Actions`.

---

## Dashboard (optional)

**[garmin-mental-resilience-dashboard](https://github.com/lijing94588/garmin-mental-resilience-dashboard)** is a single-file Cloudflare Worker that reads the four resilience tables written by Stage 2 (`weekly_resilience_metrics`, `daily_training_load`, `daily_recovery_metrics`, `pr_events`) from the **same D1 database** and renders charts, a rule-based risk level, and an optional Workers AI summary.

- Create the tables with this repository's [sql/schema.sql](./sql/schema.sql), run Stage 2 to fill them, then deploy the dashboard against the same D1 database.
- The dashboard reads only a subset of the columns; extra columns here are ignored.
- The dashboard has no login by default — read its **Security** section (Cloudflare Access is recommended) before deploying, and never publish your deployed URL.

---

## License

MIT License — see [LICENSE](./LICENSE). Originally forked from [chloevoyer/garmin-to-notion](https://github.com/chloevoyer/garmin-to-notion).
