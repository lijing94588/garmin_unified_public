# -*- coding: utf-8 -*-
"""
wellness_analysis.py — 訓練負荷 × Wellness(HRV/恢復評分/壓力分數) ×
Sleep(睡眠總分/睡眠時數) 跨資料源分析。

四個構念：
1. 生理壓力佐證評語：比照 training_load_psychology.py 的
   analyze_form_after_high_strain()，在「高負荷+高單調度」警示週的次週，
   比較 HRV/恢復評分/Body Battery/壓力分數 是否佐證訓練負荷發出的警示。
   這是第三個獨立資料來源的交叉驗證（訓練負荷公式、跑步生物力學、現在
   加上自律神經壓力訊號），比單一指標更有說服力。
   ⚠️ 壓力分數的方向跟其他三項相反：HRV/恢復評分/Body Battery是「下降」
   代表變差，壓力分數是「上升」代表變差，判斷時要分開處理方向。
2. 訓練負荷→次夜睡眠品質：文獻上訓練負荷增加會預測當晚睡眠品質下降
   （Hrozanova et al. 2020, 61天前瞻性研究），這裡比較高負荷日 vs
   低負荷日之後的睡眠總分。
3. 恢復日品質檢驗：休息日（前一天訓練負荷=0）隔天的HRV/恢復評分/
   Body Battery/壓力分數，以及休息日當晚的睡眠總分，有沒有真的比訓練日
   更好，驗證「恢復」是不是真實發生，而不只是訓練負荷數字上的休息。
4. 睡眠負債累積：Sleep資料庫沒有內建「建議睡眠時數」欄位可以直接對照，
   這裡用一個假設基準（預設8小時，可調整）計算最近N天的累積睡眠負債，
   並跟同期的ATL（近期疲勞）一起看，判斷是不是「訓練壓力+睡眠負債」
   同時偏高。

⚠️ 使用限制：這些全部是「行為/生理代理指標」，不是心理測驗分數，
   解讀方式與限制詳見 docs/METHODOLOGY.md。文獻也明確提醒不要只靠單一
   指標判斷過度訓練，要搭配其他指標一起看——這正是本模組存在的原因：
   拿獨立的生理資料來源互相佐證，而不是單獨下結論。
"""

import pandas as pd
import numpy as np

from src.resilience.training_load_psychology import compute_daily_load_series, compute_ctl_atl_tsb

# 每個生理指標「數值變差」的方向不一樣：
# True = 數值下降代表變差（HRV/恢復評分/Body Battery/睡眠總分都是這樣）
# False = 數值上升代表變差（壓力分數是這樣，壓力越大分數越高）
HIGHER_IS_BETTER = {
    "HRV": True,
    "恢復評分": True,
    "Body Battery": True,
    "壓力分數": False,
    "睡眠總分": True,
}


def _pct_change_is_bad(metric: str, pct_change: float, threshold: float = 5.0) -> bool:
    """判斷某個指標的百分比變化是否落在「變差」的方向，統一處理
    HIGHER_IS_BETTER=False（壓力分數）跟其他指標方向相反的情況。"""
    higher_is_better = HIGHER_IS_BETTER.get(metric, True)
    if higher_is_better:
        return pct_change < -threshold
    return pct_change > threshold


def compute_recovery_after_high_strain(df: pd.DataFrame, weekly_ms: pd.DataFrame,
                                        wellness_df: pd.DataFrame) -> list:
    """高負荷警示週之後的HRV/恢復評分/Body Battery/壓力分數反應。
    邏輯跟training_load_psychology.analyze_form_after_high_strain()完全對應，
    只是把「跑姿」換成「Wellness生理指標」，並且涵蓋壓力分數（方向跟其他
    三項相反，用_pct_change_is_bad()統一處理）。"""
    if wellness_df is None or wellness_df.empty or weekly_ms is None or len(weekly_ms) == 0:
        return []
    if "風險評語" not in weekly_ms.columns:
        return []

    flagged = weekly_ms[weekly_ms["風險評語"].astype(str).str.contains("高負荷")]
    if flagged.empty:
        return []

    metrics = ["HRV", "恢復評分", "Body Battery", "壓力分數"]
    results = []
    for _, row in flagged.iterrows():
        week_end = row["週結束日期"]
        window = wellness_df[
            (wellness_df["日期時間"] > week_end) & (wellness_df["日期時間"] <= week_end + pd.Timedelta(days=7))
        ]
        if len(window) == 0:
            continue

        baseline = wellness_df
        entry = {"高負荷警示週結束日期": week_end.date().isoformat(), "次週樣本數": len(window)}

        bad_signals = []
        for metric in metrics:
            if metric not in window.columns or window[metric].dropna().empty:
                continue
            w_mean = float(window[metric].mean())
            baseline_mean = float(baseline[metric].mean())
            if baseline_mean == 0 or pd.isna(baseline_mean) or pd.isna(w_mean):
                continue
            pct = (w_mean - baseline_mean) / baseline_mean * 100
            entry[f"次週{metric}平均"] = round(w_mean, 1)
            entry[f"全期基準{metric}"] = round(baseline_mean, 1)
            entry[f"{metric}變化(%)"] = round(pct, 1)
            if _pct_change_is_bad(metric, pct):
                bad_signals.append(metric)

        entry["評語"] = (
            f"生理指標佐證疲勞警示（{'/'.join(bad_signals)}明顯朝變差方向移動）"
            if bad_signals else "生理指標未明顯佐證，訓練負荷警示這次沒有反映在HRV/恢復/壓力數據上"
        )
        results.append(entry)

    return results


def compute_load_sleep_relationship(df: pd.DataFrame, sleep_df: pd.DataFrame) -> dict:
    """訓練負荷 → 次夜睡眠品質。把每天的訓練負荷跟「當晚」的睡眠總分對齊
    （sleep_df的「訓練當晚日期」已經是醒來日期-1天，處理過位移），
    用負荷中位數切成高/低負荷兩組，比較兩組次夜睡眠總分的平均差異。"""
    if sleep_df is None or sleep_df.empty:
        return {"評語": "沒有睡眠資料，無法分析"}

    daily_load = compute_daily_load_series(df)
    daily_load.index.name = "日期"

    sleep_indexed = sleep_df.dropna(subset=["訓練當晚日期"]).set_index(
        sleep_df["訓練當晚日期"].dt.normalize()
    )["睡眠總分"]

    merged = pd.DataFrame({"訓練負荷": daily_load}).join(sleep_indexed.rename("睡眠總分"), how="inner")
    merged = merged.dropna(subset=["睡眠總分"])

    n = len(merged)
    if n < 10:
        return {"樣本天數": n, "評語": "樣本不足（需要至少10個有訓練負荷+隔天睡眠資料的日子），無法判斷關聯"}

    median_load = merged["訓練負荷"].median()
    # 用 >= / < 分組，避免訓練負荷只有「休息日0」與固定訓練量時，
    # 中位數剛好等於訓練量而導致高負荷組為空。
    high_load_sleep = merged[merged["訓練負荷"] >= median_load]["睡眠總分"]
    low_load_sleep = merged[merged["訓練負荷"] < median_load]["睡眠總分"]

    if high_load_sleep.empty or low_load_sleep.empty:
        return {"樣本天數": n, "評語": "高低負荷分組樣本不足，無法判斷關聯"}

    high_mean = float(high_load_sleep.mean())
    low_mean = float(low_load_sleep.mean())
    diff = high_mean - low_mean

    if diff < -3:
        comment = "高負荷日之後睡眠總分明顯較低，跟文獻上「訓練負荷增加預測當晚睡眠品質下降」的方向一致"
    elif diff > 3:
        comment = "高負荷日之後睡眠總分反而較高，跟常見文獻方向相反，值得留意是否有其他因素（例如高負荷日通常較早入睡）"
    else:
        comment = "高低負荷日之間次夜睡眠總分沒有明顯差異"

    return {
        "樣本天數": n,
        "高負荷日次夜睡眠總分平均": round(high_mean, 1),
        "低負荷日次夜睡眠總分平均": round(low_mean, 1),
        "差異": round(diff, 1),
        "評語": comment,
    }


def compute_rest_day_recovery(df: pd.DataFrame, wellness_df: pd.DataFrame,
                               sleep_df: pd.DataFrame = None) -> dict:
    """恢復日品質檢驗：休息日（前一天訓練負荷=0）隔天的HRV/恢復評分/
    Body Battery/壓力分數，以及休息日當晚的睡眠總分，跟訓練日相比是否
    真的比較好，驗證恢復是否真實發生。

    ⚠️ 兩種時間對齊邏輯不一樣：
    - Wellness（HRV/恢復評分/Body Battery/壓力分數）是晨間量測，反映前一天
      的訓練負荷影響，所以訓練負荷序列要往後位移一天才能對齊。
    - Sleep（睡眠總分）的「訓練當晚日期」欄位本身就是當天訓練後那個晚上
      的睡眠，不需要額外位移，直接用當天的訓練負荷比對即可。
    """
    if (wellness_df is None or wellness_df.empty) and (sleep_df is None or sleep_df.empty):
        return {"評語": "沒有Wellness或Sleep資料，無法分析"}

    daily_load = compute_daily_load_series(df)
    daily_load.index.name = "日期"

    result = {}
    better_count, total_count = 0, 0
    better_metrics, not_better_metrics = [], []

    # --- Wellness 指標（HRV/恢復評分/Body Battery/壓力分數），位移一天對齊 ---
    if wellness_df is not None and not wellness_df.empty:
        wellness_indexed = wellness_df.set_index(wellness_df["日期時間"].dt.normalize())
        shifted_load = daily_load.copy()
        shifted_load.index = shifted_load.index + pd.Timedelta(days=1)

        w_merged = wellness_indexed.join(shifted_load.rename("訓練負荷"), how="inner")
        w_merged = w_merged.dropna(subset=["訓練負荷"])

        rest_days = w_merged[w_merged["訓練負荷"] == 0]
        training_days = w_merged[w_merged["訓練負荷"] > 0]
        result["Wellness休息日樣本數"] = len(rest_days)
        result["Wellness訓練日樣本數"] = len(training_days)

        if len(rest_days) >= 3 and len(training_days) >= 3:
            for metric in ("HRV", "恢復評分", "Body Battery", "壓力分數"):
                if metric not in w_merged.columns or w_merged[metric].dropna().empty:
                    continue
                rest_mean = float(rest_days[metric].mean())
                training_mean = float(training_days[metric].mean())
                if pd.isna(rest_mean) or pd.isna(training_mean):
                    continue
                result[f"休息日{metric}平均"] = round(rest_mean, 1)
                result[f"訓練日{metric}平均"] = round(training_mean, 1)
                total_count += 1
                higher_is_better = HIGHER_IS_BETTER.get(metric, True)
                is_better = (rest_mean > training_mean) if higher_is_better else (rest_mean < training_mean)
                if is_better:
                    better_count += 1
                    better_metrics.append(metric)
                else:
                    not_better_metrics.append(metric)

    # --- Sleep 指標（睡眠總分），不位移，直接對齊當天訓練負荷 ---
    if sleep_df is not None and not sleep_df.empty:
        sleep_indexed = sleep_df.dropna(subset=["訓練當晚日期"]).set_index(
            sleep_df["訓練當晚日期"].dt.normalize()
        )
        s_merged = sleep_indexed.join(daily_load.rename("訓練負荷"), how="inner")
        s_merged = s_merged.dropna(subset=["訓練負荷", "睡眠總分"])

        rest_nights = s_merged[s_merged["訓練負荷"] == 0]
        training_nights = s_merged[s_merged["訓練負荷"] > 0]
        result["Sleep休息日樣本數"] = len(rest_nights)
        result["Sleep訓練日樣本數"] = len(training_nights)

        if len(rest_nights) >= 3 and len(training_nights) >= 3:
            rest_mean = float(rest_nights["睡眠總分"].mean())
            training_mean = float(training_nights["睡眠總分"].mean())
            result["休息日睡眠總分平均"] = round(rest_mean, 1)
            result["訓練日睡眠總分平均"] = round(training_mean, 1)
            total_count += 1
            if rest_mean > training_mean:
                better_count += 1
                better_metrics.append("睡眠總分")
            else:
                not_better_metrics.append("睡眠總分")

    if total_count == 0:
        result["評語"] = "樣本不足或沒有足夠的生理/睡眠資料可比較"
    elif better_count == total_count:
        result["評語"] = (
            "休息日優於訓練日的指標：" + "、".join(better_metrics)
            + "；恢復機制運作正常"
        )
    elif better_count == 0:
        result["評語"] = (
            "休息日沒有優於訓練日的指標（"
            + "、".join(not_better_metrics)
            + "），值得留意恢復是否真的充分（可能有訓練外的壓力來源）"
        )
    else:
        result["評語"] = (
            "休息日優於訓練日的指標：" + "、".join(better_metrics)
            + "；未優於的指標：" + "、".join(not_better_metrics)
            + "，呈現部分恢復訊號"
        )

    return result


def compute_sleep_debt_series(sleep_df: pd.DataFrame, baseline_hours: float = 8.0,
                               window_days: int = 7) -> pd.DataFrame:
    """睡眠負債「時間序列」版本：對整個Sleep資料表計算每一天的滾動睡眠負債，
    回傳一個以日期為index的DataFrame。

    ⚠️ 這支函式整個歷史只需要算一次（O(N)，用.rolling()做滾動視窗），
    週表/日表寫入迴圈都應該從這裡回傳的結果用 .loc[日期] 查表取值，
    不要在迴圈裡對每一天/每一週各別呼叫 compute_sleep_debt_accumulation()
    ——那支函式內部會重算整段 CTL/ATL/TSB，迴圈裡重複呼叫會變成
    O(天數²) 的效能問題（歷史越長，同步越慢）。
    """
    if sleep_df is None or sleep_df.empty or "持續時間(h)" not in sleep_df.columns:
        return pd.DataFrame()

    sleep_indexed = sleep_df.dropna(subset=["訓練當晚日期", "持續時間(h)"]).set_index(
        sleep_df["訓練當晚日期"].dt.normalize()
    )["持續時間(h)"].sort_index()

    if sleep_indexed.empty:
        return pd.DataFrame()

    # 補齊缺漏的日期（沒有睡眠紀錄的那幾天留NaN，不要當成0小時睡眠）
    full_range = pd.date_range(sleep_indexed.index.min(), sleep_indexed.index.max(), freq="D")
    sleep_indexed = sleep_indexed.reindex(full_range)

    daily_debt = (baseline_hours - sleep_indexed).clip(lower=0)
    rolling_debt = daily_debt.rolling(window=window_days, min_periods=1).sum()
    rolling_avg_duration = sleep_indexed.rolling(window=window_days, min_periods=1).mean()

    result = pd.DataFrame({
        "當晚睡眠時數": sleep_indexed,
        "近期平均睡眠時數": rolling_avg_duration,
        f"最近{window_days}天累積睡眠負債小時": rolling_debt,
    })
    result.index.name = "日期"
    return result


def evaluate_sleep_debt(total_debt: float, baseline_hours: float = 8.0,
                         latest_atl: float = None, median_atl: float = None,
                         window_days: int = 7) -> str:
    """睡眠負債的文字評語邏輯，日表/週表/一次性報表共用同一套判斷標準，
    避免三個地方各自維護一份門檻判斷造成不一致。"""
    if total_debt is None or (isinstance(total_debt, float) and np.isnan(total_debt)):
        return "睡眠資料不足，無法計算睡眠負債"

    atl_comment = ""
    if latest_atl is not None and median_atl is not None and median_atl > 0:
        if total_debt > baseline_hours and latest_atl > median_atl * 1.2:
            atl_comment = "，且近期ATL(疲勞)也高於一般水準，訓練壓力可能疊加在睡眠負債之上，需特別留意"

    if total_debt > baseline_hours * 1.5:
        return f"最近{window_days}天累積睡眠負債偏高（相當於超過1.5晚的睡眠量）{atl_comment}"
    elif total_debt > 0:
        return f"最近{window_days}天有輕微睡眠負債{atl_comment}"
    else:
        return "最近沒有睡眠負債，睡眠時數達標"


def compute_sleep_debt_accumulation(df: pd.DataFrame, sleep_df: pd.DataFrame,
                                     baseline_hours: float = 8.0, window_days: int = 7) -> dict:
    """睡眠負債累積（單次快照版本）：Sleep資料庫沒有內建「建議睡眠時數」欄位
    可以直接對照（只有一個「Sleep Goal」勾選框，記錄當晚有沒有達標，不是
    數字目標），這裡改用一個假設基準（預設8小時，用baseline_hours參數調整
    成你自己的建議睡眠時數）計算最近window_days天的累積睡眠負債（每晚不足
    的時數加總），並跟同期的ATL（近期疲勞）一起看，判斷是不是「訓練壓力+
    睡眠負債」同時偏高。

    ⚠️ 這支函式只適合「跑一次印出終端機報告」這種單次快照用途。
    notion_analysis.py 的週表/日表寫入迴圈請改用
    compute_sleep_debt_series() 算好的時間序列 + evaluate_sleep_debt()，
    不要在迴圈裡呼叫這支函式（見上面compute_sleep_debt_series()的說明）。
    """
    series = compute_sleep_debt_series(sleep_df, baseline_hours=baseline_hours,
                                        window_days=window_days)
    if series.empty:
        return {"評語": "沒有睡眠時數資料，無法計算睡眠負債"}

    valid = series.dropna(subset=["當晚睡眠時數"])
    if len(valid) < window_days:
        return {"樣本天數": len(valid), "評語": "樣本不足，無法計算睡眠負債"}

    last_row = series.iloc[-1]
    debt_col = f"最近{window_days}天累積睡眠負債小時"
    total_debt = float(last_row[debt_col])
    avg_duration = float(last_row["近期平均睡眠時數"])

    result = {
        "評估天數": window_days,
        "近期平均睡眠時數": round(avg_duration, 2),
        "假設建議時數": baseline_hours,
        debt_col: round(total_debt, 2),
    }

    latest_atl = median_atl = None
    if df is not None:
        tsb_df = compute_ctl_atl_tsb(df)
        if len(tsb_df):
            latest_atl = float(tsb_df.iloc[-1]["ATL_疲勞"])
            median_atl = float(tsb_df["ATL_疲勞"].median())
            result["最新ATL"] = round(latest_atl, 1)

    result["評語"] = evaluate_sleep_debt(total_debt, baseline_hours=baseline_hours,
                                          latest_atl=latest_atl, median_atl=median_atl,
                                          window_days=window_days)
    return result
