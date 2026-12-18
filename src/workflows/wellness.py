import hashlib
import os
from datetime import datetime, timedelta

import pytz
from dotenv import load_dotenv

from src.helpers import get_garmin_client, get_notion_client, execute_d1_query

local_tz = pytz.timezone("Asia/Taipei")

# ------------------------------------------------------------
# Garmin「自我評量」與「今日建議狀態」相關設定
# ------------------------------------------------------------
# 主觀感受欄位的自動內容，一律以這個標記開頭。
# 寫入規則：欄位是空的、或開頭是這個標記 -> 可以寫入/覆蓋；
# 欄位裡是你手動輸入的文字(沒有這個標記) -> 完全不碰。
SELF_EVAL_MARKER = "【Garmin自評】"

# Garmin「感覺如何」(directWorkoutFeel)的量表。實測資料只出現過 25/50/75，
# 0 與 100 是依Garmin量表推測，標籤請在App上對照確認。
FEEL_LABELS = {0: "非常弱", 25: "弱", 50: "正常", 75: "強", 100: "非常強"}

# 今日建議狀態：Training Readiness 的 level -> 狀態(選項A，較敏感)。
# 這是Garmin自己的評估換算，不是醫療診斷。
READINESS_STATUS_MAP = {
    "PRIME": "正常",
    "HIGH": "正常",
    "MODERATE": "留意",
    "LOW": "減量",
    "POOR": "休息",
}


def readiness_to_status(level) -> str:
    if not level:
        return "資料不足"
    return READINESS_STATUS_MAP.get(str(level).upper(), "資料不足")


def sport_label(activity) -> str:
    type_key = ((activity.get('activityType') or {}).get('typeKey') or '').lower()
    if 'run' in type_key:
        return "跑步"
    if 'cycl' in type_key or 'bik' in type_key:
        return "騎車"
    return activity.get('activityName') or "活動"


def get_recent_activities(garmin, limit: int = 15):
    try:
        return garmin.get_activities(0, limit) or []
    except Exception as e:
        print(f"  Warning: Could not fetch recent activities: {e}")
        return []


def get_self_evaluation_text(garmin, activities, cdate: str):
    """
    把「當地日期 = cdate」的所有活動的自我評量(感覺/費力度)組成一段文字。
    自評存在 get_activity() 的 summaryDTO 裡(directWorkoutFeel / directWorkoutRpe)，
    所以每筆活動要多呼叫一次API。沒有任何自評就回傳None。
    """
    matched = [a for a in activities if str(a.get('startTimeLocal', ''))[:10] == cdate]
    matched.sort(key=lambda a: str(a.get('startTimeLocal', '')))

    lines = []
    for a in matched:
        activity_id = a.get('activityId')
        try:
            summary = (garmin.get_activity(activity_id) or {}).get('summaryDTO') or {}
        except Exception as e:
            print(f"  Warning: Could not fetch self evaluation for activity {activity_id}: {e}")
            continue

        feel = summary.get('directWorkoutFeel')
        rpe = summary.get('directWorkoutRpe')
        parts = []
        if feel is not None:
            try:
                feel_label = FEEL_LABELS.get(int(feel), feel)
            except (TypeError, ValueError):
                feel_label = feel
            parts.append(f"感覺 {feel_label}")
        if rpe is not None:
            parts.append(f"費力度 {rpe / 10:g}/10")
        if parts:
            lines.append(f"{sport_label(a)}：" + "、".join(parts))

    if not lines:
        return None
    return SELF_EVAL_MARKER + "；".join(lines)


def _existing_rich_text(page, prop_name: str) -> str:
    blocks = (((page or {}).get('properties') or {}).get(prop_name) or {}).get('rich_text') or []
    return "".join(b.get('plain_text', '') for b in blocks)


def build_subjective_property(existing_page, text):
    """
    決定要不要寫「主觀感受」。沒有自評文字 -> 不動這個欄位(也不會清空)；
    欄位裡已經有你手動輸入的內容(沒有標記開頭) -> 不覆蓋。
    """
    if not text:
        return None
    current = _existing_rich_text(existing_page, "主觀感受").strip()
    if current and not current.startswith(SELF_EVAL_MARKER):
        return None
    return {"rich_text": [{"text": {"content": text[:2000]}}]}


def get_resting_hr_and_stress_and_body_battery(garmin, cdate: str):
    """
    get_user_summary() 是Garmin的「每日健康總覽」API，靜息心率、壓力分數、
    Body Battery 都包在同一次呼叫裡，不用分開打好幾支API。
    """
    try:
        summary = garmin.get_user_summary(cdate)
        if not summary:
            return None, None, None
        resting_hr = summary.get('restingHeartRate')
        avg_stress = summary.get('averageStressLevel')
        body_battery_at_wake = summary.get('bodyBatteryAtWakeTime')
        return resting_hr, avg_stress, body_battery_at_wake
    except Exception as e:
        print(f"  Warning: Could not fetch user summary: {e}")
        return None, None, None


def get_training_readiness(garmin, cdate: str):
    """
    Training Readiness：回傳 (分數0-100, level)。
    分數當作「恢復評分」；level(PRIME/HIGH/MODERATE/LOW/POOR)換算成「今日建議狀態」。
    """
    try:
        data = garmin.get_training_readiness(cdate)
        if not data:
            return None, None
        if isinstance(data, list):
            data = data[0] if data else None
        if not data:
            return None, None
        return data.get('score'), data.get('level')
    except Exception as e:
        print(f"  Warning: Could not fetch training readiness: {e}")
        return None, None


def get_sleep_minutes_and_score(garmin, cdate: str):
    """
    沿用 sleep-data.py 已經驗證過的邏輯：抓總睡眠時間(分鐘)與睡眠總分。
    """
    try:
        data = garmin.get_sleep_data(cdate)
        if not data:
            return None, None
        daily_sleep = data.get('dailySleepDTO', {})
        if not daily_sleep:
            return None, None

        total_sleep_seconds = sum(
            (daily_sleep.get(k, 0) or 0) for k in ['deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds']
        )
        sleep_minutes = round(total_sleep_seconds / 60) if total_sleep_seconds else None

        sleep_score = (daily_sleep.get('sleepScores') or {}).get('overall', {}).get('value')

        return sleep_minutes, sleep_score
    except Exception as e:
        print(f"  Warning: Could not fetch sleep data: {e}")
        return None, None


def get_overnight_hrv(garmin, cdate: str):
    """
    沿用 sleep-data.py 已經驗證過的邏輯：夜間HRV直接藏在睡眠資料裡。
    """
    try:
        data = garmin.get_sleep_data(cdate)
        if not data:
            return None
        return data.get('avgOvernightHrv')
    except Exception as e:
        print(f"  Warning: Could not fetch HRV: {e}")
        return None


def get_stress_level_label(avg_stress) -> str:
    """
    把 Garmin 的 0-100 壓力分數，換算成 低/中/高/未知。
    照 Garmin 官方壓力分級標準(Rest+Low合併成低)：
      0-50  -> 低
      51-75 -> 中
      76-100 -> 高
    """
    if avg_stress is None:
        return "未知"
    if avg_stress <= 50:
        return "低"
    elif avg_stress <= 75:
        return "中"
    else:
        return "高"


def compute_data_hash(resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery, stress_label) -> str:
    """
    用主要數值欄位算出一個雜湊值，供之後比對「這天的資料有沒有變化」使用。
    """
    raw = f"{resting_hr}|{hrv}|{sleep_minutes}|{sleep_score}|{recovery_score}|{body_battery}|{stress_label}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def compute_data_quality(resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery) -> str:
    """
    依實際抓到幾個核心欄位，判斷資料品質。
    """
    fields = [resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery]
    populated = sum(1 for f in fields if f is not None)

    if populated == len(fields):
        return "完整"
    elif populated == 0:
        return "資料不足"
    else:
        return "部分欄位"


def wellness_record_exists(client, database_id, record_date):
    query = client.databases.query(
        database_id=database_id,
        filter={"property": "日期", "date": {"equals": record_date}}
    )
    results = query.get('results', [])
    return results[0] if results else None


def build_properties(record_date, resting_hr, hrv, sleep_minutes, sleep_score,
                      recovery_score, body_battery, stress_label, data_quality, data_hash,
                      advice_status):
    now_taipei = datetime.now(local_tz).isoformat()

    properties = {
        "紀錄名稱": {"title": [{"text": {"content": f"Wellness {record_date}"}}]},
        "日期": {"date": {"start": record_date}},
        "資料來源": {"select": {"name": "Garmin"}},
        "來源紀錄 ID": {"rich_text": [{"text": {"content": f"garmin-wellness-{record_date}"}}]},
        "資料雜湊": {"rich_text": [{"text": {"content": data_hash}}]},
        "最後同步時間": {"date": {"start": now_taipei}},
        "資料品質": {"select": {"name": data_quality}},
        "壓力程度": {"select": {"name": stress_label}},
        "今日建議狀態": {"select": {"name": advice_status}},
    }

    if resting_hr is not None:
        properties["靜息心率"] = {"number": resting_hr}
    if hrv is not None:
        properties["HRV"] = {"number": hrv}
    if sleep_minutes is not None:
        properties["睡眠時間"] = {"number": sleep_minutes}
    if sleep_score is not None:
        properties["睡眠評分"] = {"number": sleep_score}
    if recovery_score is not None:
        properties["恢復評分"] = {"number": recovery_score}
    if body_battery is not None:
        properties["Body Battery"] = {"number": body_battery}

    return properties


def write_wellness_to_d1(record_date, resting_hr, hrv, sleep_minutes, sleep_score,
                          recovery_score, body_battery, stress_label, data_quality, data_hash,
                          advice_status, subjective_note):
    sql = """
        INSERT OR REPLACE INTO wellness (
            date, resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery,
            stress_level, data_source, data_quality, data_hash, advice_status, subjective_note,
            synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = [
        record_date, resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery,
        stress_label, "Garmin", data_quality, data_hash, advice_status, subjective_note,
        datetime.now(local_tz).isoformat(),
    ]
    result = execute_d1_query(sql, params)
    if result:
        print(f"  已備份至D1: {record_date}")


def create_wellness_record(client, database_id, properties):
    client.pages.create(parent={"database_id": database_id}, properties=properties)


def update_wellness_record(client, page_id, properties):
    # 更新時不重寫「紀錄名稱」「日期」「資料來源」「來源紀錄 ID」這些不太會變的欄位
    excluded = {"紀錄名稱", "日期", "資料來源", "來源紀錄 ID"}
    properties_to_update = {k: v for k, v in properties.items() if k not in excluded}
    client.pages.update(page_id=page_id, properties=properties_to_update)


# 每次除了「今天」，也一併處理前N天(預設1天)，由舊到新。
# 原因：GitHub排程常被延遲到隔天凌晨才執行，這時 today 已經變成「下一天」，
# 那天的睡眠/HRV/恢復評分都還不存在，真正想處理的前一天就永遠沒人處理。
# 前一天會被「完整重算並更新」，所以當天傍晚才填的自我評量(主觀感受)也會一併補上。
SYNC_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "1"))


def dates_to_sync():
    today = datetime.now(local_tz).date()
    return [(today - timedelta(days=n)).isoformat() for n in range(SYNC_LOOKBACK_DAYS, -1, -1)]


def process_day(garmin_client, notion_client, database_id, cdate, recent_activities):
    resting_hr, avg_stress, body_battery = get_resting_hr_and_stress_and_body_battery(garmin_client, cdate)
    recovery_score, readiness_level = get_training_readiness(garmin_client, cdate)
    sleep_minutes, sleep_score = get_sleep_minutes_and_score(garmin_client, cdate)
    hrv = get_overnight_hrv(garmin_client, cdate)
    stress_label = get_stress_level_label(avg_stress)
    advice_status = readiness_to_status(readiness_level)

    subjective_text = get_self_evaluation_text(garmin_client, recent_activities, cdate)

    data_quality = compute_data_quality(resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery)
    data_hash = compute_data_hash(resting_hr, hrv, sleep_minutes, sleep_score, recovery_score, body_battery, stress_label)

    properties = build_properties(
        cdate, resting_hr, hrv, sleep_minutes, sleep_score,
        recovery_score, body_battery, stress_label, data_quality, data_hash,
        advice_status
    )

    existing = wellness_record_exists(notion_client, database_id, cdate)

    subjective_prop = build_subjective_property(existing, subjective_text)
    if subjective_prop:
        properties["主觀感受"] = subjective_prop

    if existing:
        update_wellness_record(notion_client, existing['id'], properties)
        print(f"Updated wellness record for {cdate} (資料品質: {data_quality}, 建議狀態: {advice_status})")
    else:
        create_wellness_record(notion_client, database_id, properties)
        print(f"Created wellness record for {cdate} (資料品質: {data_quality}, 建議狀態: {advice_status})")

    write_wellness_to_d1(
        cdate, resting_hr, hrv, sleep_minutes, sleep_score,
        recovery_score, body_battery, stress_label, data_quality, data_hash,
        advice_status, subjective_text
    )


def main():
    load_dotenv()

    garmin_client, _ = get_garmin_client()
    notion_client, notion_dbs = get_notion_client()

    database_id = notion_dbs.wellness

    recent_activities = get_recent_activities(garmin_client)

    for cdate in dates_to_sync():
        print(f"Processing wellness for {cdate}...")
        process_day(garmin_client, notion_client, database_id, cdate, recent_activities)


if __name__ == '__main__':
    main()
