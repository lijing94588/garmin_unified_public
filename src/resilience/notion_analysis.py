# -*- coding: utf-8 -*-
"""
notion_analysis.py — 從 Notion 的「Activity」資料庫抓取指定日期範圍的活動資料，
套用 training_load_psychology.py 既有的分析邏輯（訓練單調度/壓力、PR前訓練型態、
強度分佈自我調節、跑姿趨勢、功率效率、CTL/ATL/TSB），結果印在終端機，並且
把分析結果同步到 Weekly、Daily 與其他選用的 Notion 資料庫。

┌─────────────────────────────────────────────────────────────────┐
│ ★ 本機手動執行時，要改日期範圍，改下面這兩行就好 ★                    │
└─────────────────────────────────────────────────────────────────┘

DATE_START 建議固定不動（你的訓練紀錄起點），因為 CTL/ATL/TSB 這類模型需要
連續的長期歷史資料才會準確，每次都從同一個起點算到「現在」，而不是只抓最近
幾天的零星資料。

DATE_END 預設會自動抓「今天」（不管是本機手動執行還是 GitHub Actions 排程
執行，行為一致），確保你每次看到的都是最新資料。如果你想固定分析到某個
過去的日期（例如比對「上個月底」的狀態），把下面 NOTION_DATE_END_OVERRIDE
改成想要的日期字串即可；留空（None）就是用今天。
"""

import os
import math
import sys
import datetime
from pathlib import Path
import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env", override=True)  # 先載入 .env，讓日期與資料庫設定都能被環境變數覆寫
# ⚠️ override=True：python-dotenv預設「不會」覆蓋shell/系統裡已經存在的同名
# 環境變數（load_dotenv()預設override=False）。如果你的PowerShell session
# 之前手動set過、或系統環境變數剛好有同名的NOTION_DATE_START/NOTION_DATE_END，
# 不加override=True的話.env裡改的值會被silently忽略，看起來就像「改了.env
# 卻沒有生效」。加上override=True確保.env永遠是最終依據。

TAIWAN_TZ = datetime.timezone(datetime.timedelta(hours=8))


def now_taiwan() -> datetime.datetime:
    """回傳現在的台灣時間（UTC+8），不管實際跑在哪個時區的機器上都一致。
    本機執行時系統時區通常剛好是台灣時間，但GitHub Actions runner預設是UTC，
    直接用datetime.now()會讓「執行時間」欄位在排程執行時跟本機執行時差8小時，
    所以統一用這個函式取得固定台灣時區的時間。"""
    return datetime.datetime.now(TAIWAN_TZ)


# ⚠️ 用 os.environ.get("KEY") or 預設值，而不是 os.environ.get("KEY", 預設值)：
# .env裡如果把某個變數留空（例如 NOTION_DATE_END= 後面不接值），
# python-dotenv還是會把它載入成環境變數，只是值是空字串""——這種情況下
# os.environ.get("KEY", 預設值) 會回傳空字串本身（因為key確實「存在」），
# 不會退回預設值，之後拿空字串去 datetime.date.fromisoformat("") 就會
# 直接丟 ValueError。改用 `or` 寫法，空字串跟None都會正確落到預設值。
DATE_START = os.environ.get("NOTION_DATE_START") or "2026-06-01"   # 手動修改起始日期 (YYYY-MM-DD)

# 想固定分析到某個過去日期時，把這裡改成 "YYYY-MM-DD"；平常留 None 就會自動用今天
NOTION_DATE_END_OVERRIDE = None
#NOTION_DATE_END_OVERRIDE = "2026-08-31"

DATE_END = os.environ.get("NOTION_DATE_END") or NOTION_DATE_END_OVERRIDE or now_taiwan().date().isoformat()


# ----------------------------------------------------------------------
# 以下不用每次改，除非你的 Notion「Activity」資料庫欄位名稱跟這裡不一樣
# ----------------------------------------------------------------------

import pandas as pd
from notion_client import Client

from src.resilience.training_load_psychology import (
    compute_weekly_monotony_strain,
    analyze_pr_context,
    compute_intensity_distribution,
    compute_running_form_trend,
    analyze_form_after_high_strain,
    compute_power_efficiency_trend,
    compute_ctl_atl_tsb,
    parse_pace_to_sec_per_km,
)
from src.resilience.recovery_daily import (
    build_daily_recovery, summarize_recovery_week, RECOVERY_COLUMNS,
    RECOVERY_WEEKLY_FIELDS, RECOVERY_WEEKLY_NUMBER_FIELDS, RECOVERY_WEEKLY_TEXT_FIELDS,
    recovery_daily_lookup, RECOVERY_DAILY_FIELDS, RECOVERY_DAILY_NUMBER_FIELDS,
    RECOVERY_DAILY_SELECT_FIELDS,
)
from src.resilience.wellness_analysis import (
    compute_recovery_after_high_strain,
    compute_load_sleep_relationship,
    compute_rest_day_recovery,
    compute_sleep_debt_accumulation,
    compute_sleep_debt_series,
    evaluate_sleep_debt,
)
# ----------------------------------------------------------------------
# Cloudflare D1（選用的第二個寫入目的地，schema完全比照Notion三個資料庫）
# ----------------------------------------------------------------------
# ⚠️ 設計原則：D1同步是「選用、獨立」的第二個寫入目的地。
# - 沒有設定CLOUDFLARE_*這三個環境變數時，get_d1_config()回傳None，
#   sync_weekly_and_daily_to_notion()看到None就完全跳過D1，不影響Notion
#   那邊原本的行為。
# - D1寫入成功或失敗，都不影響Notion那邊的同步結果，兩邊互不影響、各自
#   獨立累計成功/失敗筆數、各自印出warning——這是刻意的設計決定。
# - 建表（CREATE TABLE）不在這裡做：schema由專案根目錄的
#   notion_analysis_d1_schema.sql 用`wrangler d1 execute`手動執行一次，
#   這支程式只負責upsert資料，不會在執行時嘗試建表或改schema。

D1_API_URL_TEMPLATE = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{database_id}/query"
)

# 跟notion_analysis_d1_schema.sql裡的欄位、順序完全對應，新增/修改欄位時
# 兩邊要一起改，不然upsert的INSERT語句會跟實際schema對不起來。
D1_WEEKLY_TABLE = "weekly_resilience_metrics"
D1_DAILY_TABLE = "daily_training_load"
D1_PR_TABLE = "pr_events"
D1_RECOVERY_TABLE = "daily_recovery_metrics"

D1_WEEKLY_COLUMNS = [
    "週結束日期", "日期", "週總負荷", "週平均日負荷", "Monotony", "Strain",
    "風險評語", "本週訓練次數", "本週PR次數", "Easy佔比", "Moderate佔比", "Hard佔比", "未分類佔比",
    "Hard後接Easy比例", "Monotony風險門檻", "Strain風險門檻",
    "垂直比變化", "步頻變化", "EF變化", "垂直振幅變化", "觸地時間變化", "步幅長度變化",
    "垂直比評語", "步頻評語", "EF評語", "週末CTL", "週末ATL", "週末TSB", "週末TSB狀態評語",
    "訓練分佈評語", "跑姿佐證評語", "HRV佐證評語",
    "跑步平均心率", "跑步平均配速", "跑步距離", "跑步時間",
    "跑步心率解耦平均", "跑步HR漂移平均", "跑步MRS平均", "跑步心率效率斜率",
    "跑步恢復負擔變化", "跑步恢復負擔比", "跑步訓練頻率CV", "跑步訓練次數",
    "睡眠分析樣本天數", "高負荷日次夜睡眠平均", "低負荷日次夜睡眠平均",
    "睡眠負荷差異", "睡眠負荷關聯評語", "恢復日樣本數", "訓練日樣本數", "恢復日評語",
    "本週睡眠負債小時", "本週平均睡眠時數", "睡眠負債評語",
    *RECOVERY_WEEKLY_FIELDS,
    "更新時間",
]

D1_DAILY_COLUMNS = [
    "日期", "當日訓練負荷", "CTL_體能", "ATL_疲勞", "TSB_狀態", "狀態評語",
    "當日睡眠負債小時", "近7日平均睡眠時數", "睡眠負債評語",
    *RECOVERY_DAILY_FIELDS,
    "更新時間",
]

# 每日恢復面資料表（Wellness + Sleep + Health Metrics 合併），欄位來源是
# recovery_daily.RECOVERY_COLUMNS，再加上寫入時間。
D1_RECOVERY_COLUMNS = RECOVERY_COLUMNS + ["更新時間"]

D1_PR_COLUMNS = [
    "PR日期", "活動名稱", "PR前訓練頻率", "PR前平均日負荷",
    "PR前Monotony", "全期基準Monotony", "相對基準變化",
]


class D1Config:
    """封裝一次D1連線需要的三個值，避免每個函式都要重複傳三個參數。"""

    def __init__(self, account_id: str, database_id: str, api_token: str):
        self.account_id = account_id
        self.database_id = database_id
        self.api_token = api_token
        self.url = D1_API_URL_TEMPLATE.format(account_id=account_id, database_id=database_id)


def get_d1_config():
    """從環境變數讀取Cloudflare D1連線設定。三個環境變數只要缺一個，就
    回傳None，代表這個選用功能沒有啟用——呼叫端看到None會直接跳過整段
    D1同步，不印錯誤、不中斷，行為跟Wellness/Sleep/PR這些選填資料庫一致。"""
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    database_id = os.environ.get("CLOUDFLARE_D1_DATABASE_ID")
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not (account_id and database_id and api_token):
        return None
    return D1Config(account_id, database_id, api_token)


def d1_query(config: D1Config, sql: str, params: list = None) -> list:
    """對D1送出一次SQL query（D1 HTTP API一次呼叫=一個SQL statement）。
    回傳結果列表（INSERT/UPDATE通常是空list，只有SELECT才會有實際資料列）。
    任何HTTP層級錯誤（連線失敗、401/403權限不足）或D1自己回報的SQL錯誤
    都會直接丟例外，由呼叫端決定怎麼處理——目前設計是每一列upsert各自
    try/except，不讓單一列失敗中斷整批（見sync_weekly_and_daily_to_notion()）。"""
    resp = httpx.post(
        config.url,
        headers={
            "Authorization": f"Bearer {config.api_token}",
            "Content-Type": "application/json",
        },
        json={"sql": sql, "params": params or []},
        timeout=30.0,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success"):
        raise RuntimeError(f"D1查詢失敗：{data.get('errors')}")
    # D1 REST API的回傳格式是：
    # {"success": true, "result": [{"results": [...], "success": true, "meta": {...}}]}
    result = data.get("result") or []
    return result[0].get("results", []) if result else []


def _to_d1_value(v):
    """D1走JSON傳輸，NaN、numpy純量這些JSON不接受或D1不認得的型態都要
    先轉換——邏輯跟_is_missing()/_number_props()是同一個道理：None/NaN
    一律轉成None（D1會存成SQL的NULL），numpy純量（例如numpy.float64）
    轉成原生Python型態再送出。"""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    # pandas的缺值（pd.NA / NaT）不是float，JSON序列化會直接報錯，一併轉成None
    if v is pd.NA or v is pd.NaT:
        return None
    if hasattr(v, "item"):
        v = v.item()
    return v


_D1_COLUMN_CACHE = {}
_D1_MISSING_WARNED = set()


def get_d1_table_columns(config: D1Config, table: str):
    """查D1表目前實際有哪些欄位（PRAGMA table_info），結果快取在記憶體。
    查詢失敗就回傳None，呼叫端會退回「照原本欄位清單全寫」的行為。"""
    key = (config.database_id, table)
    if key not in _D1_COLUMN_CACHE:
        try:
            rows = d1_query(config, f'PRAGMA table_info("{table}")')
            _D1_COLUMN_CACHE[key] = {r["name"] for r in rows} or None
        except Exception:
            _D1_COLUMN_CACHE[key] = None
    return _D1_COLUMN_CACHE[key]


def _d1_upsert_row(config: D1Config, table: str, col_names: list, row: dict, key_column: str) -> None:
    """通用的D1 upsert邏輯：`INSERT ... ON CONFLICT(key) DO UPDATE SET`，
    對應Notion那邊upsert_notion_row()「同一個key有就更新、沒有就新增」的
    語意，只是這裡用SQL原生支援的ON CONFLICT一次處理，不需要像Notion API
    那樣先query一次再決定create或update。

    row字典裡這張表沒有的多餘欄位會被忽略（只取col_names清單裡定義的
    欄位），row裡缺少的欄位會寫入NULL。表本身不在這裡建立——schema由
    notion_analysis_d1_schema.sql手動執行一次，這裡假設表已經存在，不存
    在的話INSERT會直接失敗並拋出例外，由呼叫端的try/except接住。"""
    # ⚠️ 只寫D1表裡「真的存在」的欄位：新增欄位後如果忘了ALTER TABLE，
    # 以前會整列INSERT失敗（400 Bad Request），現在改成跳過缺的欄位、其餘照寫，
    # 並印一次警告附上要執行的ALTER TABLE指令。
    existing = get_d1_table_columns(config, table)
    if existing:
        missing = [c for c in col_names if c not in existing]
        if missing:
            warn_key = (config.database_id, table)
            if warn_key not in _D1_MISSING_WARNED:
                _D1_MISSING_WARNED.add(warn_key)
                print(f"  ⚠️ D1表 {table} 缺少這些欄位，本次先跳過（請執行下列指令補欄位）：")
                for c in missing:
                    col_type = "TEXT" if c.endswith("評語") else "REAL"
                    print(f'     npx wrangler d1 execute <D1名稱> --remote --command="ALTER TABLE {table} ADD COLUMN {c} {col_type}"')
            col_names = [c for c in col_names if c in existing]
    placeholders = ", ".join("?" for _ in col_names)
    quoted_cols = ", ".join(f'"{name}"' for name in col_names)
    update_clause = ", ".join(
        f'"{name}" = excluded."{name}"' for name in col_names if name != key_column
    )
    sql = (
        f'INSERT INTO "{table}" ({quoted_cols}) VALUES ({placeholders}) '
        f'ON CONFLICT("{key_column}") DO UPDATE SET {update_clause}'
    )
    params = [_to_d1_value(row.get(name)) for name in col_names]
    d1_query(config, sql, params)


def upsert_weekly_row(config: D1Config, row: dict) -> None:
    """把一週的資料upsert進D1的weekly_resilience_metrics表。row用的是
    跟write_weekly_metrics_row()完全同一份字典，不需要另外轉換。

    ⚠️ Notion那邊的「日期」欄位是寫入時才用week_key額外生成的Date型態
    （方便Notion圖表用），row字典本身不包含「日期」這個key；D1是純
    關聯式資料庫不需要Title/Date分開存，但schema仍保留「日期」欄位方便
    之後查詢排序，這裡沒有的話就直接補成跟「週結束日期」一樣的值。"""
    if row.get("日期") is None:
        row = {**row, "日期": row.get("週結束日期")}
    _d1_upsert_row(config, D1_WEEKLY_TABLE, D1_WEEKLY_COLUMNS, row, key_column="週結束日期")


def upsert_daily_row(config: D1Config, row: dict) -> None:
    """把一天的資料upsert進D1的daily_training_load表，row沿用跟
    write_daily_load_row()相同的字典。"""
    _d1_upsert_row(config, D1_DAILY_TABLE, D1_DAILY_COLUMNS, row, key_column="日期")


def upsert_recovery_row(config: D1Config, row: dict) -> None:
    """把一天的恢復面資料upsert進D1的daily_recovery_metrics表。"""
    _d1_upsert_row(config, D1_RECOVERY_TABLE, D1_RECOVERY_COLUMNS, row, key_column="日期")


def upsert_pr_row(config: D1Config, row: dict) -> None:
    """把一筆PR事件upsert進D1的pr_events表，row沿用跟
    write_pr_event_row()相同的字典。"""
    _d1_upsert_row(config, D1_PR_TABLE, D1_PR_COLUMNS, row, key_column="PR日期")

# Notion 屬性名稱對照表：key是我們程式內部用的名稱，
# value是 (你的Notion資料庫裡實際的屬性名稱, Notion屬性類型)
#
# ⚠️ 如果你的 Notion「Activity」資料庫欄位命名跟這裡不一樣，
#    只要改這個字典的第一個值（屬性名稱字串）就好，其他程式碼不用動。
#    常見的 Notion 屬性類型：title / rich_text / number / select /
#    status / checkbox / date
PROPERTY_MAP = {
    "活動名稱":   ("活動名稱", "title"),
    "日期":      ("日期", "date"),
    "訓練負荷":   ("訓練負荷", "number"),
    "個人紀錄":   ("個人紀錄", "checkbox"),   # 如果你的Notion裡是Yes/No的Select而不是勾選框，把type改成 "select"
    "有氧":      ("有氧", "number"),
    "無氧":      ("無氧", "number"),
    "訓練效果":   ("訓練效果", "select"),
    "活動類型":   ("活動類型", "select"),
    "距離":      ("距離", "number"),
    "平均心率":   ("平均心率", "number"),
    "垂直振幅":   ("垂直振幅", "number"),
    "觸地時間":   ("觸地時間", "number"),
    "垂直比":    ("垂直比", "number"),
    "步頻":      ("步頻", "number"),
    "步幅長度":   ("步幅長度", "number"),
    "平均功率":   ("平均功率", "number"),
    # 平均配速假設存成文字格式(如"8:47 min/km")，如果你的Notion是存成
    # 數字(例如直接存秒數)，把type改成"number"並調整pages_to_dataframe()
    # 裡對應的轉換邏輯
    "平均配速":   ("平均配速", "rich_text"),
}

# Wellness資料庫欄位對照（依你提供的實際schema）
WELLNESS_PROPERTY_MAP = {
    "日期":      ("日期", "date"),
    "HRV":      ("HRV", "number"),
    "恢復評分":   ("恢復評分", "number"),
    "Body Battery": ("Body Battery", "number"),
    "睡眠評分":   ("睡眠評分", "number"),
    "靜息心率":   ("靜息心率", "number"),
    "壓力程度":   ("壓力程度", "select"),
    # 以下三個是主觀/建議類欄位，只用在每日恢復面總表（recovery_daily），
    # 原本的Wellness分析函式不會用到。選項文字原樣保存，不做數值換算。
    "疲勞程度":   ("疲勞程度", "select"),
    "肌肉痠痛":   ("肌肉痠痛", "select"),
    "今日建議狀態": ("今日建議狀態", "select"),
}

# 壓力分數分級對照（統一為 0-50低 / 51-75中 / 76-100高），用區間中點代表數值，
# 方便跟其他連續數值一起做趨勢比較。「未知」沒有對應數值。
STRESS_LEVEL_TO_SCORE = {"低": 25.0, "中": 63.0, "高": 88.0}

# Sleep資料庫欄位對照。⚠️「醒來日期」是Date型態，代表睡醒當天的日期，
# 但睡眠主要發生在「前一晚」——例如8/31晚上睡到9/1早上醒來，醒來日期會
# 是9/1，但這場睡眠對應的是8/31那天訓練後的恢復狀況。做「訓練負荷→
# 次夜睡眠品質」分析時，會把醒來日期減1天，換算成「訓練當晚」的日期。
SLEEP_PROPERTY_MAP = {
    "醒來日期":   ("醒來日期", "date"),
    "睡眠總分":   ("睡眠總分", "number"),
    "持續時間(h)": ("持續時間(h)", "number"),
    "夜間HRV":   ("夜間HRV", "number"),
    "Body Battery恢復量": ("Body Battery恢復量", "number"),
}

# Sleep資料庫的「完整細節」欄位對照，只用在每日恢復面總表（recovery_daily）。
# 跟上面SLEEP_PROPERTY_MAP分開：舊的分析函式吃的是「醒來日期-1天」的訓練當晚
# 日期；恢復面總表要的是「醒來日期」本身（見recovery_daily.py開頭說明）。
SLEEP_DETAIL_PROPERTY_MAP = {
    "醒來日期":   ("醒來日期", "date"),
    "睡眠總分":   ("睡眠總分", "number"),
    "持續時間(h)": ("持續時間(h)", "number"),
    "夜間HRV":   ("夜間HRV", "number"),
    "Body Battery恢復量": ("Body Battery恢復量", "number"),
    "HRV狀態":   ("HRV狀態", "rich_text"),
    "靜止心率":   ("靜止心率", "number"),
    "深層睡眠(h)": ("深層睡眠(h)", "number"),
    "REM(h)":    ("REM(h)", "number"),
    "淺層睡眠(h)": ("淺層睡眠(h)", "number"),
    "清醒/睡不安穩(h)": ("清醒/睡不安穩(h)", "number"),
    "平均血氧飽和度": ("平均血氧飽和度", "number"),
    "最低血氧飽和度": ("最低血氧飽和度", "number"),
    "平均呼吸速率": ("平均呼吸速率", "number"),
    "平均睡眠壓力": ("平均睡眠壓力", "number"),
    "皮膚溫度差異(°C)": ("皮膚溫度差異(°C)", "number"),
}

# Health Metrics資料庫欄位對照（依你提供的實際schema）。
# 賽事預測（Race5K等）跟乳酸閾值配速是文字欄位，這裡先不收。
HEALTH_METRICS_PROPERTY_MAP = {
    "日期":      ("Date", "date"),
    "HRV(avg)":  ("HRV(avg)", "number"),
    "HRV.avg(7 days)": ("HRV.avg(7 days)", "number"),
    "HRV(status)": ("HRV(status)", "rich_text"),
    "Vo2max":    ("Vo2max", "number"),
    "EnduranceScore": ("EnduranceScore", "number"),
    "Weight(kg)": ("Weight(kg)", "number"),
    "LactateThresholdHR": ("LactateThresholdHR", "number"),
}

# 跑步週分析資料庫欄位對照。這些是每週跑步衍生指標，會依 Week End
# 對齊到 Weekly Resilience Metrics，不會覆蓋原本的訓練負荷模型欄位。
RUNNING_WEEKLY_PROPERTY_MAP = {
    "週分析結束日": ("Week End", "date"),
    "跑步平均心率": ("Avg HR", "number"),
    "跑步平均配速": ("Avg Pace min/km", "number"),
    "跑步距離": ("Distance km", "number"),
    "跑步時間": ("Duration min", "number"),
    "跑步心率解耦平均": ("HR Decoupling Avg %", "number"),
    "跑步HR漂移平均": ("HR Drift Avg %", "number"),
    "跑步MRS平均": ("MRS Avg %", "number"),
    "跑步心率效率斜率": ("HR Efficiency Slope", "number"),
    "跑步恢復負擔變化": ("Recovery Burden Change", "number"),
    "跑步恢復負擔比": ("Recovery Burden Ratio", "number"),
    "跑步訓練頻率CV": ("Training Frequency CV", "number"),
    "跑步訓練次數": ("Training Sessions", "number"),
}


def get_notion_client() -> Client:
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        print("找不到 NOTION_TOKEN，請確認 .env 檔案有設定")
        sys.exit(1)
    return Client(auth=token, notion_version="2025-09-03")


def _extract_value(properties: dict, notion_name: str, prop_type: str):
    prop = properties.get(notion_name)
    if prop is None:
        return None

    if prop_type == "title":
        arr = prop.get("title", [])
        return arr[0]["plain_text"] if arr else None
    if prop_type == "rich_text":
        arr = prop.get("rich_text", [])
        return arr[0]["plain_text"] if arr else None
    if prop_type == "number":
        return prop.get("number")
    if prop_type == "select":
        sel = prop.get("select")
        return sel["name"] if sel else None
    if prop_type == "status":
        st = prop.get("status")
        return st["name"] if st else None
    if prop_type == "checkbox":
        return prop.get("checkbox", False)
    if prop_type == "date":
        d = prop.get("date")
        return d["start"] if d else None
    return None


def resolve_data_source_id(client: Client, database_id: str) -> str:
    """2025-09-03版Notion API把「查詢資料」的對象從database改成data_source
    （一個database底下可以有多個data_source，一般單一資料表的database只有一個）。
    這裡自動用database_id去查出對應的data_source_id，你只需要在.env設定
    database_id就好，不用額外去Notion介面找data_source_id。"""
    db = client.databases.retrieve(database_id=database_id)
    data_sources = db.get("data_sources", [])
    if not data_sources:
        print(f"這個資料庫（{database_id}）查不到任何 data_source，"
              f"請確認Integration有被加進這個資料庫的Connections")
        sys.exit(1)
    if len(data_sources) > 1:
        print(f"⚠️ 這個資料庫底下有 {len(data_sources)} 個 data source，"
              f"預設使用第一個「{data_sources[0].get('name')}」，"
              f"如果不是你要的，需要另外指定")
    return data_sources[0]["id"]


def upsert_notion_row(client: Client, database_id: str, title_property: str,
                       key_value: str, properties: dict) -> str:
    """依「標題屬性的值」查詢這個資料庫裡是否已經有對應的一列：
    有的話用 pages.update() 更新（不會產生重複列），沒有的話用 pages.create() 新增。
    這是「每天upsert」設計的核心：週表/日表的key（週結束日期/日期）重複執行
    也不會長出重複列，只會把數字更新成最新的。
    回傳這個操作處理的page id。"""
    data_source_id = resolve_data_source_id(client, database_id)

    existing = client.data_sources.query(
        data_source_id=data_source_id,
        filter={"property": title_property, "title": {"equals": key_value}},
        page_size=1,
    )

    if existing["results"]:
        page_id = existing["results"][0]["id"]
        client.pages.update(page_id=page_id, properties=properties)
        return page_id
    else:
        full_properties = {
            title_property: {"title": [{"text": {"content": key_value}}]},
            **properties,
        }
        page = client.pages.create(
            parent={"type": "data_source_id", "data_source_id": data_source_id},
            properties=full_properties,
        )
        return page["id"]


def _is_missing(v) -> bool:
    """判斷是否為「空值」，涵蓋 None 跟 NaN 兩種情況。
    pandas把DataFrame裡混合None跟float的欄位建構出來後，None會被悄悄轉成
    NaN（型態一致性使然），只檢查 `v is not None` 攔不住NaN，而Notion API
    的JSON payload不接受NaN值（json.dumps對NaN會直接丟ValueError），
    所以這裡兩種都要擋。"""
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return False


def _number_props(d: dict, fields: list) -> dict:
    """把dict裡指定的欄位轉成Notion number屬性格式，None/NaN值會被跳過"""
    props = {}
    for f in fields:
        v = d.get(f)
        if not _is_missing(v):
            # pandas/numpy scalar（例如 int64）不是 JSON encoder 可序列化的
            # 原生 Python 型別，寫入 Notion 前統一轉成 Python scalar。
            if hasattr(v, "item"):
                v = v.item()
            props[f] = {"number": v}
    return props


def write_weekly_metrics_row(client: Client, weekly_db_id: str, week_row: dict,
                             skipped_properties: set = None):
    """把一週的Weekly Resilience Metrics upsert進Notion。
    week_row需要包含：週結束日期(date字串) + 其他數值/評語欄位。"""
    week_key = week_row["週結束日期"]
    properties = {
        "日期": {"date": {"start": week_key}},
        **_number_props(week_row, [
            "週總負荷", "週平均日負荷", "Monotony", "Strain",
            "本週訓練次數", "本週PR次數", "Easy佔比", "Moderate佔比", "Hard佔比", "未分類佔比",
            "Hard後接Easy比例", "Monotony風險門檻", "Strain風險門檻",
            "垂直比變化", "步頻變化", "EF變化",
            "垂直振幅變化", "觸地時間變化", "步幅長度變化",
            "週末CTL", "週末ATL", "週末TSB",
            "跑步平均心率", "跑步平均配速", "跑步距離", "跑步時間",
            "跑步心率解耦平均", "跑步HR漂移平均", "跑步MRS平均",
            "跑步心率效率斜率", "跑步恢復負擔變化", "跑步恢復負擔比",
            "跑步訓練頻率CV", "跑步訓練次數",
            "睡眠分析樣本天數", "高負荷日次夜睡眠平均", "低負荷日次夜睡眠平均",
            "睡眠負荷差異", "恢復日樣本數", "訓練日樣本數",
            "本週睡眠負債小時", "本週平均睡眠時數",
            *RECOVERY_WEEKLY_NUMBER_FIELDS,
        ]),
    }
    if week_row.get("風險評語"):
        properties["風險評語"] = {"select": {"name": week_row["風險評語"]}}
    for select_field in ("垂直比評語", "步頻評語", "EF評語", "週末TSB狀態評語"):
        if week_row.get(select_field):
            # 這三個評語都是固定的少數幾種可能值（例如「持平」「上升警訊」等），
            # 用 Select 型態比自由文字更適合分類/篩選，這裡改成跟Select屬性匹配
            properties[select_field] = {"select": {"name": str(week_row[select_field])[:100]}}
    for text_field in (
        "訓練分佈評語", "跑姿佐證評語", "HRV佐證評語",
        "睡眠負荷關聯評語", "恢復日評語", "睡眠負債評語",
        *RECOVERY_WEEKLY_TEXT_FIELDS,
    ):
        if week_row.get(text_field):
            properties[text_field] = {"rich_text": [{"text": {"content": str(week_row[text_field])[:2000]}}]}
    for property_name in skipped_properties or set():
        properties.pop(property_name, None)
    # ⚠️ 優先用week_row裡已經算好的「更新時間」（sync_weekly_and_daily_to_notion()
    # 在整個函式最前面統一算好、放進row字典的同一個時間戳記），而不是在這裡
    # 重新呼叫now_taiwan()。這樣Notion跟D1兩邊upsert進去的「更新時間」才會是
    # 同一個值——原本這裡自己呼叫now_taiwan()，D1那邊的upsert用的是row字典
    # （沒有這個key，因為這裡才加），結果就是D1的「更新時間」永遠是NULL。
    properties["更新時間"] = {"date": {"start": week_row.get("更新時間") or now_taiwan().isoformat()}}

    upsert_notion_row(client, weekly_db_id, "週結束日期", week_key, properties)


def write_pr_event_row(client: Client, pr_db_id: str, pr_row: dict):
    """把一筆PR事件upsert進「PR Events」資料庫，用「PR日期」當key。
    同一天如果PR兩次（少見但可能），後面那筆會覆蓋前面那筆，這是已知取捨，
    真的需要分開存的話再擴充key邏輯。"""
    pr_key = pr_row["PR日期"]
    properties = {
        "日期": {"date": {"start": pr_key}},
        **_number_props(pr_row, ["PR前訓練頻率", "PR前平均日負荷", "PR前Monotony", "全期基準Monotony"]),
    }
    if pr_row.get("活動名稱"):
        properties["活動名稱"] = {"rich_text": [{"text": {"content": str(pr_row["活動名稱"])[:2000]}}]}
    if pr_row.get("相對基準變化"):
        properties["相對基準變化"] = {"rich_text": [{"text": {"content": str(pr_row["相對基準變化"])}}]}

    upsert_notion_row(client, pr_db_id, "PR日期", pr_key, properties)


def write_daily_load_row(client: Client, daily_db_id: str, day_row: dict,
                          skipped_properties: set = None):
    """把一天的Daily Training Load upsert進Notion。
    day_row需要包含：日期(date字串) + 訓練負荷/CTL/ATL/TSB，
    可選包含：當日睡眠負債小時/近7日平均睡眠時數/睡眠負債評語。"""
    day_key = day_row["日期"]
    properties = {
        "日期_值": {"date": {"start": day_key}},
        **_number_props(day_row, [
            "當日訓練負荷", "CTL_體能", "ATL_疲勞", "TSB_狀態",
            "當日睡眠負債小時", "近7日平均睡眠時數",
            *RECOVERY_DAILY_NUMBER_FIELDS,
        ]),
    }
    # 疲勞程度/肌肉痠痛/壓力程度：來源（Wellness）就是Select，日表這邊也用Select，
    # 方便在Notion用選項篩選/分組。選項會在寫入時自動建立。
    for select_field in RECOVERY_DAILY_SELECT_FIELDS:
        v = day_row.get(select_field)
        if isinstance(v, str) and v.strip():
            properties[select_field] = {"select": {"name": v.strip()[:100]}}
    if day_row.get("狀態評語"):
        properties["狀態評語"] = {"select": {"name": day_row["狀態評語"]}}
    if day_row.get("睡眠負債評語"):
        properties["睡眠負債評語"] = {"rich_text": [{"text": {"content": str(day_row["睡眠負債評語"])[:2000]}}]}
    if "更新時間" not in (skipped_properties or set()):
        # 同樣優先用day_row裡已經算好的時間戳記，讓Notion跟D1寫入同一個值
        # （見write_weekly_metrics_row()裡對應的註解，是同一個bug的修正）。
        properties["更新時間"] = {"date": {"start": day_row.get("更新時間") or now_taiwan().isoformat()}}
    for property_name in skipped_properties or set():
        properties.pop(property_name, None)

    upsert_notion_row(client, daily_db_id, "日期", day_key, properties)


def sync_weekly_and_daily_to_notion(df: pd.DataFrame, weekly_db_id: str, daily_db_id: str,
                                     client: Client, pr_db_id: str = None,
                                     recovery_after_strain: list = None,
                                     wellness_df: pd.DataFrame = None,
                                     sleep_df: pd.DataFrame = None,
                                     running_weekly_df: pd.DataFrame = None,
                                     recovery_df: pd.DataFrame = None,
                                     emit=print):
    """把整段歷史（從DATE_START到DATE_END）的週表、日表、PR事件表全部upsert進Notion。

    設計重點：因為DATE_START是固定的，每次執行本來就會把「完整歷史」重新
    算一遍，upsert又是「有就更新、沒有就新增」，所以這個函式本身同時扮演
    「每天的增量同步」跟「一次性backfill」兩種角色，不需要另外寫一支
    backfill程式——你現在手動執行一次notion_analysis.py，就會把6/1到今天
    全部補齊。

    ⚠️ 效能提醒：資料量還小（幾個月）時這樣做沒問題；等累積超過一年，
    這個「每天全部重算」的做法會越來越慢（畢竟每次都要重新拉全部歷史、
    重算CTL/ATL/TSB全部天數），屆時要改成只算「最近一段時間+增量」，
    現在先不處理這個優化。"""
    ms = compute_weekly_monotony_strain(df)
    tsb_df = compute_ctl_atl_tsb(df, end_date=DATE_END)
    dist_all = compute_intensity_distribution(df)  # 用來取「訓練分佈評語」的全期版本

    # ⚠️ Monotony/Strain的「個人風險門檻」只算一次（跟compute_weekly_monotony_strain()
    # 內部判斷風險評語用的「中位數 x1.3」邏輯完全一致），讓每一週都附上同一個
    # 門檻數值，方便你在Notion畫圖時疊加成一條水平參考線，不用自己在圖表工具裡
    # 重算中位數。門檻值會隨著歷史資料增加而每次重新計算、逐漸變動，這是預期行為
    # （個人基準本來就該用累積到當下的資料持續更新）。
    monotony_risk_threshold = strain_risk_threshold = None
    if len(ms) >= 3:
        median_monotony_all = ms["Monotony"].median()
        median_strain_all = ms["Strain"].median()
        if pd.notna(median_monotony_all):
            monotony_risk_threshold = round(float(median_monotony_all) * 1.3, 3)
        if pd.notna(median_strain_all):
            strain_risk_threshold = round(float(median_strain_all) * 1.3, 1)

    # ⚠️ 睡眠負債時間序列只算這一次（O(N)），週表/日表都從這裡查表取值，
    # 不要在迴圈裡對每一天/每一週各別呼叫compute_sleep_debt_accumulation()
    # （那支函式內部會重算整段CTL/ATL/TSB，迴圈裡呼叫會變成O(天數²)的效能問題）。
    sleep_debt_series = compute_sleep_debt_series(sleep_df) if sleep_df is not None and not sleep_df.empty else None
    median_atl = float(tsb_df["ATL_疲勞"].median()) if len(tsb_df) else None

    # 整次執行只算一個時間戳記，週表/日表的每一列都用同一個值，不要每列各自
    # 呼叫now_taiwan()（否則同一次執行裡幾百列的「更新時間」會各自差個幾毫秒，
    # 看起來像是分好幾次寫入，不利於之後排查「這次執行到底涵蓋哪些列」）。
    # 這個值會直接放進row字典本身，Notion跟D1兩邊upsert都從同一個row取值，
    # 而不是各自呼叫now_taiwan()——後者正是先前D1的「更新時間」一直是NULL
    # 的原因（row字典裡根本沒有這個key，是寫Notion時才臨時加進properties裡）。
    sync_timestamp = now_taiwan().isoformat()

    # ⚠️ Schema防禦性檢查：先查Notion「Weekly Resilience Metrics」的真實欄位，
    # 把使用者還沒建立的「選用」欄位記下來，寫入時跳過這些欄位，
    # 避免整批寫入因為單一欄位不存在而失敗（"XXX is not a property that exists"）。
    # 這裡涵蓋所有可能還沒建立的選用欄位，不只是跑步分析那12個。
    weekly_data_source_id = resolve_data_source_id(client, weekly_db_id)
    weekly_schema = client.data_sources.retrieve(data_source_id=weekly_data_source_id).get("properties", {})
    optional_weekly_properties = {
        "跑步平均心率", "跑步平均配速", "跑步距離", "跑步時間",
        "跑步心率解耦平均", "跑步HR漂移平均", "跑步MRS平均",
        "跑步心率效率斜率", "跑步恢復負擔變化", "跑步恢復負擔比",
        "跑步訓練頻率CV", "跑步訓練次數",
        "週末CTL", "週末ATL", "週末TSB", "週末TSB狀態評語",
        "睡眠分析樣本天數", "高負荷日次夜睡眠平均", "低負荷日次夜睡眠平均",
        "睡眠負荷差異", "睡眠負荷關聯評語",
        "恢復日樣本數", "訓練日樣本數", "恢復日評語",
        "本週睡眠負債小時", "本週平均睡眠時數", "睡眠負債評語",
        "跑姿佐證評語", "HRV佐證評語",
        "Hard後接Easy比例", "Monotony風險門檻", "Strain風險門檻", "未分類佔比",
        *RECOVERY_WEEKLY_FIELDS,
    }
    skipped_weekly_properties = optional_weekly_properties - set(weekly_schema)
    if skipped_weekly_properties:
        emit("⚠️ Weekly Resilience Metrics 尚未建立以下欄位，本次先跳過："
             + ", ".join(sorted(skipped_weekly_properties)))
    # 恢復面週彙總新欄位的型別檢查（數值欄位=Number、恢復面評語=Text），
    # 型別建錯就只跳過該欄位並提示，避免每一週的寫入都失敗。
    wrong_type_weekly = {}
    for name in RECOVERY_WEEKLY_FIELDS:
        if name in weekly_schema:
            expected = "rich_text" if name in RECOVERY_WEEKLY_TEXT_FIELDS else "number"
            actual = weekly_schema[name].get("type")
            if actual != expected:
                wrong_type_weekly[name] = (expected, actual)
    if wrong_type_weekly:
        skipped_weekly_properties = skipped_weekly_properties | set(wrong_type_weekly)
        emit("⚠️ Weekly Resilience Metrics 以下欄位型別不對，本次先跳過（請改成正確型別）："
             + "、".join(f"{n}（應為{e}，目前是{a}）" for n, (e, a) in sorted(wrong_type_weekly.items())))

    # 日表的Schema防禦性檢查，邏輯跟週表一樣：日表這次新增了睡眠負債三個欄位
    # 跟「更新時間」，使用者的Notion「Daily Training Load」可能還沒建立。
    daily_data_source_id = resolve_data_source_id(client, daily_db_id)
    daily_schema = client.data_sources.retrieve(data_source_id=daily_data_source_id).get("properties", {})
    optional_daily_properties = {
        "當日睡眠負債小時", "近7日平均睡眠時數", "睡眠負債評語", "更新時間",
        *RECOVERY_DAILY_FIELDS,
    }
    skipped_daily_properties = optional_daily_properties - set(daily_schema)
    if skipped_daily_properties:
        emit("⚠️ Daily Training Load 尚未建立以下欄位，本次先跳過："
             + ", ".join(sorted(skipped_daily_properties)))
    # 新增的恢復面欄位另外檢查「型別」：數值欄位要是Number、疲勞程度/肌肉痠痛/壓力程度
    # 要是Select。型別建錯（例如建成Text）會讓每一天的寫入都失敗，這裡先偵測到就
    # 只跳過該欄位並提示，不讓整個日表同步壞掉。
    wrong_type_daily = {}
    for name in RECOVERY_DAILY_FIELDS:
        if name in daily_schema:
            expected = "select" if name in RECOVERY_DAILY_SELECT_FIELDS else "number"
            actual = daily_schema[name].get("type")
            if actual != expected:
                wrong_type_daily[name] = (expected, actual)
    if wrong_type_daily:
        skipped_daily_properties = skipped_daily_properties | set(wrong_type_daily)
        emit("⚠️ Daily Training Load 以下欄位型別不對，本次先跳過（請改成正確型別）："
             + "、".join(f"{n}（應為{e}，目前是{a}）" for n, (e, a) in sorted(wrong_type_daily.items())))

    # ⚠️ Cloudflare D1（選用的第二個寫入目的地）：三個環境變數都設定了才會
    # 啟用，沒設定就是None，整個D1同步完全跳過，不影響Notion那邊的行為。
    # D1那邊的成功/失敗是獨立計算、獨立回報的，不會因為D1連不上就讓Notion
    # 的同步跟著失敗，反之亦然。
    # 這裡不會自動建表——D1的schema由專案根目錄的
    # notion_analysis_d1_schema.sql用`wrangler d1 execute`手動執行一次，
    # 表還沒建好的話，下面每一筆upsert會各自失敗並被記錄，不會中斷整批。
    d1_config = get_d1_config()
    if not d1_config:
        emit("（未設定 CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_D1_DATABASE_ID / "
             "CLOUDFLARE_API_TOKEN，不會同步到D1，設定方式見 .env.example）")

    # 高負荷警示週之後的跑姿反應：預先算好，用「次週結束日期」當key方便查表
    form_after = analyze_form_after_high_strain(df, weekly_ms=ms)
    form_after_by_week_end = {}
    for r in form_after:
        # r["高負荷警示週結束日期"]是被標記的那一週；反應是發生在「次週」，
        # 用「被標記週結束日期+7天」對應到次週的週結束日期。
        # ⚠️ 這裡刻意用 .date()（純日期，不含時區）當key，因為 ms["週結束日期"]
        # 是tz-aware（帶UTC時區），但這裡新建的Timestamp是tz-naive，兩者直接
        # 比對/當dict key永遠對不起來（查得到卻靜默返回None，不會報錯，
        # 很難發現）。統一轉成.date()兩邊都是純日期，才能正確匹配。
        flagged_end = pd.Timestamp(r["高負荷警示週結束日期"])
        next_week_end_date = (flagged_end + pd.Timedelta(days=7)).date()
        form_after_by_week_end[next_week_end_date] = r["評語"]

    # 高負荷警示週之後的HRV/恢復評分反應：同樣用「次週結束日期」當key
    recovery_after_strain_by_week_end = {}
    for r in (recovery_after_strain or []):
        flagged_end = pd.Timestamp(r["高負荷警示週結束日期"])
        next_week_end_date = (flagged_end + pd.Timedelta(days=7)).date()
        recovery_after_strain_by_week_end[next_week_end_date] = r["評語"]

    if len(ms) == 0:
        emit("週數不足，無法同步週表")
    else:
        week_ok, week_fail = 0, 0
        d1_week_ok, d1_week_fail = 0, 0
        for _, week in ms.iterrows():
            week_end = week["週結束日期"]
            # 用「截至這一週為止」的資料重算跑姿/EF趨勢，讓每週的快照是「當時的趨勢」
            truncated = df[df["日期時間"] <= week_end]
            form = compute_running_form_trend(truncated)
            ef = compute_power_efficiency_trend(truncated)
            week_tsb = tsb_df[tsb_df["日期"] <= week_end]
            weekend_tsb = week_tsb.iloc[-1] if len(week_tsb) else None
            running_week = None
            if running_weekly_df is not None and not running_weekly_df.empty:
                running_week = running_weekly_df[
                    running_weekly_df["週分析結束日"].dt.date == week_end.date()
                ]
                running_week = running_week.iloc[0] if len(running_week) else None

            this_week_df = df[(df["日期時間"] > week_end - pd.Timedelta(days=7)) & (df["日期時間"] <= week_end)]
            dist = compute_intensity_distribution(this_week_df) if len(this_week_df) else {}
            zone_pct = dist.get("各強度區佔比(%)", {})

            # 週級跨資料源指標採「截至該週最近28天」視窗，避免把全期結果
            # 重複寫進每一週；睡眠負債函式仍會取該視窗最後7天。
            analysis_df = df[df["日期時間"] <= week_end]
            window_start = week_end - pd.Timedelta(days=27)
            weekly_wellness = None
            if wellness_df is not None and not wellness_df.empty:
                weekly_wellness = wellness_df[
                    (wellness_df["日期時間"] >= window_start)
                    & (wellness_df["日期時間"] <= week_end)
                ]
            weekly_sleep = None
            if sleep_df is not None and not sleep_df.empty:
                weekly_sleep = sleep_df[
                    (sleep_df["訓練當晚日期"] >= window_start)
                    & (sleep_df["訓練當晚日期"] <= week_end)
                ]

            sleep_result = compute_load_sleep_relationship(analysis_df, weekly_sleep)
            rest_result = compute_rest_day_recovery(
                analysis_df, weekly_wellness, weekly_sleep
            )
            # 從預先算好的睡眠負債時間序列查表（.loc[日期]），不要在迴圈裡
            # 重算整段序列，見函式上方的O(N²)效能提醒。
            week_sleep_debt_hours = week_avg_sleep_hours = week_sleep_debt_comment = None
            if sleep_debt_series is not None and not sleep_debt_series.empty:
                # 用.date()比對（跟上面running_week查表同一套做法），避開
                # week_end(UTC) vs sleep_debt_series索引(台灣時區)直接比較
                # tz-aware Timestamp可能因時區不同而對不起來的問題。
                match = sleep_debt_series[sleep_debt_series.index.date == week_end.date()]
                if len(match):
                    srow = match.iloc[-1]
                    week_sleep_debt_hours = srow["最近7天累積睡眠負債小時"]
                    week_avg_sleep_hours = srow["近期平均睡眠時數"]
                    latest_atl_for_week = weekend_tsb.get("ATL_疲勞") if weekend_tsb is not None else None
                    week_sleep_debt_comment = evaluate_sleep_debt(
                        week_sleep_debt_hours, latest_atl=latest_atl_for_week, median_atl=median_atl,
                    )
            wellness_rest_count = rest_result.get("Wellness休息日樣本數", 0)
            sleep_rest_count = rest_result.get("Sleep休息日樣本數", 0)
            wellness_training_count = rest_result.get("Wellness訓練日樣本數", 0)
            sleep_training_count = rest_result.get("Sleep訓練日樣本數", 0)

            row = {
                "週結束日期": week_end.date().isoformat(),
                "週總負荷": week.get("週總負荷"),
                "週平均日負荷": week.get("週平均日負荷"),
                "Monotony": week.get("Monotony"),
                "Strain": week.get("Strain"),
                "風險評語": week.get("風險評語"),
                "本週訓練次數": len(this_week_df),
                "本週PR次數": int(this_week_df["是否PR"].sum()) if "是否PR" in this_week_df.columns and len(this_week_df) else 0,
                "Easy佔比": zone_pct.get("easy"),
                "Moderate佔比": zone_pct.get("moderate"),
                "Hard佔比": zone_pct.get("hard"),
                "未分類佔比": zone_pct.get("未分類"),
                "Hard後接Easy比例": dist.get("hard/moderate後接easy比例(%)"),
                "Monotony風險門檻": monotony_risk_threshold,
                "Strain風險門檻": strain_risk_threshold,
                "垂直比變化": form.get("垂直比", {}).get("變化(%)"),
                "步頻變化": form.get("步頻", {}).get("變化(%)"),
                "EF變化": ef.get("變化(%)"),
                "垂直振幅變化": form.get("垂直振幅", {}).get("變化(%)"),
                "觸地時間變化": form.get("觸地時間", {}).get("變化(%)"),
                "步幅長度變化": form.get("步幅長度", {}).get("變化(%)"),
                "垂直比評語": form.get("垂直比", {}).get("跑步經濟性評語"),
                "步頻評語": form.get("步頻", {}).get("步頻穩定度評語"),
                "EF評語": ef.get("評語"),
                "週末CTL": weekend_tsb.get("CTL_體能") if weekend_tsb is not None else None,
                "週末ATL": weekend_tsb.get("ATL_疲勞") if weekend_tsb is not None else None,
                "週末TSB": weekend_tsb.get("TSB_狀態") if weekend_tsb is not None else None,
                "週末TSB狀態評語": weekend_tsb.get("狀態評語") if weekend_tsb is not None else None,
                "跑步平均心率": running_week.get("跑步平均心率") if running_week is not None else None,
                "跑步平均配速": running_week.get("跑步平均配速") if running_week is not None else None,
                "跑步距離": running_week.get("跑步距離") if running_week is not None else None,
                "跑步時間": running_week.get("跑步時間") if running_week is not None else None,
                "跑步心率解耦平均": running_week.get("跑步心率解耦平均") if running_week is not None else None,
                "跑步HR漂移平均": running_week.get("跑步HR漂移平均") if running_week is not None else None,
                "跑步MRS平均": running_week.get("跑步MRS平均") if running_week is not None else None,
                "跑步心率效率斜率": running_week.get("跑步心率效率斜率") if running_week is not None else None,
                "跑步恢復負擔變化": running_week.get("跑步恢復負擔變化") if running_week is not None else None,
                "跑步恢復負擔比": running_week.get("跑步恢復負擔比") if running_week is not None else None,
                "跑步訓練頻率CV": running_week.get("跑步訓練頻率CV") if running_week is not None else None,
                "跑步訓練次數": running_week.get("跑步訓練次數") if running_week is not None else None,
                "訓練分佈評語": dist_all.get("訓練分佈評語"),
                "跑姿佐證評語": form_after_by_week_end.get(week_end.date()),
                "HRV佐證評語": recovery_after_strain_by_week_end.get(week_end.date()),
                "睡眠分析樣本天數": sleep_result.get("樣本天數"),
                "高負荷日次夜睡眠平均": sleep_result.get("高負荷日次夜睡眠總分平均"),
                "低負荷日次夜睡眠平均": sleep_result.get("低負荷日次夜睡眠總分平均"),
                "睡眠負荷差異": sleep_result.get("差異"),
                "睡眠負荷關聯評語": sleep_result.get("評語"),
                "恢復日樣本數": max(wellness_rest_count, sleep_rest_count),
                "訓練日樣本數": max(wellness_training_count, sleep_training_count),
                "恢復日評語": rest_result.get("評語"),
                "本週睡眠負債小時": week_sleep_debt_hours,
                "本週平均睡眠時數": week_avg_sleep_hours,
                "睡眠負債評語": week_sleep_debt_comment,
                "更新時間": sync_timestamp,
            }
            # 恢復面週彙總（HRV/靜息心率/睡眠結構/主觀感受）；這週沒資料就是空dict
            try:
                row.update(summarize_recovery_week(recovery_df, week_end.date()))
            except Exception as e:
                emit(f"  ⚠️ 恢復面週彙總失敗（{row['週結束日期']}），這週先略過：{e}")
            try:
                write_weekly_metrics_row(
                    client, weekly_db_id, row,
                    skipped_properties=skipped_weekly_properties,
                )
                week_ok += 1
            except Exception as e:
                week_fail += 1
                emit(f"  ⚠️ 週表寫入失敗（{row['週結束日期']}）：{e}")

            # D1跟Notion各自獨立try/except：D1失敗不影響上面Notion的成功/
            # 失敗計數，反之亦然，兩邊的回報完全分開。
            if d1_config:
                try:
                    upsert_weekly_row(d1_config, row)
                    d1_week_ok += 1
                except Exception as e:
                    d1_week_fail += 1
                    emit(f"  ⚠️ D1週表寫入失敗（{row['週結束日期']}）：{e}")
        emit(f"週表同步完成，成功 {week_ok} 週，失敗 {week_fail} 週"
             + ("（失敗通常是Notion資料庫欄位跟schema對不上，檢查docs/PROJECT_GUIDE.md的schema表）" if week_fail else ""))
        if d1_config:
            emit(f"D1週表同步完成，成功 {d1_week_ok} 週，失敗 {d1_week_fail} 週")

    if len(tsb_df) == 0:
        emit("資料不足，無法同步日表")
    else:
        day_ok, day_fail = 0, 0
        d1_day_ok, d1_day_fail = 0, 0
        # 每日恢復面欄位：{日期字串: {欄位: 值}}，沒資料的日子查不到就是空dict
        recovery_by_date = recovery_daily_lookup(recovery_df)
        for _, day in tsb_df.iterrows():
            day_date = day["日期"]
            # 跟週表一樣：從預先算好的sleep_debt_series查表（.date()比對避開
            # 時區問題），不要在這個迴圈裡重算整段睡眠負債序列。
            day_sleep_debt_hours = day_avg_sleep_hours = day_sleep_debt_comment = None
            if sleep_debt_series is not None and not sleep_debt_series.empty:
                match = sleep_debt_series[sleep_debt_series.index.date == day_date.date()]
                if len(match):
                    srow = match.iloc[-1]
                    day_sleep_debt_hours = srow["最近7天累積睡眠負債小時"]
                    day_avg_sleep_hours = srow["近期平均睡眠時數"]
                    day_sleep_debt_comment = evaluate_sleep_debt(
                        day_sleep_debt_hours,
                        latest_atl=day.get("ATL_疲勞"),
                        median_atl=median_atl,
                    )

            row = {
                "日期": day_date.date().isoformat(),
                "當日訓練負荷": day.get("當日訓練負荷"),
                "CTL_體能": day.get("CTL_體能"),
                "ATL_疲勞": day.get("ATL_疲勞"),
                "TSB_狀態": day.get("TSB_狀態"),
                "狀態評語": day.get("狀態評語"),
                "當日睡眠負債小時": day_sleep_debt_hours,
                "近7日平均睡眠時數": day_avg_sleep_hours,
                "睡眠負債評語": day_sleep_debt_comment,
                **recovery_by_date.get(day_date.date().isoformat(), {}),
                "更新時間": sync_timestamp,
            }
            try:
                write_daily_load_row(
                    client, daily_db_id, row,
                    skipped_properties=skipped_daily_properties,
                )
                day_ok += 1
            except Exception as e:
                day_fail += 1
                emit(f"  ⚠️ 日表寫入失敗（{row['日期']}）：{e}")

            if d1_config:
                try:
                    upsert_daily_row(d1_config, row)
                    d1_day_ok += 1
                except Exception as e:
                    d1_day_fail += 1
                    emit(f"  ⚠️ D1日表寫入失敗（{row['日期']}）：{e}")
        emit(f"日表同步完成，成功 {day_ok} 天，失敗 {day_fail} 天"
             + ("（失敗通常是Notion資料庫欄位跟schema對不上，檢查docs/PROJECT_GUIDE.md的schema表）" if day_fail else ""))
        if d1_config:
            emit(f"D1日表同步完成，成功 {d1_day_ok} 天，失敗 {d1_day_fail} 天")

    # ⚠️ PR分析跟寫入目的地分開判斷：以前這整段都包在`if pr_db_id:`裡面，
    # 等於沒設定Notion的PR資料庫就完全不算PR——但現在D1是獨立的第二個
    # 目的地，就算沒設定NOTION_PR_DB_ID，只要有設定D1，也應該要能把PR
    # 事件同步進D1。所以這裡只要「Notion或D1其中一個有設定」就計算
    # pr_ctx，底下兩個寫入動作再各自檢查自己的db_id/config是否存在。
    if pr_db_id or d1_config:
        pr_ctx = analyze_pr_context(df)
        if not pr_ctx:
            emit("這段期間沒有PR事件，或前置窗口資料不足，無法同步PR表")
        else:
            pr_ok, pr_fail = 0, 0
            d1_pr_ok, d1_pr_fail = 0, 0
            for pr in pr_ctx:
                row = {
                    "PR日期": pr["PR日期"],
                    "活動名稱": pr.get("活動"),
                    "PR前訓練頻率": pr.get("PR前訓練頻率(次/週)"),
                    "PR前平均日負荷": pr.get("PR前平均日負荷"),
                    "PR前Monotony": pr.get("PR前Monotony"),
                    "全期基準Monotony": pr.get("全期基準Monotony"),
                    "相對基準變化": pr.get("相對基準變化"),
                }
                if pr_db_id:
                    try:
                        write_pr_event_row(client, pr_db_id, row)
                        pr_ok += 1
                    except Exception as e:
                        pr_fail += 1
                        emit(f"  ⚠️ PR表寫入失敗（{row['PR日期']}）：{e}")
                if d1_config:
                    try:
                        upsert_pr_row(d1_config, row)
                        d1_pr_ok += 1
                    except Exception as e:
                        d1_pr_fail += 1
                        emit(f"  ⚠️ D1 PR表寫入失敗（{row['PR日期']}）：{e}")
            if pr_db_id:
                emit(f"PR事件表同步完成，成功 {pr_ok} 筆，失敗 {pr_fail} 筆")
            if d1_config:
                emit(f"D1 PR事件表同步完成，成功 {d1_pr_ok} 筆，失敗 {d1_pr_fail} 筆")


def query_database_by_date(client: Client, database_id: str, date_prop_name: str,
                            date_start: str, date_end: str) -> list:
    """通用的「依日期範圍查詢Notion資料庫」函式，Activity/Wellness/Sleep三個
    資料庫共用同一套邏輯，自動處理分頁（Notion一次最多回傳100筆）。

    ⚠️ 時區緩衝：如果Notion日期屬性存的是含時區的完整時間戳記，邊界那天
    換算成UTC比對時可能落在篩選範圍之外而被漏抓（實測發生過：台灣時間
    2026-06-01T00:00+08:00 換算UTC是2026-05-31T16:00Z，會被
    on_or_after "2026-06-01" 排除掉）。這裡查詢時前後各多留一天緩衝，
    寧可多抓一天也不要漏抓真正的邊界資料。"""
    data_source_id = resolve_data_source_id(client, database_id)

    buffered_start = (datetime.date.fromisoformat(date_start) - datetime.timedelta(days=1)).isoformat()
    buffered_end = (datetime.date.fromisoformat(date_end) + datetime.timedelta(days=1)).isoformat()

    filter_obj = {
        "and": [
            {"property": date_prop_name, "date": {"on_or_after": buffered_start}},
            {"property": date_prop_name, "date": {"on_or_before": buffered_end}},
        ]
    }

    all_pages = []
    cursor = None
    while True:
        kwargs = {"data_source_id": data_source_id, "filter": filter_obj, "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        response = client.data_sources.query(**kwargs)
        all_pages.extend(response["results"])
        if not response.get("has_more"):
            break
        cursor = response.get("next_cursor")

    return all_pages


def query_activity_database(client: Client, database_id: str, date_start: str, date_end: str) -> list:
    """查詢Activity資料庫（相容舊呼叫方式，內部改呼叫通用的query_database_by_date）。"""
    date_prop_name = PROPERTY_MAP["日期"][0]
    return query_database_by_date(client, database_id, date_prop_name, date_start, date_end)


def query_wellness_database(client: Client, database_id: str, date_start: str, date_end: str) -> list:
    date_prop_name = WELLNESS_PROPERTY_MAP["日期"][0]
    return query_database_by_date(client, database_id, date_prop_name, date_start, date_end)


def query_sleep_database(client: Client, database_id: str, date_start: str, date_end: str) -> list:
    date_prop_name = SLEEP_PROPERTY_MAP["醒來日期"][0]
    return query_database_by_date(client, database_id, date_prop_name, date_start, date_end)


def query_running_weekly_database(client: Client, database_id: str,
                                  date_start: str, date_end: str) -> list:
    """查詢每週跑步分析資料庫，以 Week End 篩選分析範圍。"""
    date_prop_name = RUNNING_WEEKLY_PROPERTY_MAP["週分析結束日"][0]
    return query_database_by_date(client, database_id, date_prop_name, date_start, date_end)


def _parse_taiwan_datetime(date_series: pd.Series) -> pd.Series:
    """把Notion日期屬性的字串欄位解析成台灣時區的Timestamp。

    ⚠️ 用 format="mixed" + utc=True：Notion的日期屬性可能同時存在「純日期」
    （如"2026-09-03"）跟「完整時間戳記+時區」（如"2026-09-01T00:00:00+00:00"）
    兩種格式混在同一欄。不加這兩個參數時，pandas會把整欄的dtype鎖定成第一批
    資料的格式，跟這個格式不相容的字串會被悄悄轉成NaT（無效值）而消失，
    查得到卻用不到，不會報錯，很難發現。

    ⚠️ 轉成台灣時區再判斷「這是哪一天」，不能留在UTC。如果在Notion介面手動
    填日期（顯示台灣時間，實際存成+08:00），"2026-09-03T00:00:00+08:00"
    換算成UTC會變成"2026-09-02T16:00:00+00:00"，這筆資料不會變成NaT，但
    後續normalize()判斷「日期」時會被錯誤歸類成前一天、悄悄併入前一天的
    加總。這個專案分析的是「台灣的每一天」，日期邊界一律要用台灣時區為準。"""
    parsed = pd.to_datetime(date_series, errors="coerce", utc=True, format="mixed")
    return parsed.dt.tz_convert(TAIWAN_TZ)


def pages_to_dataframe(pages: list) -> pd.DataFrame:
    """把 Notion API 回傳的頁面資料，轉成 training_load_psychology.py 需要的
    標準化 DataFrame（欄位名稱: 日期時間 / 訓練負荷 / 是否PR / 有氧 / 無氧 /
    訓練效果 / 活動類型 / 距離 / 平均心率）"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["日期時間"] = _parse_taiwan_datetime(df["日期"])

    df["訓練負荷"] = pd.to_numeric(df["訓練負荷"], errors="coerce")
    df["有氧"] = pd.to_numeric(df["有氧"], errors="coerce")
    df["無氧"] = pd.to_numeric(df["無氧"], errors="coerce")
    df["距離"] = pd.to_numeric(df["距離"], errors="coerce")
    df["平均心率"] = pd.to_numeric(df["平均心率"], errors="coerce")
    for col in ("垂直振幅", "觸地時間", "垂直比"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("步頻", "步幅長度", "平均功率"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "平均配速" in df.columns:
        df["平均配速_秒每公里"] = df["平均配速"].apply(parse_pace_to_sec_per_km)

    # 個人紀錄欄位可能是 checkbox(True/False) 或 select("Yes"/"No")，統一轉成布林值
    if df["個人紀錄"].dtype == object:
        df["是否PR"] = df["個人紀錄"].astype(str).str.strip().eq("Yes")
    else:
        df["是否PR"] = df["個人紀錄"].fillna(False).astype(bool)

    df = df.sort_values("日期時間", kind="stable").reset_index(drop=True)
    return df


def pages_to_wellness_dataframe(pages: list) -> pd.DataFrame:
    """把Wellness資料庫的頁面轉成標準化DataFrame：日期時間 / HRV / 恢復評分 /
    Body Battery / 睡眠評分 / 靜息心率 / 壓力分數（壓力程度換算成代表數值）。"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in WELLNESS_PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["日期時間"] = _parse_taiwan_datetime(df["日期"])
    for col in ("HRV", "恢復評分", "Body Battery", "睡眠評分", "靜息心率"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["壓力分數"] = df["壓力程度"].map(STRESS_LEVEL_TO_SCORE)

    df = df.sort_values("日期時間", kind="stable").reset_index(drop=True)
    return df


def pages_to_sleep_dataframe(pages: list) -> pd.DataFrame:
    """把Sleep資料庫的頁面轉成標準化DataFrame：訓練當晚日期（=醒來日期-1天）/
    睡眠總分 / 持續時間 / 夜間HRV / Body Battery恢復量。

    ⚠️ 睡眠主要發生在「前一晚」——8/31晚上睡到9/1早上醒來，醒來日期是9/1，
    但這場睡眠對應的是8/31那天訓練後的恢復狀況。所以這裡統一換算成
    「訓練當晚日期」，之後要拿「當天訓練負荷」對照「當晚睡眠品質」時，
    兩邊的日期才能直接對齊，不需要在分析函式裡另外處理位移。"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in SLEEP_PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    wake_datetime = _parse_taiwan_datetime(df["醒來日期"])
    df["訓練當晚日期"] = wake_datetime - pd.Timedelta(days=1)
    for col in ("睡眠總分", "持續時間(h)", "夜間HRV", "Body Battery恢復量"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.sort_values("訓練當晚日期", kind="stable").reset_index(drop=True)
    return df


def query_health_metrics_database(client: Client, database_id: str,
                                  date_start: str, date_end: str) -> list:
    date_prop_name = HEALTH_METRICS_PROPERTY_MAP["日期"][0]
    return query_database_by_date(client, database_id, date_prop_name, date_start, date_end)


def pages_to_sleep_detail_dataframe(pages: list) -> pd.DataFrame:
    """Sleep資料庫 → 帶完整細節欄位的DataFrame，日期是「醒來日期」（不位移）。"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in SLEEP_DETAIL_PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["醒來日期時間"] = _parse_taiwan_datetime(df["醒來日期"])
    return df


def pages_to_health_metrics_dataframe(pages: list) -> pd.DataFrame:
    """Health Metrics資料庫 → DataFrame（日期時間為台灣時區Timestamp）。"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in HEALTH_METRICS_PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["日期時間"] = _parse_taiwan_datetime(df["日期"])
    return df


def build_recovery_df_safe(wellness_df, sleep_detail_df, health_df, emit=print):
    """建立每日恢復面DataFrame；任何錯誤都只警告並回傳None（附加功能，不影響主流程）。"""
    if wellness_df is None and sleep_detail_df is None and health_df is None:
        return None
    try:
        return build_daily_recovery(wellness_df, sleep_detail_df, health_df, DATE_START, DATE_END)
    except Exception as e:
        emit(f"  ⚠️ 建立每日恢復面資料失敗，恢復面彙總先略過：{type(e).__name__}: {e}")
        return None


def sync_recovery_to_d1(wellness_df, sleep_detail_df, health_df, emit=print, recovery=None) -> None:
    """把Wellness+Sleep+Health Metrics合併成每日恢復面資料，upsert進D1。
    沒設定D1（CLOUDFLARE_*環境變數）就直接跳過；跟週表/日表一樣，單一列
    失敗只印warning，不中斷整批。"""
    d1_config = get_d1_config()
    if not d1_config:
        emit("（未設定 CLOUDFLARE_* 環境變數，每日恢復面資料不會同步到D1）")
        return
    if recovery is None:
        recovery = build_daily_recovery(wellness_df, sleep_detail_df, health_df, DATE_START, DATE_END)
    if recovery.empty:
        emit("每日恢復面資料：這段期間 Wellness / Sleep / Health Metrics 都沒有資料，略過")
        return
    sync_timestamp = now_taiwan().strftime("%Y-%m-%dT%H:%M:%S+08:00")
    ok, fail = 0, 0
    for record in recovery.to_dict(orient="records"):
        record["更新時間"] = sync_timestamp
        try:
            upsert_recovery_row(d1_config, record)
            ok += 1
        except Exception as e:
            fail += 1
            emit(f"  ⚠️ D1恢復面寫入失敗（{record.get('日期')}）：{e}")
    emit(f"D1每日恢復面同步完成，成功 {ok} 天，失敗 {fail} 天"
         + ("（失敗通常是還沒建 daily_recovery_metrics 表，見 notion_analysis_d1_schema.sql）" if fail else ""))


def pages_to_running_weekly_dataframe(pages: list) -> pd.DataFrame:
    """把每週跑步分析頁面轉成可與 Weekly Resilience Metrics 對齊的資料。"""
    rows = []
    for page in pages:
        props = page["properties"]
        row = {}
        for internal_name, (notion_name, prop_type) in RUNNING_WEEKLY_PROPERTY_MAP.items():
            row[internal_name] = _extract_value(props, notion_name, prop_type)
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["週分析結束日"] = _parse_taiwan_datetime(df["週分析結束日"])
    for col in df.columns:
        if col != "週分析結束日":
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["週分析結束日"]).sort_values("週分析結束日").reset_index(drop=True)


def main():
    database_id = os.environ.get("NOTION_ACTIVITY_DB_ID") or os.environ.get("NOTION_DB_ID")
    if not database_id:
        print("找不到 NOTION_ACTIVITY_DB_ID / NOTION_DB_ID，請確認 .env 檔案有設定")
        sys.exit(1)

    client = get_notion_client()

    def emit(text=""):
        print(text)

    emit(f"從 Notion 查詢 Activity 資料庫：{DATE_START} ~ {DATE_END}")
    pages = query_activity_database(client, database_id, DATE_START, DATE_END)
    emit(f"共取得 {len(pages)} 筆資料\n")

    if not pages:
        emit("這個日期範圍內沒有資料，請確認日期範圍或 Notion 資料庫內容")
        return

    df = pages_to_dataframe(pages)
    emit("=== 訓練單調度 / 壓力（週） ===")
    ms = compute_weekly_monotony_strain(df)
    if len(ms):
        emit(ms.to_string(index=False))
        last_ms = ms.iloc[-1]
    else:
        emit("資料週數不足，無法計算")

    emit("\n=== 個人紀錄(PR)前訓練型態 ===")
    pr_ctx = analyze_pr_context(df)
    if pr_ctx:
        for r in pr_ctx:
            emit(str(r))
    else:
        emit("PR筆數不足或前置窗口資料不足，無法分析")

    emit("\n=== 訓練強度分佈 / 自我調節指數 ===")
    dist = compute_intensity_distribution(df)
    for k, v in dist.items():
        emit(f"{k}: {v}")
    zone_pct = dist.get("各強度區佔比(%)", {})

    emit("\n=== 跑姿動態趨勢 ===")
    form = compute_running_form_trend(df)
    for metric, v in form.items():
        emit(f"{metric}: {v}")

    emit("\n=== 高負荷警示週之後的跑姿反應 ===")
    form_after = analyze_form_after_high_strain(df, weekly_ms=ms)
    if form_after:
        for r in form_after:
            emit(str(r))
    else:
        emit("沒有被標記的高負荷警示週，或跑姿資料不足，無法比對")

    emit("\n=== 功率效率係數(EF)趨勢 ===")
    ef = compute_power_efficiency_trend(df)
    for k, v in ef.items():
        emit(f"{k}: {v}")

    emit("\n=== CTL/ATL/TSB（體能-疲勞-狀態，最近14天） ===")
    tsb_df = compute_ctl_atl_tsb(df, end_date=DATE_END)
    if len(tsb_df):
        emit(tsb_df.tail(14).to_string(index=False))
        latest = tsb_df.iloc[-1]
        emit(f"\n最新狀態（{latest['日期'].date()}）：CTL={latest['CTL_體能']}　"
             f"ATL={latest['ATL_疲勞']}　TSB={latest['TSB_狀態']}　→ {latest['狀態評語']}")
    else:
        emit("資料不足，無法計算")

    # --- Wellness / Sleep 跨資料源分析（選填，需要對應的DB ID才會執行）---
    wellness_db_id = os.environ.get("NOTION_WELLNESS_DB_ID")
    sleep_db_id = os.environ.get("NOTION_SLEEP_DB_ID")
    running_weekly_db_id = os.environ.get("NOTION_WEEKLY_RUNNING_DATABASE_ID")
    health_db_id = os.environ.get("NOTION_HEALTH_METRICS_DB_ID")
    wellness_df, sleep_df, running_weekly_df = None, None, None
    sleep_detail_df, health_df = None, None

    if wellness_db_id:
        wellness_pages = query_wellness_database(client, wellness_db_id, DATE_START, DATE_END)
        wellness_df = pages_to_wellness_dataframe(wellness_pages)
        emit(f"\n共取得 {len(wellness_pages)} 筆 Wellness 資料")

    if sleep_db_id:
        sleep_pages = query_sleep_database(client, sleep_db_id, DATE_START, DATE_END)
        sleep_df = pages_to_sleep_dataframe(sleep_pages)
        emit(f"共取得 {len(sleep_pages)} 筆 Sleep 資料")
        # ⚠️ 恢復面總表是「附加功能」：這裡出任何錯都只印警告，絕對不能讓
        # 主流程（週表/日表/D1同步）跟著中斷。
        try:
            sleep_detail_df = pages_to_sleep_detail_dataframe(sleep_pages)
        except Exception as e:
            emit(f"  ⚠️ 睡眠細節欄位解析失敗，每日恢復面資料會缺少睡眠細節：{e}")

    if health_db_id:
        # Health Metrics只用在每日恢復面總表；查不到（沒分享給Integration、
        # DB ID錯誤、欄位型別不符）只警告並略過，不中斷主流程。
        try:
            health_pages = query_health_metrics_database(client, health_db_id, DATE_START, DATE_END)
            health_df = pages_to_health_metrics_dataframe(health_pages)
            emit(f"共取得 {len(health_pages)} 筆 Health Metrics 資料")
        except Exception as e:
            health_df = None
            emit(f"  ⚠️ 讀取 Health Metrics 失敗，略過這個來源（檢查NOTION_HEALTH_METRICS_DB_ID、"
                 f"資料庫是否已分享給Integration）：{e}")

    if running_weekly_db_id:
        running_weekly_pages = query_running_weekly_database(
            client, running_weekly_db_id, DATE_START, DATE_END
        )
        running_weekly_df = pages_to_running_weekly_dataframe(running_weekly_pages)
        emit(f"\n共取得 {len(running_weekly_pages)} 筆 Weekly Running Analysis 資料")

    recovery_after_strain = []
    if wellness_df is not None and not wellness_df.empty:
        emit("\n=== ① 生理壓力佐證評語（高負荷警示週之後的HRV/恢復評分/壓力分數反應） ===")
        recovery_after_strain = compute_recovery_after_high_strain(df, ms, wellness_df)
        if recovery_after_strain:
            for r in recovery_after_strain:
                emit(str(r))
        else:
            emit("沒有被標記的高負荷警示週，或Wellness資料不足，無法比對")

    if wellness_df is not None or sleep_df is not None:
        emit("\n=== ③ 恢復日品質檢驗 ===")
        rest_day_result = compute_rest_day_recovery(df, wellness_df, sleep_df)
        for k, v in rest_day_result.items():
            emit(f"{k}: {v}")

    if sleep_df is not None and not sleep_df.empty:
        emit("\n=== ② 訓練負荷 → 次夜睡眠品質 ===")
        sleep_result = compute_load_sleep_relationship(df, sleep_df)
        for k, v in sleep_result.items():
            emit(f"{k}: {v}")

        emit("\n=== ④ 睡眠負債累積 ===")
        sleep_debt_result = compute_sleep_debt_accumulation(df, sleep_df)
        for k, v in sleep_debt_result.items():
            emit(f"{k}: {v}")

    # --- 存檔邏輯 ---
    # 新版：週表 + 日表 + PR事件表，upsert設計，重複執行不會產生重複列，
    # 同時兼任「每天增量同步」跟「一次性backfill」兩種用途
    weekly_db_id = os.environ.get("NOTION_WEEKLY_DB_ID")
    daily_db_id = os.environ.get("NOTION_DAILY_DB_ID")
    pr_db_id = os.environ.get("NOTION_PR_EVENTS_DB_ID") or os.environ.get("NOTION_PR_DB_ID")
    # 每日恢復面DataFrame先建好，週表彙總跟下面的D1每日同步共用同一份
    recovery_df = build_recovery_df_safe(wellness_df, sleep_detail_df, health_df, emit=emit)
    if weekly_db_id and daily_db_id:
        emit("\n=== 同步週表/日表/PR事件表到 Notion ===")
        sync_weekly_and_daily_to_notion(df, weekly_db_id, daily_db_id, client, pr_db_id=pr_db_id,
                                         recovery_after_strain=recovery_after_strain,
                                         wellness_df=wellness_df, sleep_df=sleep_df,
                                         running_weekly_df=running_weekly_df,
                                         recovery_df=recovery_df, emit=emit)
        if not pr_db_id:
            emit("（未設定 NOTION_PR_DB_ID，PR事件不會同步，設定方式見 .env.example）")
    else:
        emit("\n（未設定 NOTION_WEEKLY_DB_ID / NOTION_DAILY_DB_ID，"
             "週表/日表不會同步，設定方式見 .env.example）")

    # --- 每日恢復面總表（Wellness+Sleep+Health Metrics → D1）---
    # ⚠️ 刻意放在週表/日表同步「之後」，而且整段包try/except：這是附加功能，
    # 不管這裡出什麼錯，都不能影響上面Notion週表/日表與D1的更新。
    # 只要有任何一個來源資料庫有設定就會嘗試；沒設D1會自動跳過。
    if wellness_df is not None or sleep_detail_df is not None or health_df is not None:
        emit("\n=== 同步每日恢復面資料到 D1 ===")
        try:
            sync_recovery_to_d1(wellness_df, sleep_detail_df, health_df, emit=emit,
                                recovery=recovery_df)
        except Exception as e:
            emit(f"  ⚠️ 每日恢復面同步失敗（不影響週表/日表）：{type(e).__name__}: {e}")

if __name__ == "__main__":
    main()
