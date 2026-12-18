# -*- coding: utf-8 -*-
"""
training_load_psychology.py — 從 Garmin 活動摘要 CSV（Activities_Summary 全量匯出）
計算三個新的心理韌性代理指標：

1. 訓練單調度(Monotony) / 壓力(Strain)：Foster(1998) session-RPE法的日常變體，
   用「訓練負荷」欄位計算，文獻上跟情緒困擾(POMS Total Mood Disturbance)、
   過度訓練症候群有關聯。
2. 個人紀錄(PR)前的訓練型態：借用 Bandura 自我效能理論「精熟經驗」的構念，
   比較 PR 發生前幾週 vs. 全期平均的訓練單調度/頻率，找出是否有可辨識的
   前置訓練型態。
3. 訓練強度分佈 / 自我調節指數：依「訓練效果」欄位把每次訓練分成
   easy / moderate(灰色地帶) / hard 三區，計算灰色地帶比例，
   借用 polarized/pyramidal 訓練分佈文獻的「hard day–easy day」概念，
   當作自我調節（延遲享樂、不隨意衝強度）的行為代理。
4. 跑姿動態趨勢（垂直振幅/觸地時間/垂直比/步頻/步幅長度）：文獻上垂直比隨疲勞
   上升是「跑步經濟性下降」的訊號，步頻長期下降則跟神經肌肉疲勞/過度訓練有關
   （方向與垂直比相反），這些是跟心率解耦率互補、但來自不同感測器的獨立疲勞
   代理指標。同時比對「高負荷+高單調度」警示週之後的跑姿變化，看兩種獨立訊號
   是否互相佐證。
5. 功率效率係數(Efficiency Factor)趨勢：借用自行車訓練圈成熟的EF概念
   （速度/功率），延伸到跑步功率資料，追蹤同樣功率輸出下配速是否進步，
   是另一個獨立於心率的體能適應代理指標。
6. CTL/ATL/TSB（體能-疲勞-狀態模型）：Banister(1975)提出、後來被Coggan等人
   發展成TrainingPeaks等平台核心引擎的訓練負荷模型，用每日訓練負荷的兩條
   不同時間常數指數移動平均（長期=體能，短期=疲勞）算出「狀態(TSB)」分數，
   是運動科學裡對「累積疲勞/恢復是否足夠」最成熟的量化框架。

⚠️ 使用限制：這些全部是「行為代理指標」，不是心理測驗分數，
   解讀方式與限制詳見 docs/METHODOLOGY.md。
"""

import re
import pandas as pd
import numpy as np


# ----------------------------------------------------------------------
# 1. 資料讀取
# ----------------------------------------------------------------------

def parse_chinese_datetime(s: str):
    if pd.isna(s):
        return pd.NaT
    m = re.match(r"(\d+)年(\d+)月(\d+)日\s+(?:上午|下午)?\s*(\d+):(\d+)", str(s))
    if not m:
        return pd.NaT
    y, mo, d, h, mi = map(int, m.groups())
    return pd.Timestamp(year=y, month=mo, day=d, hour=h, minute=mi)


def parse_pace_to_sec_per_km(s: str) -> float:
    """'8:47 min/km' -> 527.0（秒/公里）"""
    if pd.isna(s):
        return np.nan
    m = re.match(r"(\d+):(\d+)", str(s))
    if not m:
        return np.nan
    return int(m.group(1)) * 60 + int(m.group(2))


def load_full_summary(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path, encoding="utf-8-sig")
    df["日期時間"] = df["日期"].apply(parse_chinese_datetime)
    df["訓練負荷"] = pd.to_numeric(df["訓練負荷"], errors="coerce")
    df["有氧"] = pd.to_numeric(df["有氧"], errors="coerce")
    df["無氧"] = pd.to_numeric(df["無氧"], errors="coerce")
    df["距離"] = pd.to_numeric(df["距離"], errors="coerce")
    df["是否PR"] = df["個人紀錄"].astype(str).str.strip().eq("Yes")
    # 跑姿/生物力學動態欄位（並非每筆活動都有，例如騎車/步行通常沒有這幾個值）
    for col in ("垂直振幅", "觸地時間", "垂直比", "步頻", "步幅長度", "平均功率"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "平均配速" in df.columns:
        df["平均配速_秒每公里"] = df["平均配速"].apply(parse_pace_to_sec_per_km)
    df = df.sort_values("日期時間", kind="stable").reset_index(drop=True)
    return df


# ----------------------------------------------------------------------
# 2. 訓練單調度 (Monotony) / 壓力 (Strain)
# ----------------------------------------------------------------------

def compute_daily_load_series(df: pd.DataFrame, end_date=None) -> pd.Series:
    """把訓練負荷依日期加總，缺失值視為0（無訓練負荷紀錄的活動，如部分健走/騎乘），
    並補上完整日期序列（含沒有訓練的日子=0），這是Foster monotony計算的必要前提
    （day-to-day變異度要包含休息日，不然會低估變異）。

    end_date（選填，'YYYY-MM-DD'字串或日期）：預設序列只到「最後一筆活動」那天
    就停。如果最後一次訓練之後連休好幾天，這些休息日不會出現在序列裡，
    CTL/ATL/TSB就會停在舊值直到下次訓練。給end_date就會把序列補到那天，
    最後一筆活動之後的日子當作0負荷（休息日）。end_date比最後一筆活動早時
    不截斷，只會往後補、不會刪資料。⚠️ 代價：活動如果只是還沒同步進Notion，
    也會被當成休息日，等活動補進來後重跑一次就會校正。"""
    daily = df.dropna(subset=["日期時間"]).copy()
    daily["日期"] = daily["日期時間"].dt.normalize()
    daily_load = daily.groupby("日期")["訓練負荷"].sum(min_count=1).fillna(0)

    range_end = daily_load.index.max()
    if end_date is not None:
        requested_end = pd.Timestamp(end_date)
        if daily_load.index.tz is not None and requested_end.tzinfo is None:
            requested_end = requested_end.tz_localize(daily_load.index.tz)
        requested_end = requested_end.normalize()
        if requested_end > range_end:
            range_end = requested_end
    full_range = pd.date_range(daily_load.index.min(), range_end, freq="D")
    daily_load = daily_load.reindex(full_range, fill_value=0)
    return daily_load


def compute_weekly_monotony_strain(df: pd.DataFrame) -> pd.DataFrame:
    daily_load = compute_daily_load_series(df)

    weekly = daily_load.resample("W")
    rows = []
    for week_end, group in weekly:
        if len(group) < 7:
            continue  # 不完整的頭尾週不計算，避免失真
        mean_load = group.mean()
        std_load = group.std()
        total_load = group.sum()
        monotony = mean_load / std_load if std_load > 0 else np.nan
        strain = total_load * monotony if pd.notna(monotony) else np.nan
        rows.append({
            "週結束日期": week_end,
            "週總負荷": round(float(total_load), 1),
            "週平均日負荷": round(float(mean_load), 1),
            "週負荷標準差": round(float(std_load), 2),
            "Monotony": round(float(monotony), 3) if pd.notna(monotony) else None,
            "Strain": round(float(strain), 1) if pd.notna(strain) else None,
        })
    result = pd.DataFrame(rows)

    if len(result) >= 3:
        median_monotony = result["Monotony"].median()
        median_strain = result["Strain"].median()
        result["風險評語"] = result.apply(
            lambda r: (
                "高負荷+高單調度，需留意過度訓練/情緒耗竭風險"
                if (r["Monotony"] is not None and r["Strain"] is not None
                    and r["Monotony"] > median_monotony * 1.3 and r["Strain"] > median_strain * 1.3)
                else "正常範圍"
            ),
            axis=1,
        )
    return result


# ----------------------------------------------------------------------
# 3. 個人紀錄(PR)前的訓練型態
# ----------------------------------------------------------------------

def analyze_pr_context(df: pd.DataFrame, weeks_before: int = 3) -> list:
    """比較每次PR發生前 N 週 vs. 全期基準的訓練單調度與頻率"""
    daily_load = compute_daily_load_series(df)
    overall_mean = daily_load.mean()
    overall_std = daily_load.std()
    overall_monotony = overall_mean / overall_std if overall_std > 0 else np.nan

    pr_rows = df[df["是否PR"]].dropna(subset=["日期時間"])
    results = []
    for _, pr in pr_rows.iterrows():
        pr_date = pr["日期時間"].normalize()
        window_start = pr_date - pd.Timedelta(weeks=weeks_before)
        window = daily_load[(daily_load.index >= window_start) & (daily_load.index < pr_date)]
        if len(window) < 7:
            continue
        w_mean, w_std = window.mean(), window.std()
        w_monotony = w_mean / w_std if w_std > 0 else np.nan

        results.append({
            "PR日期": pr_date.date().isoformat(),
            "活動": pr.get("活動名稱", ""),
            "PR前訓練頻率(次/週)": round(float((window > 0).sum() / weeks_before), 2),
            "PR前平均日負荷": round(float(w_mean), 1),
            "PR前Monotony": round(float(w_monotony), 3) if pd.notna(w_monotony) else None,
            "全期基準Monotony": round(float(overall_monotony), 3) if pd.notna(overall_monotony) else None,
            "相對基準變化": (
                f"{(w_monotony/overall_monotony - 1)*100:+.1f}%"
                if pd.notna(w_monotony) and pd.notna(overall_monotony) and overall_monotony > 0
                else None
            ),
        })
    return results


# ----------------------------------------------------------------------
# 4. 訓練強度分佈 / 自我調節指數
# ----------------------------------------------------------------------

ZONE_MAP = {
    "Recovery": "easy",
    "Aerobic Base": "easy",
    "Base": "easy",
    "Tempo": "moderate",
    "Lactate Threshold": "moderate",
    "Threshold": "moderate",
    "VO2Max": "hard",
    "Anaerobic Capacity": "hard",
    "Speed": "hard",
}


def compute_intensity_distribution(df: pd.DataFrame) -> dict:
    df = df.copy()
    df["強度區"] = df["訓練效果"].map(ZONE_MAP).fillna("未分類")

    counts = df["強度區"].value_counts()
    total = counts.sum()
    dist = {zone: round(float(counts.get(zone, 0) / total * 100), 1) for zone in ["easy", "moderate", "hard", "未分類"]}

    result = {
        "各強度區佔比(%)": dist,
        "灰色地帶比例(moderate%)": dist["moderate"],
    }

    # hard-day-easy-day 檢查：每次 moderate/hard 訓練後，下一次訓練是否為 easy
    df_sorted = df.dropna(subset=["日期時間"]).sort_values("日期時間", kind="stable").reset_index(drop=True)
    checks = []
    for i in range(len(df_sorted) - 1):
        zone = df_sorted.loc[i, "強度區"]
        if zone in ("moderate", "hard"):
            next_zone = df_sorted.loc[i + 1, "強度區"]
            checks.append(next_zone == "easy")
    if checks:
        result["hard/moderate後接easy比例(%)"] = round(float(np.mean(checks)) * 100, 1)
    else:
        result["hard/moderate後接easy比例(%)"] = None

    if dist["moderate"] < 15 and dist["hard"] < 15:
        result["訓練分佈評語"] = "以低強度為主，屬於典型有氧基礎期，暫無足夠hard/moderate樣本評估hard-day-easy-day自我調節模式"
    elif result["hard/moderate後接easy比例(%)"] is not None and result["hard/moderate後接easy比例(%)"] >= 70:
        result["訓練分佈評語"] = "hard-day-easy-day 節奏遵從度高，自我調節/延遲享樂行為訊號佳"
    else:
        result["訓練分佈評語"] = "hard/moderate訓練後接輕鬆日的比例偏低，值得留意是否有連續高強度堆疊的傾向"

    return result


# ----------------------------------------------------------------------
# 5. 跑姿動態趨勢（垂直振幅 / 觸地時間 / 垂直比）
# ----------------------------------------------------------------------

FORM_METRICS = ["垂直振幅", "觸地時間", "垂直比", "步頻", "步幅長度"]


def compute_running_form_trend(df: pd.DataFrame, min_samples: int = 6) -> dict:
    """長期跑姿趨勢：把早期1/3活動 vs. 近期1/3活動的平均值相比，
    並算一個簡單的線性趨勢斜率。垂直比是文獻上方向性最明確的一個
    （上升=經濟性下降=疲勞蓄積訊號），另外兩個作為輔助佐證。"""
    d = df.dropna(subset=["日期時間"]).sort_values("日期時間", kind="stable")
    result = {}

    for metric in FORM_METRICS:
        if metric not in d.columns:
            result[metric] = {"評語": "這個欄位在你的資料裡不存在，略過"}
            continue
        sub = d.dropna(subset=[metric])
        n = len(sub)
        if n < min_samples:
            result[metric] = {"資料筆數": n, "評語": "樣本不足，無法判斷趨勢"}
            continue

        x = np.arange(n)
        y = sub[metric].to_numpy(dtype=float)
        slope = float(np.polyfit(x, y, 1)[0])

        third = max(n // 3, 1)
        early_mean = float(sub[metric].iloc[:third].mean())
        recent_mean = float(sub[metric].iloc[-third:].mean())
        pct_change = (recent_mean - early_mean) / early_mean * 100 if early_mean else None

        result[metric] = {
            "資料筆數": n,
            "早期平均": round(early_mean, 2),
            "近期平均": round(recent_mean, 2),
            "變化(%)": round(pct_change, 1) if pct_change is not None else None,
            "趨勢斜率": round(slope, 5),
        }

    # 垂直比是文獻上方向性最明確的疲勞代理指標，額外給評語
    vr = result.get("垂直比", {})
    chg = vr.get("變化(%)")
    if chg is not None:
        if chg > 5:
            vr["跑步經濟性評語"] = "垂直比上升，疑似跑步經濟性下降/疲勞蓄積訊號，建議對照訓練單調度/壓力趨勢是否同步惡化"
        elif chg < -5:
            vr["跑步經濟性評語"] = "垂直比下降，跑步經濟性進步中"
        else:
            vr["跑步經濟性評語"] = "持平"

    # 步頻的方向性跟垂直比相反：文獻上步頻長期下降跟神經肌肉疲勞/過度訓練有關
    cad = result.get("步頻", {})
    chg_cad = cad.get("變化(%)")
    if chg_cad is not None:
        if chg_cad < -3:
            cad["步頻穩定度評語"] = "步頻下降，文獻上與神經肌肉疲勞或過度訓練有關聯，值得留意"
        elif chg_cad > 3:
            cad["步頻穩定度評語"] = "步頻上升，通常視為跑步機械效率/神經肌肉狀態改善的訊號"
        else:
            cad["步頻穩定度評語"] = "持平"

    return result


def analyze_form_after_high_strain(df: pd.DataFrame, weekly_ms: pd.DataFrame = None) -> list:
    """交叉比對：「高負荷+高單調度」警示週之後的下一週，跑姿(垂直比)
    是否明顯偏離全期基準。這是拿兩個獨立資料來源（訓練負荷 vs. 跑姿感測器）
    互相佐證的疲勞訊號，比單一指標更有說服力。"""
    if weekly_ms is None:
        weekly_ms = compute_weekly_monotony_strain(df)

    if weekly_ms is None or len(weekly_ms) == 0 or "風險評語" not in weekly_ms.columns:
        return []

    flagged = weekly_ms[weekly_ms["風險評語"].astype(str).str.contains("高負荷")]
    if flagged.empty or "垂直比" not in df.columns:
        return []

    d = df.dropna(subset=["日期時間", "垂直比"])
    if len(d) < 6:
        return []
    baseline_mean = float(d["垂直比"].mean())

    results = []
    for _, row in flagged.iterrows():
        week_end = row["週結束日期"]
        window = d[(d["日期時間"] > week_end) & (d["日期時間"] <= week_end + pd.Timedelta(days=7))]
        if len(window) == 0:
            continue
        w_mean = float(window["垂直比"].mean())
        pct = (w_mean - baseline_mean) / baseline_mean * 100 if baseline_mean else None
        results.append({
            "高負荷警示週結束日期": week_end.date().isoformat(),
            "次週跑姿樣本數": len(window),
            "次週垂直比平均": round(w_mean, 2),
            "全期基準垂直比": round(baseline_mean, 2),
            "相對基準變化(%)": round(pct, 1) if pct is not None else None,
            "評語": (
                "跑姿在高負荷警示週後明顯惡化，與訓練負荷訊號互相佐證疲勞風險"
                if pct is not None and pct > 5
                else "跑姿未明顯惡化，訓練負荷警示暫未反映在跑姿數據上"
            ),
        })
    return results


# ----------------------------------------------------------------------
# 6. 功率效率係數 (Efficiency Factor) 趨勢
# ----------------------------------------------------------------------

def compute_power_efficiency_trend(df: pd.DataFrame, min_samples: int = 6) -> dict:
    """借用自行車訓練圈的Efficiency Factor概念：EF = 速度 / 功率。
    數值越高代表同樣功率輸出下跑得越快（體能/跑步經濟性越好），
    長期趨勢上升是獨立於心率的另一個「進步中」訊號。"""
    if "平均功率" not in df.columns or "平均配速_秒每公里" not in df.columns:
        return {"評語": "資料裡沒有「平均功率」或「平均配速」欄位，無法計算"}

    d = df.dropna(subset=["日期時間", "平均功率", "平均配速_秒每公里"]).copy()
    d = d[(d["平均功率"] > 0) & (d["平均配速_秒每公里"] > 0)]
    d = d.sort_values("日期時間", kind="stable")
    n = len(d)
    if n < min_samples:
        return {"資料筆數": n, "評語": "樣本不足，無法判斷趨勢"}

    speed_mps = 1000.0 / d["平均配速_秒每公里"]
    ef = speed_mps / d["平均功率"]

    third = max(n // 3, 1)
    early_mean = float(ef.iloc[:third].mean())
    recent_mean = float(ef.iloc[-third:].mean())
    pct_change = (recent_mean - early_mean) / early_mean * 100 if early_mean else None

    x = np.arange(n)
    slope = float(np.polyfit(x, ef.to_numpy(dtype=float), 1)[0])

    if pct_change is not None:
        if pct_change > 5:
            comment = "功率效率提升，同樣功率輸出下配速變快，體能/跑步經濟性進步中"
        elif pct_change < -5:
            comment = "功率效率下降，同樣功率輸出下配速變慢，留意疲勞累積或恢復不足"
        else:
            comment = "持平"
    else:
        comment = None

    return {
        "資料筆數": n,
        "早期平均EF": round(early_mean, 4),
        "近期平均EF": round(recent_mean, 4),
        "變化(%)": round(pct_change, 1) if pct_change is not None else None,
        "趨勢斜率": round(slope, 6),
        "評語": comment,
    }


# ----------------------------------------------------------------------
# 7. CTL / ATL / TSB（體能-疲勞-狀態模型，Banister 1975）
# ----------------------------------------------------------------------

def compute_ctl_atl_tsb(df: pd.DataFrame, ctl_days: int = 42, atl_days: int = 7,
                        end_date=None) -> pd.DataFrame:
    """Banister impulse-response模型的常見實作版本（跟TrainingPeaks等平台
    採用的公式一致）：
        CTL（Chronic Training Load，體能）= 訓練負荷的42天指數移動平均
        ATL（Acute Training Load，疲勞）  = 訓練負荷的7天指數移動平均
        TSB（Training Stress Balance，狀態）= 前一天的 CTL − 前一天的 ATL
    TSB數值越負代表當下背負的疲勞相對體能基礎越重（過度訓練/恢復不足風險），
    越正代表相對輕鬆/減量中。這些方向性判斷是業界慣例參考值，非嚴格醫學閾值，
    個體差異大，僅供參考。"""
    daily_load = compute_daily_load_series(df, end_date=end_date)
    ctl_alpha = 1 - np.exp(-1.0 / ctl_days)
    atl_alpha = 1 - np.exp(-1.0 / atl_days)

    ctl, atl = 0.0, 0.0
    rows = []
    for date, load in daily_load.items():
        tsb = ctl - atl  # 以「今天開始前」累積的體能/疲勞為準
        ctl = ctl + (load - ctl) * ctl_alpha
        atl = atl + (load - atl) * atl_alpha
        rows.append({
            "日期": date,
            "當日訓練負荷": round(float(load), 1),
            "CTL_體能": round(float(ctl), 1),
            "ATL_疲勞": round(float(atl), 1),
            "TSB_狀態": round(float(tsb), 1),
        })
    result = pd.DataFrame(rows)

    def _label(tsb):
        if tsb < -25:
            return "高疲勞，過度訓練/情緒耗竭風險較高"
        elif tsb < -10:
            return "訓練壓力大，屬於生產性訓練期（正常，但需要搭配足夠恢復）"
        elif tsb <= 5:
            return "體能疲勞平衡，穩定訓練狀態"
        else:
            return "恢復充足/減量中"

    result["狀態評語"] = result["TSB_狀態"].apply(_label)
    return result


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "Activities_Summary.csv"
    df = load_full_summary(path)

    print(f"共讀取 {len(df)} 筆活動\n")

    print("=== 訓練單調度 / 壓力（週） ===")
    ms = compute_weekly_monotony_strain(df)
    if len(ms):
        print(ms.to_string(index=False))
    else:
        print("資料週數不足，無法計算")

    print("\n=== 個人紀錄(PR)前訓練型態 ===")
    pr_ctx = analyze_pr_context(df)
    if pr_ctx:
        for r in pr_ctx:
            print(r)
    else:
        print("PR筆數不足或前置窗口資料不足，無法分析")

    print("\n=== 訓練強度分佈 / 自我調節指數 ===")
    dist = compute_intensity_distribution(df)
    for k, v in dist.items():
        print(f"{k}: {v}")

    print("\n=== 跑姿動態趨勢 ===")
    form = compute_running_form_trend(df)
    for metric, v in form.items():
        print(f"{metric}: {v}")

    print("\n=== 高負荷警示週之後的跑姿反應 ===")
    form_after = analyze_form_after_high_strain(df, weekly_ms=ms)
    if form_after:
        for r in form_after:
            print(r)
    else:
        print("沒有被標記的高負荷警示週，或跑姿資料不足，無法比對")

    print("\n=== 功率效率係數(EF)趨勢 ===")
    ef = compute_power_efficiency_trend(df)
    for k, v in ef.items():
        print(f"{k}: {v}")

    print("\n=== CTL/ATL/TSB（體能-疲勞-狀態，最近14天） ===")
    tsb_df = compute_ctl_atl_tsb(df)
    if len(tsb_df):
        print(tsb_df.tail(14).to_string(index=False))
        latest = tsb_df.iloc[-1]
        print(f"\n最新狀態（{latest['日期'].date()}）：CTL={latest['CTL_體能']}　"
              f"ATL={latest['ATL_疲勞']}　TSB={latest['TSB_狀態']}　→ {latest['狀態評語']}")
    else:
        print("資料不足，無法計算")
