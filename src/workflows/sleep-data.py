import os
from datetime import datetime, timedelta

import pytz
from dotenv import load_dotenv

from src.helpers import get_garmin_client, get_notion_client, execute_d1_query

# Constants
# 已將時區從 America/Toronto 改為 Asia/Taipei，因為 sleep-data.py 會用這個時區
# 來把 UTC 時間戳記轉換成「當地可讀時間」(例如入睡/起床時間)，需與實際所在地時區一致
local_tz = pytz.timezone("Asia/Taipei")


# 每次除了「今天」，也一併處理前N天(預設1天)。
# 原因：GitHub排程常被延遲到隔天凌晨才執行，這時 today 已經變成「下一天」，
# 而那天的睡眠還沒發生(睡眠總時間為0)，真正想處理的前一天就永遠沒人處理。
SYNC_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "1"))


def dates_to_sync():
    """回傳要處理的日期字串清單，由舊到新，最後一個是台北時間的今天。"""
    today = datetime.now(local_tz).date()
    return [(today - timedelta(days=n)).isoformat() for n in range(SYNC_LOOKBACK_DAYS, -1, -1)]


def get_sleep_data(garmin, cdate):
    return garmin.get_sleep_data(cdate)


def total_sleep_seconds(sleep_data):
    daily_sleep = (sleep_data or {}).get('dailySleepDTO') or {}
    return sum((daily_sleep.get(k, 0) or 0) for k in ['deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds'])


def format_duration(seconds):
    minutes = (seconds or 0) // 60
    return f"{minutes // 60}h {minutes % 60}m"


def format_time(timestamp):
    return (
        datetime.utcfromtimestamp(timestamp / 1000).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if timestamp else None
    )


def format_time_readable(timestamp):
    return (
        datetime.fromtimestamp(timestamp / 1000, local_tz).strftime("%H:%M")
        if timestamp else "Unknown"
    )


def format_date_for_name(sleep_date):
    return datetime.strptime(sleep_date, "%Y-%m-%d").strftime("%d.%m.%Y") if sleep_date else "Unknown"


def format_sleep_feedback(code):
    """
    Garmin的睡眠評語欄位(sleepScoreFeedback / sleepScorePersonalizedInsight)
    原始格式是類似 "POSITIVE_LONG_AND_CONTINUOUS" 這種全大寫、底線分隔的代碼，
    這裡把它轉成比較好讀的一般文字，例如 "Positive Long And Continuous"。
    """
    if not code:
        return ""
    return str(code).replace('_', ' ').title()


def write_sleep_to_d1(sleep_data):
    """
    把這天的睡眠資料備份寫進Cloudflare D1，用 date 當主鍵，
    INSERT OR REPLACE 讓重複執行時自動變成更新，不會產生重複資料。
    D1寫入失敗不影響Notion同步(execute_d1_query內部已經處理好容錯)。
    """
    daily_sleep = sleep_data.get('dailySleepDTO', {})
    if not daily_sleep:
        return

    sleep_date = daily_sleep.get('calendarDate')
    if not sleep_date:
        return

    total_sleep = sum(
        (daily_sleep.get(k, 0) or 0) for k in ['deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds']
    )
    overall = (daily_sleep.get('sleepScores') or {}).get('overall', {})

    sql = """
        INSERT OR REPLACE INTO sleep (
            date, total_sleep_minutes, light_sleep_minutes, deep_sleep_minutes, rem_sleep_minutes,
            awake_minutes, resting_hr, avg_spo2, lowest_spo2, highest_spo2,
            overnight_hrv, hrv_status, avg_respiration, lowest_respiration, highest_respiration,
            avg_sleep_stress, body_battery_change, sleep_feedback, sleep_personalized_insight,
            sleep_score, sleep_score_qualifier, skin_temp_deviation_c, skin_temp_data_exists,
            skin_temp_calibration_days, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = [
        sleep_date,
        round(total_sleep / 60) if total_sleep else None,
        round(daily_sleep.get('lightSleepSeconds', 0) / 60) if daily_sleep.get('lightSleepSeconds') else None,
        round(daily_sleep.get('deepSleepSeconds', 0) / 60) if daily_sleep.get('deepSleepSeconds') else None,
        round(daily_sleep.get('remSleepSeconds', 0) / 60) if daily_sleep.get('remSleepSeconds') else None,
        round(daily_sleep.get('awakeSleepSeconds', 0) / 60) if daily_sleep.get('awakeSleepSeconds') else None,
        sleep_data.get('restingHeartRate'),
        daily_sleep.get('averageSpO2Value'),
        daily_sleep.get('lowestSpO2Value'),
        daily_sleep.get('highestSpO2Value'),
        sleep_data.get('avgOvernightHrv'),
        sleep_data.get('hrvStatus'),
        daily_sleep.get('averageRespirationValue'),
        daily_sleep.get('lowestRespirationValue'),
        daily_sleep.get('highestRespirationValue'),
        daily_sleep.get('avgSleepStress'),
        sleep_data.get('bodyBatteryChange'),
        format_sleep_feedback(daily_sleep.get('sleepScoreFeedback', '')),
        format_sleep_feedback(daily_sleep.get('sleepScorePersonalizedInsight', '')),
        overall.get('value'),
        overall.get('qualifierKey'),
        sleep_data.get('avgSkinTempDeviationC'),
        1 if sleep_data.get('skinTempDataExists') else 0,
        sleep_data.get('skinTempCalibrationDays'),
        datetime.now(local_tz).isoformat(),
    ]

    result = execute_d1_query(sql, params)
    if result:
        print(f"  已備份至D1: {sleep_date}")


def sleep_data_exists(client, database_id, sleep_date):
    query = client.databases.query(
        database_id=database_id,
        filter={"property": "醒來日期", "date": {"equals": sleep_date}}
    )
    results = query.get('results', [])
    return results[0] if results else None  # Ensure it returns None instead of causing IndexError


def create_sleep_data(client, database_id, sleep_data, skip_zero_sleep=True):
    daily_sleep = sleep_data.get('dailySleepDTO', {})
    if not daily_sleep:
        return

    sleep_date = daily_sleep.get('calendarDate', "Unknown Date")
    total_sleep = sum(
        (daily_sleep.get(k, 0) or 0) for k in ['deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds']
    )

    if skip_zero_sleep and total_sleep == 0:
        print(f"Skipping sleep data for {sleep_date} as total sleep is 0")
        return

    properties = {
        "日期": {"title": [{"text": {"content": format_date_for_name(sleep_date)}}]},
        "睡眠時間(起訖)": {"rich_text": [{"text": {
            "content": f"{format_time_readable(daily_sleep.get('sleepStartTimestampGMT'))} → {format_time_readable(daily_sleep.get('sleepEndTimestampGMT'))}"}}]},
        "醒來日期": {"date": {"start": sleep_date}},
        "醒來完整日期與時間": {"date": {"start": format_time(daily_sleep.get('sleepStartTimestampGMT')),
                                    "end": format_time(daily_sleep.get('sleepEndTimestampGMT'))}},
        "持續時間(h)": {"number": round(total_sleep / 3600, 1)},
        "淺層睡眠(h)": {"number": round(daily_sleep.get('lightSleepSeconds', 0) / 3600, 1)},
        "深層睡眠(h)": {"number": round(daily_sleep.get('deepSleepSeconds', 0) / 3600, 1)},
        "REM(h)": {"number": round(daily_sleep.get('remSleepSeconds', 0) / 3600, 1)},
        "清醒/睡不安穩(h)": {"number": round(daily_sleep.get('awakeSleepSeconds', 0) / 3600, 1)},
        "持續時間": {"rich_text": [{"text": {"content": format_duration(total_sleep)}}]},
        "淺層睡眠": {"rich_text": [{"text": {"content": format_duration(daily_sleep.get('lightSleepSeconds', 0))}}]},
        "深層睡眠": {"rich_text": [{"text": {"content": format_duration(daily_sleep.get('deepSleepSeconds', 0))}}]},
        "REM": {"rich_text": [{"text": {"content": format_duration(daily_sleep.get('remSleepSeconds', 0))}}]},
        "清醒/睡不安穩": {"rich_text": [{"text": {"content": format_duration(daily_sleep.get('awakeSleepSeconds', 0))}}]},
        "靜止心率": {"number": sleep_data.get('restingHeartRate', 0)},
        "平均血氧飽和度": {"number": daily_sleep.get('averageSpO2Value')},
        "最低血氧飽和度": {"number": daily_sleep.get('lowestSpO2Value')},
        "最高血氧飽和度": {"number": daily_sleep.get('highestSpO2Value')},
        "夜間HRV": {"number": sleep_data.get('avgOvernightHrv')},
        "HRV狀態": {"rich_text": [{"text": {"content": str(sleep_data.get('hrvStatus', ''))}}]},
        "平均呼吸速率": {"number": daily_sleep.get('averageRespirationValue')},
        "最低呼吸速率": {"number": daily_sleep.get('lowestRespirationValue')},
        "最高呼吸速率": {"number": daily_sleep.get('highestRespirationValue')},
        "平均睡眠壓力": {"number": daily_sleep.get('avgSleepStress')},
        "Body Battery恢復量": {"number": sleep_data.get('bodyBatteryChange')},
        "睡眠評語": {"rich_text": [{"text": {"content": format_sleep_feedback(daily_sleep.get('sleepScoreFeedback', ''))}}]},
        "個人化睡眠洞察": {"rich_text": [{"text": {"content": format_sleep_feedback(daily_sleep.get('sleepScorePersonalizedInsight', ''))}}]},
        "睡眠總分": {"number": (daily_sleep.get('sleepScores') or {}).get('overall', {}).get('value')},
        "睡眠總分評級": {"rich_text": [{"text": {"content": str((daily_sleep.get('sleepScores') or {}).get('overall', {}).get('qualifierKey', ''))}}]},
        "皮膚溫度差異(°C)": {"number": sleep_data.get('avgSkinTempDeviationC')},
        "皮膚溫度有資料": {"checkbox": bool(sleep_data.get('skinTempDataExists', False))},
        "皮膚溫度校準天數": {"number": sleep_data.get('skinTempCalibrationDays')},
    }

    client.pages.create(parent={"database_id": database_id}, properties=properties, icon={"emoji": "😴"})
    print(f"Created sleep entry for: {sleep_date}")


def main():
    load_dotenv()

    # Initialize Garmin and Notion clients using environment variables
    garmin_client, _ = get_garmin_client()
    notion_client, notion_dbs = get_notion_client()

    database_id = notion_dbs.sleep

    for cdate in dates_to_sync():
        print(f"Processing sleep data for {cdate}...")

        data = get_sleep_data(garmin_client, cdate)
        if not data:
            print(f"  No sleep data returned for {cdate}")
            continue

        sleep_date = data.get('dailySleepDTO', {}).get('calendarDate')
        if not sleep_date:
            print(f"  No calendarDate in response for {cdate}")
            continue

        if not sleep_data_exists(notion_client, database_id, sleep_date):
            create_sleep_data(notion_client, database_id, data, skip_zero_sleep=True)

        # D1備份：睡眠總時間為0(例如凌晨還沒睡)的日子不寫，避免留下一列全空的資料；
        # 之後那天的資料出現時，INSERT OR REPLACE會自然覆蓋。
        if total_sleep_seconds(data) > 0:
            write_sleep_to_d1(data)


if __name__ == '__main__':
    main()
