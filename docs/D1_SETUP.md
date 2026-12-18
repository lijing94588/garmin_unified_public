# Cloudflare D1 Setup Guide / Cloudflare D1 資料庫建置指南

This guide explains how to create the Cloudflare D1 database, initialize all **11 tables** with [sql/schema.sql](../sql/schema.sql), obtain API credentials, and push your initial Garmin OAuth token.

本指南說明如何建立 Cloudflare D1 資料庫、執行 [sql/schema.sql](../sql/schema.sql) 建立全部 **11 張資料表**、取得 API 憑證，並寫入初始 Garmin OAuth Token。

---

## ⚠️ Important Schema Note / 資料表欄位命名說明

- **English columns (7 tables)**: `credentials`, `activities`, `sleep`, `personal_records`, `daily_steps`, `health_metrics`, `wellness`.
- **Traditional Chinese columns (4 tables)**: `weekly_resilience_metrics`, `daily_training_load`, `daily_recovery_metrics`, `pr_events`.  
  These 4 tables intentionally retain Traditional Chinese column names to match existing Notion schemas and downstream consumers. Future versions (or forks) are encouraged to migrate them to English `snake_case`.

---

## Step 1: Create a Cloudflare D1 Database / 建立 D1 資料庫

### Option A: Cloudflare Dashboard
1. Log in to **Cloudflare Dashboard** → **Workers & Pages** → **D1 SQL Database**.
2. Click **Create** and enter a database name (e.g., `garmin-unified-db`).
3. Copy the **Database ID** from the database overview page (`CLOUDFLARE_D1_DATABASE_ID`).
4. Copy your **Account ID** from the dashboard URL or right sidebar (`CLOUDFLARE_ACCOUNT_ID`).

### Option B: Wrangler CLI
```bash
npm install -g wrangler
npx wrangler login
npx wrangler d1 create garmin-unified-db
```
Save the `database_id` printed in the output.

---

## Step 2: Create All 11 Tables / 建立全部 11 張資料表

Run the consolidated schema file [sql/schema.sql](../sql/schema.sql):

```bash
# Apply to remote Cloudflare D1
npx wrangler d1 execute garmin-unified-db --remote --file=sql/schema.sql
```

> For local testing with Wrangler's local SQLite emulator, replace `--remote` with `--local`.

Verify tables were created:
```bash
npx wrangler d1 execute garmin-unified-db --remote --command="SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;"
```

---

## Step 3: Create a Cloudflare API Token / 建立 API Token

1. Go to **Cloudflare Dashboard → My Profile → API Tokens → Create Token**.
2. Choose **Create Custom Token** (or start from *Edit Cloudflare Workers* template).
3. Under **Permissions**, grant:
   - `Account` → `D1` → `Edit`
4. Under **Account Resources**, select your account.
5. Create and copy the token → set as `CLOUDFLARE_API_TOKEN` in `.env` and GitHub Secrets.

---

## Step 4: Initialize Garmin Token in D1 (`credentials` table) / 寫入 Garmin Token

The core sync workflows (`src/workflows/*`) read and refresh the shared Garmin OAuth token from D1 (`credentials` table, `key = 'garmin_auth_token'`), eliminating username/password storage in CI.

1. Run the token generator locally (supports MFA):
   ```bash
   uv run python scripts/generate-garmin-token.py
   ```
2. Copy the printed single-line JSON into `.env` as `GARMIN_AUTH_TOKEN=...`.
3. Push the token into D1:
   ```bash
   uv run python scripts/push-garmin-token-to-d1.py
   ```

Once pushed, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, and `CLOUDFLARE_D1_DATABASE_ID` are sufficient for workflows to authenticate and auto-refresh the token in D1 (`GARMIN_AUTH_TOKEN` in GitHub Secrets is only needed as an optional fallback).
