# -*- coding: utf-8 -*-
"""
recovery_daily.py — 把 Wellness / Sleep Data / Health Metrics 三個 Notion
資料庫合併成「每日一筆」的恢復面資料表（D1 的 daily_recovery_metrics）。

這個模組只做純資料處理（輸入 DataFrame、輸出 DataFrame），不碰 Notion API
也不碰 D1，所以可以單獨測試；讀取 Notion 跟寫入 D1 的部分在 notion_analysis.py。

日期對齊規則（很重要）：
- 「日期」＝睡醒那天的早晨。睡眠欄位是「前一晚睡到這天早上」的那一場睡眠，
  跟這天早上量到的 HRV、靜息心率、Body Battery 屬於同一份「晨間準備度」讀數，
  所以放在同一列。
- ⚠️ 這跟 pages_to_sleep_dataframe() 不同：那個函式為了對齊「當天訓練負荷」
  把日期往前推一天（訓練當晚）。這裡是恢復面總表，要看的是「今天早上的
  身體狀態」，所以直接用醒來日期，不位移。看圖表時：某天的睡眠總分偏低，
  代表的是「前一天晚上」的睡眠。

基準線（HRV-guided training 常見做法）：
- 7 日滾動平均 vs 28 日滾動平均：短期平均跟自己的長期基準比較，
  單日 HRV 雜訊很大，不適合單點判斷。
- 這些是個人縱向比較用的代理指標，不是醫療診斷。
"""

import pandas as pd

# 輸出欄位順序，跟 notion_analysis_d1_schema.sql 的 daily_recovery_metrics 對應。
# （更新時間由 notion_analysis.py 寫入前補上，這裡不產生。）
RECOVERY_COLUMNS = [
    "日期",
    "HRV主值", "HRV_7日均", "HRV_28日均", "HRV相對基準百分比",
    "夜間HRV", "Wellness_HRV", "HRV日均", "HRV七日平均", "HRV狀態",
    "靜息心率", "靜息心率_7日均", "靜息心率相對基準",
    "睡眠總分", "睡眠時數", "睡眠時數_7日均",
    "深層睡眠h", "REM睡眠h", "淺層睡眠h", "清醒時數h",
    "平均血氧", "最低血氧", "平均呼吸速率", "平均睡眠壓力", "皮膚溫度差異",
    "BodyBattery", "BodyBattery恢復量", "恢復評分", "睡眠評分", "壓力分數",
    "壓力程度", "疲勞程度", "肌肉痠痛", "今日建議狀態",
    "Vo2max", "EnduranceScore", "體重kg", "乳酸閾值心率",
]


def _date_key(series: pd.Series) -> pd.Series:
    """tz-aware（台灣時區）Timestamp → 'YYYY-MM-DD' 字串。NaT 保持 NaN。"""
    return series.dt.strftime("%Y-%m-%d")


def _per_day(df: pd.DataFrame, date_col: str, rename: dict) -> pd.DataFrame:
    """把某個來源整理成「每個日期一列」：欄位改成輸出用名稱，同一天多筆時
    每個欄位各取最後一筆非空值（groupby.last 會略過 NaN）。"""
    if df is None or df.empty or date_col not in df.columns:
        return pd.DataFrame()
    out = pd.DataFrame({"日期": _date_key(df[date_col])})
    for src, dst in rename.items():
        out[dst] = df[src] if src in df.columns else pd.NA
    out = out.dropna(subset=["日期"])
    return out.groupby("日期", sort=True).last()


def build_daily_recovery(wellness_df, sleep_detail_df, health_df,
                         date_start: str, date_end: str) -> pd.DataFrame:
    """合併三個來源，回傳每天一列、欄位為 RECOVERY_COLUMNS 的 DataFrame。
    三個來源可以是 None / 空表（對應資料庫沒設定或這段期間沒資料），
    該來源的欄位就是空值。完全沒有任何資料時回傳空 DataFrame。"""
    wellness = _per_day(wellness_df, "日期時間", {
        "HRV": "Wellness_HRV", "恢復評分": "恢復評分", "Body Battery": "BodyBattery",
        "睡眠評分": "睡眠評分", "靜息心率": "Wellness靜息心率", "壓力分數": "壓力分數",
        "壓力程度": "壓力程度", "疲勞程度": "疲勞程度", "肌肉痠痛": "肌肉痠痛",
        "今日建議狀態": "今日建議狀態",
    })
    sleep = _per_day(sleep_detail_df, "醒來日期時間", {
        "睡眠總分": "睡眠總分", "持續時間(h)": "睡眠時數", "夜間HRV": "夜間HRV",
        "Body Battery恢復量": "BodyBattery恢復量", "HRV狀態": "睡眠HRV狀態",
        "靜止心率": "睡眠靜息心率", "深層睡眠(h)": "深層睡眠h", "REM(h)": "REM睡眠h",
        "淺層睡眠(h)": "淺層睡眠h", "清醒/睡不安穩(h)": "清醒時數h",
        "平均血氧飽和度": "平均血氧", "最低血氧飽和度": "最低血氧",
        "平均呼吸速率": "平均呼吸速率", "平均睡眠壓力": "平均睡眠壓力",
        "皮膚溫度差異(°C)": "皮膚溫度差異",
    })
    health = _per_day(health_df, "日期時間", {
        "HRV(avg)": "HRV日均", "HRV.avg(7 days)": "HRV七日平均",
        "HRV(status)": "Health_HRV狀態", "Vo2max": "Vo2max",
        "EnduranceScore": "EnduranceScore", "Weight(kg)": "體重kg",
        "LactateThresholdHR": "乳酸閾值心率",
    })

    parts = [p for p in (wellness, sleep, health) if not p.empty]
    if not parts:
        return pd.DataFrame(columns=RECOVERY_COLUMNS)

    merged = parts[0]
    for p in parts[1:]:
        merged = merged.join(p, how="outer", rsuffix="_dup")

    # 缺的欄位補空值，之後統一轉數字
    for col in ("Wellness_HRV", "Wellness靜息心率", "睡眠靜息心率", "夜間HRV", "HRV日均",
                "HRV七日平均", "睡眠總分", "睡眠時數", "深層睡眠h", "REM睡眠h",
                "淺層睡眠h", "清醒時數h", "平均血氧", "最低血氧", "平均呼吸速率",
                "平均睡眠壓力", "皮膚溫度差異", "BodyBattery", "BodyBattery恢復量",
                "恢復評分", "睡眠評分", "壓力分數", "Vo2max", "EnduranceScore",
                "體重kg", "乳酸閾值心率"):
        if col not in merged.columns:
            merged[col] = pd.NA
        merged[col] = pd.to_numeric(merged[col], errors="coerce")
    for col in ("壓力程度", "疲勞程度", "肌肉痠痛", "今日建議狀態",
                "睡眠HRV狀態", "Health_HRV狀態"):
        if col not in merged.columns:
            merged[col] = None

    # HRV主值：夜間HRV（睡眠期間平均）優先，其次Wellness HRV，最後Health Metrics
    # 的HRV(avg)。三者通常是Garmin同一個數字，優先序只是為了「某來源當天沒資料時
    # 還能補上」，避免基準線出現缺口。
    merged["HRV主值"] = merged["夜間HRV"].fillna(merged["Wellness_HRV"]).fillna(merged["HRV日均"])
    merged["靜息心率"] = merged["睡眠靜息心率"].fillna(merged["Wellness靜息心率"])
    merged["HRV狀態"] = merged["睡眠HRV狀態"].fillna(merged["Health_HRV狀態"])

    # 只保留要求日期範圍內的列；但基準線要用到範圍之前的資料才準，
    # 所以先在「全部資料」上算滾動平均，最後才裁切範圍。
    merged = merged.sort_index()
    merged.index = pd.to_datetime(merged.index)
    full_index = pd.date_range(merged.index.min(), merged.index.max(), freq="D")
    daily = merged.reindex(full_index)

    hrv = daily["HRV主值"]
    daily["HRV_7日均"] = hrv.rolling("7D", min_periods=3).mean()
    daily["HRV_28日均"] = hrv.rolling("28D", min_periods=14).mean()
    daily["HRV相對基準百分比"] = (daily["HRV_7日均"] / daily["HRV_28日均"] - 1) * 100

    rhr = daily["靜息心率"]
    rhr_7 = rhr.rolling("7D", min_periods=3).mean()
    rhr_28 = rhr.rolling("28D", min_periods=14).mean()
    daily["靜息心率_7日均"] = rhr_7
    daily["靜息心率相對基準"] = rhr_7 - rhr_28  # 單位bpm，正值＝短期靜息心率高於自己的長期基準

    daily["睡眠時數_7日均"] = daily["睡眠時數"].rolling("7D", min_periods=3).mean()

    # 只輸出「真的有任何原始資料」的日子（reindex補出來的空白天不寫進D1），
    # 並裁切到要求範圍。
    raw_cols = [c for c in RECOVERY_COLUMNS
                if c not in ("日期", "HRV_7日均", "HRV_28日均", "HRV相對基準百分比",
                             "靜息心率_7日均", "靜息心率相對基準", "睡眠時數_7日均")]
    has_raw = daily[raw_cols].notna().any(axis=1)
    daily = daily[has_raw]
    daily = daily[(daily.index >= pd.Timestamp(date_start)) & (daily.index <= pd.Timestamp(date_end))]

    daily = daily.copy()
    daily["日期"] = daily.index.strftime("%Y-%m-%d")
    for col in RECOVERY_COLUMNS:
        if col not in daily.columns:
            daily[col] = None
    out = daily[RECOVERY_COLUMNS].reset_index(drop=True)
    for col in ("HRV_7日均", "HRV_28日均", "HRV相對基準百分比", "靜息心率_7日均",
                "靜息心率相對基準", "睡眠時數_7日均"):
        out[col] = out[col].round(2)
    return out


# ----------------------------------------------------------------------
# 週彙總：把每日恢復面資料彙總成「一週一列」，寫進 Weekly Resilience Metrics
# ----------------------------------------------------------------------
# 週的範圍＝週結束日（週日）往前推6天，共7天（週一~週日）。睡眠欄位用的是
# 「醒來日期」，所以週一早上醒來的那一晚算進這週。
# 這些欄位在Notion週表/D1週表是「選填」的：Notion沒建對應屬性會自動跳過並警告，
# D1沒ALTER TABLE也會自動跳過並警告（見notion_analysis.py）。
RECOVERY_WEEKLY_NUMBER_FIELDS = [
    "恢復面資料天數",
    "本週HRV平均", "週末HRV相對基準百分比",
    "本週靜息心率平均", "週末靜息心率相對基準",
    "本週平均睡眠總分", "本週深層睡眠平均h", "本週REM睡眠平均h",
    "本週BodyBattery平均", "本週恢復評分平均",
    "本週疲勞高天數", "本週痠痛高天數", "本週壓力高天數",
]
RECOVERY_WEEKLY_TEXT_FIELDS = ["恢復面評語"]
RECOVERY_WEEKLY_FIELDS = RECOVERY_WEEKLY_NUMBER_FIELDS + RECOVERY_WEEKLY_TEXT_FIELDS


def _mean_or_none(series, digits=2):
    vals = pd.to_numeric(series, errors="coerce").dropna()
    return round(float(vals.mean()), digits) if len(vals) else None


def _last_valid(series):
    vals = pd.to_numeric(series, errors="coerce").dropna()
    return float(vals.iloc[-1]) if len(vals) else None


def _count_high(series) -> int:
    """選項文字含「高」才算（疲勞程度/肌肉痠痛/壓力程度的選項名稱不一定相同）。"""
    return int(sum(1 for v in series if isinstance(v, str) and "高" in v))


def summarize_recovery_week(recovery_df, week_end_date) -> dict:
    """回傳這一週的恢復面彙總（欄位為 RECOVERY_WEEKLY_FIELDS）。
    recovery_df是build_daily_recovery()的輸出；week_end_date是週結束日
    （datetime.date或可轉成日期的值）。這週一天恢復面資料都沒有時回傳空dict，
    呼叫端 row.update({}) 就等於不寫任何恢復面欄位。"""
    if recovery_df is None or len(recovery_df) == 0:
        return {}
    end = pd.Timestamp(week_end_date).tz_localize(None).normalize()
    days = {(end - pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)}
    week = recovery_df[recovery_df["日期"].isin(days)].sort_values("日期")
    if week.empty:
        return {}

    out = {
        "恢復面資料天數": int(len(week)),
        "本週HRV平均": _mean_or_none(week["HRV主值"], 1),
        "週末HRV相對基準百分比": _last_valid(week["HRV相對基準百分比"]),
        "本週靜息心率平均": _mean_or_none(week["靜息心率"], 1),
        "週末靜息心率相對基準": _last_valid(week["靜息心率相對基準"]),
        "本週平均睡眠總分": _mean_or_none(week["睡眠總分"], 1),
        "本週深層睡眠平均h": _mean_or_none(week["深層睡眠h"], 2),
        "本週REM睡眠平均h": _mean_or_none(week["REM睡眠h"], 2),
        "本週BodyBattery平均": _mean_or_none(week["BodyBattery"], 1),
        "本週恢復評分平均": _mean_or_none(week["恢復評分"], 1),
        "本週疲勞高天數": _count_high(week["疲勞程度"]),
        "本週痠痛高天數": _count_high(week["肌肉痠痛"]),
        "本週壓力高天數": _count_high(week["壓力程度"]),
    }
    for k in ("週末HRV相對基準百分比", "週末靜息心率相對基準"):
        if out[k] is not None:
            out[k] = round(out[k], 2)

    # 規則式評語（跟儀表板風險等級同一組切點：HRV 5%/10%、靜息心率 3/5 bpm）
    parts, flags = [], 0
    hrv = out["週末HRV相對基準百分比"]
    if hrv is not None:
        if hrv <= -10:
            parts.append(f"HRV 7日均比28日基準低{abs(hrv):.1f}%，恢復明顯偏低"); flags += 1
        elif hrv <= -5:
            parts.append(f"HRV 7日均比28日基準低{abs(hrv):.1f}%，恢復有偏低趨勢"); flags += 1
        elif hrv >= 5:
            parts.append(f"HRV 7日均高於28日基準{hrv:.1f}%，恢復良好")
        else:
            parts.append("HRV接近個人基準")
    rhr = out["週末靜息心率相對基準"]
    if rhr is not None and rhr >= 3:
        parts.append(f"靜息心率7日均比基準高{rhr:.1f} bpm"); flags += 1
    sleep_h = _mean_or_none(week["睡眠時數"], 2)
    if sleep_h is not None and sleep_h < 6.5:
        parts.append(f"本週平均睡眠僅{sleep_h:.1f}小時"); flags += 1
    if out["本週疲勞高天數"] >= 3:
        parts.append(f"主觀疲勞「高」達{out['本週疲勞高天數']}天")
    if not flags and not any("疲勞" in p for p in parts):
        parts.append("恢復面指標大致在個人基準內")
    prefix = "【恢復面雙指標異常】" if (hrv is not None and hrv <= -5 and rhr is not None and rhr >= 3) else ""
    out["恢復面評語"] = prefix + "；".join(parts)
    return out


# ----------------------------------------------------------------------
# 日彙總：把每日恢復面資料對應到 Daily Training Load（Notion日表 / D1 daily_training_load）
# ----------------------------------------------------------------------
# key＝日表欄位名稱，value＝daily_recovery_metrics 裡的來源欄位。
# 日期對齊跟恢復面總表一樣：睡眠欄位是「前一晚」，日期是醒來那天。
RECOVERY_DAILY_NUMBER_MAP = {
    "當日HRV": "HRV主值",
    "HRV_7日均": "HRV_7日均",
    "HRV_28日均": "HRV_28日均",
    "HRV相對基準百分比": "HRV相對基準百分比",
    "靜息心率": "靜息心率",
    "靜息心率相對基準": "靜息心率相對基準",
    "睡眠總分": "睡眠總分",
    "睡眠時數": "睡眠時數",
    "BodyBattery": "BodyBattery",
    "恢復評分": "恢復評分",
}
RECOVERY_DAILY_SELECT_FIELDS = ["疲勞程度", "肌肉痠痛", "壓力程度"]
RECOVERY_DAILY_NUMBER_FIELDS = list(RECOVERY_DAILY_NUMBER_MAP)
RECOVERY_DAILY_FIELDS = RECOVERY_DAILY_NUMBER_FIELDS + RECOVERY_DAILY_SELECT_FIELDS


def recovery_daily_lookup(recovery_df) -> dict:
    """回傳 {'YYYY-MM-DD': {日表欄位名: 值}}，沒有資料的日期不會出現在結果裡。
    數值欄位缺值是None，Select欄位缺值也是None（不會是NaN）。"""
    if recovery_df is None or len(recovery_df) == 0:
        return {}
    out = {}
    for rec in recovery_df.to_dict(orient="records"):
        item = {}
        for dst, src in RECOVERY_DAILY_NUMBER_MAP.items():
            v = rec.get(src)
            item[dst] = None if v is None or pd.isna(v) else float(v)
        for name in RECOVERY_DAILY_SELECT_FIELDS:
            v = rec.get(name)
            item[name] = v if isinstance(v, str) and v.strip() else None
        out[rec["日期"]] = item
    return out
