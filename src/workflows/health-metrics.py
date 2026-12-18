import os

from datetime import datetime, timedelta

import pytz
from dotenv import load_dotenv

from src.helpers import get_garmin_client, get_notion_client, execute_d1_query

local_tz = pytz.timezone("Asia/Taipei")


def get_vo2max(garmin, cdate: str):
    """
    抓取VO2max資料。
    注意：Garmin的 get_max_metrics API 有個已知怪癖 -- 不管你傳哪一天的日期進去，
    它都只會回傳「目前最新」計算出來的VO2max(這是Garmin官方API本身的行為，不是這支
    程式的bug)。所以這裡拿到的值，代表的是「執行當下Garmin最新算出來的VO2max」，
    不是精確對應到cdate那一天實際測得的數值。
    """
    try:
        data = garmin.get_max_metrics(cdate)
        if not data:
            return None
        # data 可能是 dict 或 list，視 garminconnect 套件版本而定，這裡兩種都處理
        if isinstance(data, list):
            data = data[0] if data else None
        if not data:
            return None
        generic = data.get('generic') or {}
        vo2max_value = generic.get('vo2MaxValue')
        if vo2max_value is None:
            return None
        return vo2max_value
    except Exception as e:
        print(f"Warning: Could not fetch VO2max data: {e}")
        return None


def get_hrv(garmin, cdate: str):
    """
    抓取HRV(心率變異度)資料。
    回傳 (整夜平均值, 狀態文字) 的 tuple，任一個抓不到就回傳 None。

    提醒：不同手錶型號、不同版本的 garminconnect 套件，這支API實際回傳的
    欄位名稱可能會有些微差異(例如 lastNightAvg 也可能叫別的名字)。
    第一次執行時，建議先在 main() 裡把 raw_data print 出來看一次實際結構，
    確認欄位名稱抓對了，再拿掉那行print。
    """
    try:
        data = garmin.get_hrv_data(cdate)
        if not data:
            return None, None
        summary = data.get('hrvSummary') or {}
        avg_value = summary.get('lastNightAvg')
        status = summary.get('status')
        return avg_value, status
    except Exception as e:
        print(f"Warning: Could not fetch HRV data: {e}")
        return None, None


def get_weight_and_bmi(garmin, cdate: str, height_cm: float = None):
    """
    抓取體重，並自己計算BMI。

    重要說明：Garmin的體重API只有在你用「智慧體脂秤」同步資料時，才會連帶
    回傳bmi/體脂率等數值；手動輸入體重時(sourceType='MANUAL')，這些欄位
    Garmin一律回傳None。所以這裡改成：只拿weight，BMI自己用身高算，
    不再依賴Garmin那個不穩定的bmi欄位。

    BMI公式: 體重(kg) / 身高(公尺)^2
    """
    try:
        data = garmin.get_body_composition(cdate, cdate)
        if not data:
            return None, None
        total_average = data.get('totalAverage') or {}
        weight_grams = total_average.get('weight')
        weight_kg = round(weight_grams / 1000, 1) if weight_grams else None

        bmi = None
        if weight_kg is not None and height_cm:
            height_m = height_cm / 100
            bmi = round(weight_kg / (height_m ** 2), 1)

        return weight_kg, bmi
    except Exception as e:
        print(f"Warning: Could not fetch weight/BMI data: {e}")
        return None, None


def format_race_time(total_seconds) -> str | None:
    """
    把秒數轉成 H:MM:SS 或 MM:SS 的格式。
    """
    if total_seconds is None:
        return None
    total = round(total_seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_pace_from_speed(speed_mps) -> str | None:
    """
    把速度(公尺/秒)換算成配速(分:秒/公里)字串。
    """
    if not speed_mps:
        return None
    pace_min_km = 1000 / (speed_mps * 60)
    minutes = int(pace_min_km)
    seconds = int((pace_min_km - minutes) * 60)
    return f"{minutes}:{seconds:02d} /km"


def get_endurance_score(garmin, cdate: str):
    """
    抓取耐力分數。這支API需要帶日期參數(參數名稱是startdate)。
    如果該日期沒有計算出耐力分數，會回傳空字典 {}，不是程式錯誤，
    代表帳號/裝置目前沒有這項資料。
    """
    try:
        data = garmin.get_endurance_score(cdate)
        if not data:
            return None
        if 'overallScore' in data:
            return data.get('overallScore')
        nested = data.get('enduranceScoreDTO') or {}
        return nested.get('overallScore')
    except Exception as e:
        print(f"Warning: Could not fetch endurance score: {e}")
        return None


def get_race_predictions(garmin):
    """
    抓取跑力預測成績(5K/10K/半馬/全馬)。已實際驗證過，欄位名稱正確。
    """
    try:
        data = garmin.get_race_predictions()
        if not data:
            return None, None, None, None
        if isinstance(data, list):
            data = data[0] if data else None
        if not data:
            return None, None, None, None
        return (
            format_race_time(data.get('time5K')),
            format_race_time(data.get('time10K')),
            format_race_time(data.get('timeHalfMarathon')),
            format_race_time(data.get('timeMarathon')),
        )
    except Exception as e:
        print(f"Warning: Could not fetch race predictions: {e}")
        return None, None, None, None


def get_lactate_threshold(garmin):
    """
    抓取乳酸閾值(心率+配速)。
    注意：實際資料是巢狀結構，心率跟速度都放在 speed_and_heart_rate 這個key底下，
    不是頂層欄位。已依實測結果修正。
    """
    try:
        data = garmin.get_lactate_threshold()
        if not data:
            return None, None
        speed_and_hr = data.get('speed_and_heart_rate') or {}
        threshold_hr = speed_and_hr.get('heartRate')
        threshold_speed = speed_and_hr.get('speed')
        return threshold_hr, format_pace_from_speed(threshold_speed)
    except Exception as e:
        print(f"Warning: Could not fetch lactate threshold: {e}")
        return None, None


def get_hrv_avg_7days(hrv_avg_today, metric_date: str):
    """
    計算「今天往前算7天」的HRV平均值(含今天)。
    今天的值用這次剛抓到的hrv_avg_today，過去6天直接查詢D1裡health_metrics
    自己表格已經備份好的hrv_avg欄位，不用額外呼叫Garmin API。
    """
    values = []
    if hrv_avg_today is not None:
        values.append(hrv_avg_today)

    try:
        sql = """
            SELECT hrv_avg FROM health_metrics
            WHERE date >= date(?, '-6 days') AND date < ? AND hrv_avg IS NOT NULL
        """
        result = execute_d1_query(sql, [metric_date, metric_date])
        if result:
            rows = (result.get('result') or [{}])[0].get('results', [])
            for row in rows:
                if row.get('hrv_avg') is not None:
                    values.append(row['hrv_avg'])
    except Exception as e:
        print(f"Warning: Could not compute 7-day HRV average: {e}")

    if not values:
        return None
    return round(sum(values) / len(values), 1)


def health_metrics_exist(client, database_id, metric_date):
    """
    檢查Notion資料庫裡，今天這筆健康指標紀錄是否已經存在。
    """
    query = client.databases.query(
        database_id=database_id,
        filter={"property": "Date", "date": {"equals": metric_date}}
    )
    results = query.get('results', [])
    return results[0] if results else None


def build_properties(metric_date, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
                      endurance_score, race_5k, race_10k, race_half, race_full,
                      lactate_hr, lactate_pace, hrv_avg_7d):
    """
    只把「這次真的有抓到的值」放進properties字典裡，
    沒抓到的欄位就不放，這樣才不會用None把Notion裡原本已經有的舊資料蓋掉。
    """
    properties = {
        "Date": {"date": {"start": metric_date}},
        # Notion資料庫規定一定要有一個Title型別欄位，這裡直接把日期字串也放進Name裡當標題
        "Name": {"title": [{"text": {"content": metric_date}}]},
    }

    if vo2max is not None:
        properties["Vo2max"] = {"number": vo2max}

    if hrv_avg is not None:
        properties["HRV(avg)"] = {"number": hrv_avg}

    if hrv_avg_7d is not None:
        properties["HRV.avg(7 days)"] = {"number": hrv_avg_7d}

    if hrv_status is not None:
        properties["HRV(status)"] = {"rich_text": [{"text": {"content": str(hrv_status)}}]}

    if weight_kg is not None:
        properties["Weight(kg)"] = {"number": weight_kg}

    if bmi is not None:
        properties["BMI"] = {"number": bmi}

    if endurance_score is not None:
        properties["EnduranceScore"] = {"number": endurance_score}

    if race_5k is not None:
        properties["Race5K"] = {"rich_text": [{"text": {"content": race_5k}}]}

    if race_10k is not None:
        properties["Race10K"] = {"rich_text": [{"text": {"content": race_10k}}]}

    if race_half is not None:
        properties["RaceHalfMarathon"] = {"rich_text": [{"text": {"content": race_half}}]}

    if race_full is not None:
        properties["RaceMarathon"] = {"rich_text": [{"text": {"content": race_full}}]}

    if lactate_hr is not None:
        properties["LactateThresholdHR"] = {"number": lactate_hr}

    if lactate_pace is not None:
        properties["LactateThresholdPace"] = {"rich_text": [{"text": {"content": lactate_pace}}]}

    return properties


def write_health_metrics_to_d1(metric_date, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
                                endurance_score, race_5k, race_10k, race_half, race_full,
                                lactate_hr, lactate_pace, hrv_avg_7d):
    sql = """
        INSERT OR REPLACE INTO health_metrics (
            date, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
            endurance_score, race_5k, race_10k, race_half_marathon, race_marathon,
            lactate_threshold_hr, lactate_threshold_pace, hrv_avg_7d, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = [
        metric_date, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
        endurance_score, race_5k, race_10k, race_half, race_full,
        lactate_hr, lactate_pace, hrv_avg_7d,
        datetime.now(local_tz).isoformat(),
    ]
    result = execute_d1_query(sql, params)
    if result:
        print(f"  已備份至D1: {metric_date}")


def create_health_metrics(client, database_id, properties):
    page = {
        "parent": {"database_id": database_id},
        "properties": properties,
    }
    client.pages.create(**page)


def update_health_metrics(client, page_id, properties):
    # 更新時故意不帶"Date"/"Name"這兩個key，避免每次都重寫日期與標題(雖然重寫也不會有問題，但沒必要)
    properties_without_date = {k: v for k, v in properties.items() if k not in ("Date", "Name")}
    if not properties_without_date:
        return
    client.pages.update(page_id=page_id, properties=properties_without_date)


# 每次除了「今天」，也一併處理前N天(預設1天)，由舊到新。
# 原因：GitHub排程常被延遲到隔天凌晨才執行，這時 today 已經變成「下一天」，
# 那天的HRV/體重等資料都還不存在，真正想處理的前一天就永遠沒人處理。
SYNC_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "1"))


def dates_to_sync():
    today = datetime.now(local_tz).date()
    return [(today - timedelta(days=n)).isoformat() for n in range(SYNC_LOOKBACK_DAYS, -1, -1)]


def process_day(garmin_client, notion_client, database_id, cdate, height_cm, snapshot):
    """處理單一天。snapshot 是與日期無關的「目前快照」(跑力預測、乳酸閾值)。"""
    race_5k, race_10k, race_half, race_full, lactate_hr, lactate_pace = snapshot

    vo2max = get_vo2max(garmin_client, cdate)
    hrv_avg, hrv_status = get_hrv(garmin_client, cdate)
    weight_kg, bmi = get_weight_and_bmi(garmin_client, cdate, height_cm)
    endurance_score = get_endurance_score(garmin_client, cdate)

    hrv_avg_7d = get_hrv_avg_7days(hrv_avg, cdate)

    # 如果所有指標全部都抓不到任何資料，就不用去打Notion API，直接跳過
    if all(v is None for v in [vo2max, hrv_avg, weight_kg, endurance_score, race_5k, lactate_hr]):
        print(f"No health metrics data available for {cdate}, skipping.")
        return

    properties = build_properties(
        cdate, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
        endurance_score, race_5k, race_10k, race_half, race_full,
        lactate_hr, lactate_pace, hrv_avg_7d
    )

    existing = health_metrics_exist(notion_client, database_id, cdate)
    if existing:
        update_health_metrics(notion_client, existing['id'], properties)
        print(f"Updated health metrics for {cdate}")
    else:
        create_health_metrics(notion_client, database_id, properties)
        print(f"Created health metrics for {cdate}")

    write_health_metrics_to_d1(
        cdate, vo2max, hrv_avg, hrv_status, weight_kg, bmi,
        endurance_score, race_5k, race_10k, race_half, race_full,
        lactate_hr, lactate_pace, hrv_avg_7d
    )


def main():
    load_dotenv()

    garmin_client, _ = get_garmin_client()
    notion_client, notion_dbs = get_notion_client()

    database_id = notion_dbs.health_metrics

    height_cm = os.getenv("HEIGHT_CM")
    height_cm = float(height_cm) if height_cm else None

    # 跑力預測、乳酸閾值是「目前快照」，與日期無關，只抓一次
    race_5k, race_10k, race_half, race_full = get_race_predictions(garmin_client)
    lactate_hr, lactate_pace = get_lactate_threshold(garmin_client)
    snapshot = (race_5k, race_10k, race_half, race_full, lactate_hr, lactate_pace)

    # 由舊到新依序處理：新的一天算7天平均時，才讀得到前一天剛寫進D1的值
    for cdate in dates_to_sync():
        print(f"Processing health metrics for {cdate}...")
        process_day(garmin_client, notion_client, database_id, cdate, height_cm, snapshot)


if __name__ == '__main__':
    main()
