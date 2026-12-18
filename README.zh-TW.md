# Garmin Unified（Garmin → Notion & Cloudflare D1 整合同步與分析系統）

[English](./README.md) | **繁體中文**

自動從 Garmin Connect 擷取運動、睡眠、步數、健康與生理指標，同步寫入 **Notion**（API `2025-09-03`）與 **Cloudflare D1**（SQLite），並進一步產出跑步逐圈表現與心理韌性／恢復基準線分析。

> **專案來源與致謝**：本專案最早 **Forked from [chloevoyer/garmin-to-notion](https://github.com/chloevoyer/garmin-to-notion)**（保留原 MIT 授權於 [LICENSE](./LICENSE)），後續在此基礎上擴充健康與 Wellness 指標、心理韌性與恢復面模型（`resilience`），以及 Cloudflare D1 雙寫備份。

---

## ⚠️ 重要提醒：資料庫中文欄位與後續改造說明

為了維持與既有 Notion 檢視表及外部下游專案的 100% 向後相容性，目前資料庫欄位存在中英文混用的現況：
- **部分 Cloudflare D1 資料表欄位目前為「繁體中文」**：
  - 在 [sql/schema.sql](./sql/schema.sql) 中，`weekly_resilience_metrics`、`daily_training_load`、`daily_recovery_metrics`、`pr_events` 這 **4 張資料表仍使用繁體中文欄位名稱**（其餘 7 張資料表為英文 `snake_case`）。
  - 在 Notion（見 [docs/NOTION_SETUP.md](./docs/NOTION_SETUP.md)）中，基礎同步與心理韌性資料庫使用繁體中文屬性名稱，而 `Health Metrics` 資料庫則使用英文屬性名稱。
- **後續改版計畫**：這 4 張 D1 表的繁體中文欄位預計於**下一版架構重構時統一改為英文 `snake_case`**；若您是全新使用者或準備基於此 Repo 開發，歡迎自行在下一版或 Fork 後調整 `src/resilience/` 與 `sql/schema.sql` 內的欄位命名。
- **與儀表板的連動**：配套的儀表板（[garmin-mental-resilience-dashboard](https://github.com/lijing94588/garmin-mental-resilience-dashboard)）是用「欄位名稱」查詢這 4 張表。日後欄位改為英文 `snake_case` 時，本 Repo 與儀表板會**同步修改**（兩邊的 README、schema 與儀表板的查詢語法一起更新）。如果您自行 Fork 並改了欄位名稱，請同步修改儀表板的查詢。

---

## 系統架構與兩階段流程

```text
Garmin Connect API（透過 D1 `credentials` 表共用並自動更新 Token）
   │
   ├── 1. 基礎同步 (`src/workflows/`)
   │      活動紀錄、個人紀錄 (PR)、每日步數、睡眠、健康指標 (VO2max/HRV/BMI)、Wellness 自評與準備度
   │      ──▶ Notion（6 個資料庫）+ Cloudflare D1（7 張表）
   │
   └── 2. 心理韌性與恢復面分析 (`src/resilience/notion_analysis.py`)
          Foster Monotony/Strain、Banister CTL/ATL/TSB、PR 前置訓練型態、
          強度分佈、跑姿與功率效率 (EF) 趨勢、7 日睡眠負債、HRV/靜息心率個人基準線
          ──▶ Notion（3 個資料庫）+ Cloudflare D1（4 張表）
                                   │
                                   ▼  （選用，另一個獨立 Repo）
                       儀表板：Cloudflare Worker 讀取這 4 張韌性相關資料表
                       ──▶ 圖表 + 規則式風險等級 + AI 摘要
```

以上兩個階段負責「寫入」資料；選用的儀表板只會「讀取」D1，放在獨立的 Repo——見[儀表板](#儀表板選用)。

---

## 環境需求與安裝建置

- **Python**：`>= 3.13`
- **套件管理**：[`uv`](https://docs.astral.sh/uv/)
- **Notion**：Internal Integration Secret（`NOTION_TOKEN`，採用 API `2025-09-03`）
- **Cloudflare D1**：Account ID、Database ID 與具備 `D1:Edit` 權限之 API Token

### 1. 安裝相依套件
```bash
uv sync --frozen
```

### 2. 建立 Cloudflare D1 資料庫與初始化 Garmin Token
請依照 **[docs/D1_SETUP.md](./docs/D1_SETUP.md)** 完成以下步驟：
1. 建立 D1 資料庫並執行 [sql/schema.sql](./sql/schema.sql)（一次建立全部 11 張表）。
2. 在本機產生 Garmin OAuth Token 並寫入 D1 的 `credentials` 表（排程無需存放帳號密碼）：
   ```bash
   uv run python scripts/generate-garmin-token.py
   # 將輸出的單行 JSON 貼入 .env 的 GARMIN_AUTH_TOKEN=...
   uv run python scripts/push-garmin-token-to-d1.py
   ```

### 3. 建立 Notion 資料庫
請依照 **[docs/NOTION_SETUP.md](./docs/NOTION_SETUP.md)** 設定 Notion Integration 權限與 9 個資料庫結構。

### 4. 設定 `.env` 環境變數
```bash
cp .env.example .env
```
依序填入 Notion Database ID、Cloudflare D1 連線資訊、`HEIGHT_CM`（例如 `175`）與 `NOTION_DATE_START`（請改為您實際的訓練起始日，例如 `2026-06-01`）。

> **環境變數防撞名提醒**：`Personal Records`（`NOTION_PR_DB_ID`）與 `PR Events`（`NOTION_PR_EVENTS_DB_ID`）為不同資料庫，請勿混用。

---

## 本機執行方式

依相依順序執行兩個階段：

```bash
# 第一階段：基礎同步
uv run python -m src.workflows.garmin-activities
uv run python -m src.workflows.personal-records
uv run python -m src.workflows.daily-steps
uv run python -m src.workflows.sleep-data
uv run python -m src.workflows.health-metrics
uv run python -m src.workflows.wellness

# 第二階段：心理韌性與每日恢復面分析
uv run python -m src.resilience.notion_analysis
```

---

## GitHub Actions 排程說明（`.github/workflows/`）

專案內保留兩支 Workflow 範本（`sync_garmin_to_notion.yml`、`notion_sync.yml`，分別排程於台北時間 `20:30`、`20:45` 依序執行）：

- **若此 Repo 僅作公開程式碼參考、排程維持在您的 Private Repo 執行**：請於 Public Repo 的 `Settings → Actions` 關閉 Actions（或推上公開版前自行決定是否停用）。
- **若要啟用自動排程**：請至 GitHub Repo 的 `Settings → Secrets and variables → Actions` 填入 `.env.example` 內對應的所有 Secrets。

---

## 儀表板（選用）

**[garmin-mental-resilience-dashboard](https://github.com/lijing94588/garmin-mental-resilience-dashboard)** 是單檔的 Cloudflare Worker，從**同一個 D1 資料庫**讀取第二階段寫入的 4 張表（`weekly_resilience_metrics`、`daily_training_load`、`daily_recovery_metrics`、`pr_events`），畫成圖表、規則式風險等級，以及選用的 Workers AI 摘要。

- 用本 Repo 的 [sql/schema.sql](./sql/schema.sql) 建表，執行第二階段填入資料，再把儀表板部署到同一個 D1 資料庫。
- 儀表板只讀取其中一部分欄位，這裡多出的欄位會被忽略。
- 儀表板預設沒有登入保護——部署前請務必閱讀它的「安全」一節（建議使用 Cloudflare Access），並且不要公開你部署後的網址。

---

## 授權條款

MIT License — 詳見 [LICENSE](./LICENSE)。本專案最初 Fork 自 [chloevoyer/garmin-to-notion](https://github.com/chloevoyer/garmin-to-notion)。
