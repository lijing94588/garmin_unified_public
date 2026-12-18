import json
from datetime import datetime, UTC, timedelta

import pytz
from dotenv import load_dotenv
from garminconnect import Garmin as GarminClient
from notion_client import Client as NotionClient

from src.helpers import get_garmin_client, get_notion_client, execute_d1_query

local_tz = pytz.timezone("Asia/Taipei")

ACTIVITY_ICONS = {
    "Barre": "https://img.icons8.com/?size=100&id=66924&format=png&color=000000",
    "Breathwork": "https://img.icons8.com/?size=100&id=9798&format=png&color=000000",
    "Cardio": "https://img.icons8.com/?size=100&id=71221&format=png&color=000000",
    "Cycling": "https://img.icons8.com/?size=100&id=47443&format=png&color=000000",
    "Hiking": "https://img.icons8.com/?size=100&id=9844&format=png&color=000000",
    "Indoor Cardio": "https://img.icons8.com/?size=100&id=62779&format=png&color=000000",
    "Indoor Cycling": "https://img.icons8.com/?size=100&id=47443&format=png&color=000000",
    "Indoor Rowing": "https://img.icons8.com/?size=100&id=71098&format=png&color=000000",
    "Pilates": "https://img.icons8.com/?size=100&id=9774&format=png&color=000000",
    "Meditation": "https://img.icons8.com/?size=100&id=9798&format=png&color=000000",
    "Rowing": "https://img.icons8.com/?size=100&id=71491&format=png&color=000000",
    "Running": "https://img.icons8.com/?size=100&id=k1l1XFkME39t&format=png&color=000000",
    "Strength Training": "https://img.icons8.com/?size=100&id=107640&format=png&color=000000",
    "Stretching": "https://img.icons8.com/?size=100&id=djfOcRn1m_kh&format=png&color=000000",
    "Swimming": "https://img.icons8.com/?size=100&id=9777&format=png&color=000000",
    "Treadmill Running": "https://img.icons8.com/?size=100&id=9794&format=png&color=000000",
    "Walking": "https://img.icons8.com/?size=100&id=9807&format=png&color=000000",
    "Yoga": "https://img.icons8.com/?size=100&id=9783&format=png&color=000000",
    # Add more mappings as needed
}


def get_all_activities(garmin_client: GarminClient, limit: int = 1000) -> list[dict]:
    return garmin_client.get_activities(0, limit)


# 逐圈資料只保留跟表現分析有關的核心欄位，過濾掉GPS座標、感測器原始資料等用不到的東西，
# 避免JSON過於肥大
LAP_FIELDS_TO_KEEP = [
    'lapIndex', 'distance', 'duration', 'movingDuration',
    'averageSpeed', 'maxSpeed', 'averageHR', 'maxHR',
    'averageRunCadence', 'maxRunCadence',
    'averagePower', 'maxPower', 'normalizedPower',
    'groundContactTime', 'strideLength', 'verticalOscillation', 'verticalRatio',
    'elevationGain', 'elevationLoss', 'calories', 'intensityType',
]


def get_lap_summary_json(garmin_client: GarminClient, activity_id) -> str | None:
    """
    抓這筆活動的逐圈明細(get_activity_splits)，只保留精簡欄位，
    壓縮成一段緊湊的JSON字串，供之後有需要時再解析使用。
    如果這筆活動沒有分圈資料(例如某些類型的活動)，回傳 None。
    """
    if not activity_id:
        return None
    try:
        splits = garmin_client.get_activity_splits(activity_id)
        if not splits:
            return None
        lap_dtos = splits.get('lapDTOs', [])
        if not lap_dtos:
            return None

        compact_laps = []
        for lap in lap_dtos:
            compact_lap = {k: lap.get(k) for k in LAP_FIELDS_TO_KEEP if k in lap}
            compact_laps.append(compact_lap)

        # separators=(',', ':') 去掉多餘空白，讓JSON字串盡量精簡
        return json.dumps(compact_laps, ensure_ascii=False, separators=(',', ':'))
    except Exception as e:
        print(f"  Warning: Could not fetch lap data for activity {activity_id}: {e}")
        return None


def chunk_text_for_notion(text: str, chunk_size: int = 2000) -> list[str]:
    """
    Notion的rich_text，每一段文字最多2000字元。
    這個函式把長字串切成好幾段，分別放進rich_text陣列裡，
    這樣不管JSON多長，Notion那邊看到的都是完整、沒有被截斷的內容。
    """
    if not text:
        return []
    return [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]


def build_lap_data_property(lap_json: str | None) -> dict:
    """
    把逐圈JSON字串組成Notion rich_text屬性格式，自動處理超過2000字元的分段問題。
    """
    if not lap_json:
        return {"rich_text": []}
    chunks = chunk_text_for_notion(lap_json)
    return {"rich_text": [{"text": {"content": chunk}} for chunk in chunks]}


def get_sport_category(type_key: str) -> str:
    """
    根據Garmin原始的活動typeKey，判斷這筆活動屬於「跑步」「騎車」還是「其他」，
    用來決定要不要填寫跑步專屬/騎車專屬的欄位。
    """
    key = (type_key or "").lower()
    if 'run' in key:
        return "跑步"
    if 'cycl' in key or 'bik' in key:
        return "騎車"
    return "其他"


def build_extended_properties(activity: dict) -> dict:
    """
    建立這次新增的共通欄位 + 依運動類別填入的跑步/騎車專屬欄位。
    沒有對應資料的欄位(例如這筆騎車活動沒有功率計資料)，用 .get() 給 None，
    Notion會把該欄位顯示為空白，不會報錯。
    """
    type_key = activity.get('activityType', {}).get('typeKey', '')
    category = get_sport_category(type_key)

    properties = {
        "類別": {"select": {"name": category}},
        # 共通欄位
        "平均心率": {"number": activity.get('averageHR')},
        "最大心率": {"number": activity.get('maxHR')},
        "訓練負荷": {"number": activity.get('activityTrainingLoad')},
        "中等強度分鐘": {"number": activity.get('moderateIntensityMinutes')},
        "劇烈強度分鐘": {"number": activity.get('vigorousIntensityMinutes')},
        "Body Battery消耗量": {"number": activity.get('differenceBodyBattery')},
        "圈數": {"number": activity.get('lapCount')},
        "移動時間(秒)": {"number": activity.get('movingDuration')},
    }

    if category == "跑步":
        properties.update({
            "步頻": {"number": activity.get('averageRunningCadenceInStepsPerMinute')},
            "最大步頻": {"number": activity.get('maxRunningCadenceInStepsPerMinute')},
            "步數": {"number": activity.get('steps')},
            "垂直振幅": {"number": activity.get('avgVerticalOscillation')},
            "觸地時間": {"number": activity.get('avgGroundContactTime')},
            "步幅長度": {"number": activity.get('avgStrideLength')},
            "垂直比": {"number": activity.get('avgVerticalRatio')},
        })
    elif category == "騎車":
        properties.update({
            "爬升高度": {"number": activity.get('elevationGain')},
            "下降高度": {"number": activity.get('elevationLoss')},
            "最高海拔": {"number": activity.get('maxElevation')},
            "最低海拔": {"number": activity.get('minElevation')},
            "地點名稱": {"rich_text": [{"text": {"content": activity.get('locationName') or ""}}]},
        })

    return properties


# 這是你 Notion「Activity Type」欄位下拉選單裡實際存在的選項清單。
# 只要程式最後判斷出來的 activity_type 不在這份清單裡，就會被強制歸類成 "Other"，
# 避免因為 Garmin 傳回一個沒對應到的分類，導致寫入 Notion 時直接報錯、整個程式中斷。
# 如果你之後在 Notion 裡新增/修改了選項，記得同步更新這份清單。
VALID_ACTIVITY_TYPES = {
    "Breathwork", "Relaxation", "Cardio", "Cycling", "Hiking", "Rowing",
    "Running", "Strength", "Stretching", "Swimming", "Walking",
    "Yoga/Pilates", "Other",
}


def format_activity_type(activity_type: str, activity_name: str = "") -> tuple[str, str]:
    # First format the activity type as before
    formatted_type = activity_type.replace('_', ' ').title() if activity_type else "Unknown"

    # Initialize subtype as the same as the main type
    activity_subtype = formatted_type
    activity_type = formatted_type

    # Map of specific subtypes to their main types
    activity_mapping = {
        "Barre": "Strength",
        "Indoor Cardio": "Cardio",
        "Indoor Cycling": "Cycling",
        "Indoor Rowing": "Rowing",
        "Speed Walking": "Walking",
        "Strength Training": "Strength",
        "Treadmill Running": "Running",
        # 補上騎車相關的細分類型，Garmin 常見的 typeKey 都歸到 "Cycling"
        "Road Biking": "Cycling",
        "Mountain Biking": "Cycling",
        "Gravel Cycling": "Cycling",
        "Track Cycling": "Cycling",
        "Cyclocross": "Cycling",
        "Virtual Ride": "Cycling",
        "Bmx": "Cycling",
        "Recumbent Cycling": "Cycling",
    }

    # Special replacement for Rowing V2
    if formatted_type == "Rowing V2":
        activity_type = "Rowing"

    # Special case for Yoga and Pilates
    elif formatted_type in ["Yoga", "Pilates"]:
        activity_type = "Yoga/Pilates"
        activity_subtype = formatted_type

    # If the formatted type is in our mapping, update both main type and subtype
    if formatted_type in activity_mapping:
        activity_type = activity_mapping[formatted_type]
        activity_subtype = formatted_type

    # Special cases for activity names
    # 注意：原本這裡回傳主類型 "Meditation"，但你的 Notion「Activity Type」選單裡
    # 沒有這個選項，只有 "Relaxation"，所以改成對應到 "Relaxation"，
    # 子類型仍保留 "Meditation" 讓你知道細節。
    if activity_name and "meditation" in activity_name.lower():
        return "Relaxation", "Meditation"
    if activity_name and "barre" in activity_name.lower():
        return "Strength", "Barre"
    if activity_name and "stretch" in activity_name.lower():
        return "Stretching", "Stretching"

    # 安全防護網：如果最後判斷出來的主類型仍然不在 Notion 選單的合法選項清單裡
    # (代表 Garmin 傳回了一個目前對照表完全沒設想到的新分類)，
    # 就強制歸類成 "Other"，避免整支程式因為 Notion API 拒絕未知選項而崩潰。
    # 子類型維持原始格式化後的名稱，方便你之後在 Notion 裡看到是哪種活動、
    # 再回來決定要不要把它加進上面的 activity_mapping。
    if activity_type not in VALID_ACTIVITY_TYPES:
        activity_subtype = formatted_type
        activity_type = "Other"

    return activity_type, activity_subtype


def format_entertainment(activity_name: str) -> str:
    return activity_name.replace('ENTERTAINMENT', 'Netflix')


def format_training_message(message: str) -> str:
    messages = {
        'NO_': 'No Benefit',
        'MINOR_': 'Some Benefit',
        'RECOVERY_': 'Recovery',
        'MAINTAINING_': 'Maintaining',
        'IMPROVING_': 'Impacting',
        'IMPACTING_': 'Impacting',
        'HIGHLY_': 'Highly Impacting',
        'OVERREACHING_': 'Overreaching'
    }
    for key, value in messages.items():
        if message.startswith(key):
            return value
    return message


def format_training_effect(training_effect_label: str) -> str:
    return training_effect_label.replace('_', ' ').title()


def format_pace(average_speed: float) -> str:
    if average_speed > 0:
        pace_min_km = 1000 / (average_speed * 60)  # Convert to min/km
        minutes = int(pace_min_km)
        seconds = int((pace_min_km - minutes) * 60)
        return f"{minutes}:{seconds:02d} min/km"
    else:
        return ""


def activity_exists(
    notion_client: NotionClient,
    database_id: str,
    activity_id,
    activity_date: datetime,
    activity_type: str,
    activity_name: str,
) -> dict | None:
    # Check if an activity already exists in the Notion database and return it if found.

    # 優先用 activityId 精確比對(如果這筆Notion頁面有存的話)，
    # 比舊的日期+類型+名稱模糊比對準確、也不用擔心Notion把時間戳記截斷的問題
    if activity_id:
        id_query = notion_client.databases.query(
            database_id=database_id,
            filter={"property": "Garmin活動ID", "number": {"equals": activity_id}}
        )
        id_results = id_query['results']
        if id_results:
            return id_results[0]

    # 備援：舊資料還沒有存activityId，退回用原本的日期+類型+名稱比對方式
    # Determine the correct activity type for the lookup
    lookup_type = "Stretching" if "stretch" in activity_name.lower() else activity_type

    # Create a time window to search for the activity. Notion has been observed to truncate datetimes to the minutes in
    # some instances, causing the lookup using exact datetime to fail.
    lookup_min_date = activity_date - timedelta(minutes=5)
    lookup_max_date = activity_date + timedelta(minutes=5)

    query = notion_client.databases.query(
        database_id=database_id,
        filter={
            "and": [
                {"property": "日期", "date": {"on_or_after": lookup_min_date.isoformat()}},
                {"property": "日期", "date": {"on_or_before": lookup_max_date.isoformat()}},
                # Further refine the search by activity type and name
                {"property": "活動類型", "select": {"equals": lookup_type}},
                {"property": "活動名稱", "title": {"equals": activity_name}}
            ]
        }
    )
    results = query['results']
    return results[0] if results else None


def activity_needs_update(existing_activity: dict, new_activity: dict) -> bool:
    existing_props = existing_activity['properties']

    activity_name = new_activity.get('activityName', '').lower()
    activity_type, activity_subtype = format_activity_type(
        new_activity.get('activityType', {}).get('typeKey', 'Unknown'),
        activity_name
    )

    # Check if '活動子類型' property exists
    has_subactivity = (
        '活動子類型' in existing_props and
        existing_props['活動子類型'] is not None and
        existing_props['活動子類型'].get('select') is not None
    )

    return (
        existing_props['距離']['number'] != round(new_activity.get('distance', 0) / 1000, 2) or
        existing_props['時間']['number'] != round(new_activity.get('duration', 0) / 60, 2) or
        existing_props['卡路里']['number'] != round(new_activity.get('calories', 0)) or
        existing_props['平均配速']['rich_text'][0]['text']['content'] != format_pace(
        new_activity.get('averageSpeed', 0)
    ) or
        existing_props['平均功率']['number'] != round(new_activity.get('avgPower', 0), 1) or
        existing_props['最大功率']['number'] != round(new_activity.get('maxPower', 0), 1) or
        existing_props['訓練效果']['select']['name'] != format_training_effect(
        new_activity.get('trainingEffectLabel', 'Unknown')
    ) or
        existing_props['有氧']['number'] != round(new_activity.get('aerobicTrainingEffect', 0), 1) or
        existing_props['有氧效果']['select']['name'] != format_training_message(
        new_activity.get('aerobicTrainingEffectMessage', 'Unknown')
    ) or
        existing_props['無氧']['number'] != round(new_activity.get('anaerobicTrainingEffect', 0), 1) or
        existing_props['無氧效果']['select']['name'] != format_training_message(
        new_activity.get('anaerobicTrainingEffectMessage', 'Unknown')
    ) or
        existing_props['個人紀錄']['checkbox'] != new_activity.get('pr', False) or
        existing_props['我的最愛']['checkbox'] != new_activity.get('favorite', False) or
        existing_props['活動類型']['select']['name'] != activity_type or
        (has_subactivity and existing_props['活動子類型']['select']['name'] != activity_subtype) or
        (not has_subactivity)  # If the property doesn't exist, we need an update
    )


def write_activity_to_d1(activity: dict, activity_type: str, activity_subtype: str, lap_json: str | None = None) -> None:
    """
    把這筆活動備份寫進Cloudflare D1，用 activity_id 當主鍵，
    INSERT OR REPLACE 讓重複執行時自動變成更新。

    注意：只有「新建立」的活動會呼叫這個函式(在create_activity裡)，
    已存在、只是更新的活動不會重寫D1，避免用None把之前已經備份好的
    逐圈資料(lap_json)覆蓋掉。
    """
    activity_id = activity.get('activityId')
    if not activity_id:
        return

    extended = build_extended_properties(activity)
    category = get_sport_category(activity.get('activityType', {}).get('typeKey', ''))

    # startTimeGMT 是Garmin給的GMT時間字串(沒有時區標示)，這裡明確標記成UTC，
    # 再轉換成台北當地時間，才能算出正確的「當地日期」跟完整時間戳記
    start_time_gmt_raw = activity.get('startTimeGMT')
    local_date = None
    started_at_local = None
    if start_time_gmt_raw:
        start_time_utc = datetime.strptime(start_time_gmt_raw, '%Y-%m-%d %H:%M:%S').replace(tzinfo=UTC)
        start_time_local = start_time_utc.astimezone(local_tz)
        local_date = start_time_local.strftime('%Y-%m-%d')
        started_at_local = start_time_local.isoformat()

    def num(prop_name):
        prop = extended.get(prop_name)
        return prop.get('number') if prop else None

    def text(prop_name):
        prop = extended.get(prop_name)
        if not prop:
            return None
        blocks = prop.get('rich_text', [])
        return blocks[0]['text']['content'] if blocks else None

    sql = """
        INSERT OR REPLACE INTO activities (
            activity_id, date, started_at_local, activity_type, activity_subtype, activity_name, category,
            distance_km, duration_min, calories, avg_pace, avg_power, max_power,
            training_effect, aerobic, aerobic_effect, anaerobic, anaerobic_effect,
            is_pr, is_favorite, avg_hr, max_hr, training_load,
            moderate_intensity_min, vigorous_intensity_min, body_battery_change, lap_count,
            moving_duration_sec, cadence, max_cadence, steps,
            vertical_oscillation, ground_contact_time, stride_length, vertical_ratio,
            elevation_gain, elevation_loss, max_elevation, min_elevation, location_name,
            lap_data_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = [
        activity_id,
        local_date,
        started_at_local,
        activity_type,
        activity_subtype,
        format_entertainment(activity.get('activityName', 'Unnamed Activity')),
        category,
        round(activity.get('distance', 0) / 1000, 2),
        round(activity.get('duration', 0) / 60, 2),
        round(activity.get('calories', 0)),
        format_pace(activity.get('averageSpeed', 0)),
        round(activity.get('avgPower', 0), 1),
        round(activity.get('maxPower', 0), 1),
        format_training_effect(activity.get('trainingEffectLabel', 'Unknown')),
        round(activity.get('aerobicTrainingEffect', 0), 1),
        format_training_message(activity.get('aerobicTrainingEffectMessage', 'Unknown')),
        round(activity.get('anaerobicTrainingEffect', 0), 1),
        format_training_message(activity.get('anaerobicTrainingEffectMessage', 'Unknown')),
        1 if activity.get('pr', False) else 0,
        1 if activity.get('favorite', False) else 0,
        num('平均心率'),
        num('最大心率'),
        num('訓練負荷'),
        num('中等強度分鐘'),
        num('劇烈強度分鐘'),
        num('Body Battery消耗量'),
        num('圈數'),
        num('移動時間(秒)'),
        num('步頻'),
        num('最大步頻'),
        num('步數'),
        num('垂直振幅'),
        num('觸地時間'),
        num('步幅長度'),
        num('垂直比'),
        num('爬升高度'),
        num('下降高度'),
        num('最高海拔'),
        num('最低海拔'),
        text('地點名稱'),
        lap_json,
        datetime.now(local_tz).isoformat(),
    ]

    result = execute_d1_query(sql, params)
    if result:
        print(f"  已備份至D1: activity_id={activity_id}")


def create_activity(notion_client: NotionClient, database_id: str, activity: dict, garmin_client: GarminClient = None) -> None:
    # Create a new activity in the Notion database
    activity_date = activity.get('startTimeGMT')
    activity_name = format_entertainment(activity.get('activityName', 'Unnamed Activity'))
    activity_type, activity_subtype = format_activity_type(
        activity.get('activityType', {}).get('typeKey', 'Unknown'),
        activity_name
    )

    # Get icon for the activity type
    icon_url = ACTIVITY_ICONS.get(activity_subtype if activity_subtype != activity_type else activity_type)

    properties = {
        "日期": {"date": {"start": activity_date}},
        "Garmin活動ID": {"number": activity.get('activityId')},
        "活動類型": {"select": {"name": activity_type}},
        "活動子類型": {"select": {"name": activity_subtype}},
        "活動名稱": {"title": [{"text": {"content": activity_name}}]},
        "距離": {"number": round(activity.get('distance', 0) / 1000, 2)},
        "時間": {"number": round(activity.get('duration', 0) / 60, 2)},
        "卡路里": {"number": round(activity.get('calories', 0))},
        "平均配速": {"rich_text": [{"text": {"content": format_pace(activity.get('averageSpeed', 0))}}]},
        "平均功率": {"number": round(activity.get('avgPower', 0), 1)},
        "最大功率": {"number": round(activity.get('maxPower', 0), 1)},
        "訓練效果": {"select": {"name": format_training_effect(activity.get('trainingEffectLabel', 'Unknown'))}},
        "有氧": {"number": round(activity.get('aerobicTrainingEffect', 0), 1)},
        "有氧效果": {
            "select": {"name": format_training_message(activity.get('aerobicTrainingEffectMessage', 'Unknown'))}
        },
        "無氧": {"number": round(activity.get('anaerobicTrainingEffect', 0), 1)},
        "無氧效果": {
            "select": {"name": format_training_message(activity.get('anaerobicTrainingEffectMessage', 'Unknown'))}
        },
        "個人紀錄": {"checkbox": activity.get('pr', False)},
        "我的最愛": {"checkbox": activity.get('favorite', False)}
    }

    properties.update(build_extended_properties(activity))

    # 只有在新建立活動、且有提供garmin_client時，才額外呼叫API抓逐圈資料
    # (已存在的舊活動不會回頭補這個欄位，避免每次同步都重複打API)
    if garmin_client is not None:
        lap_json = get_lap_summary_json(garmin_client, activity.get('activityId'))
        properties["逐圈資料(JSON)"] = build_lap_data_property(lap_json)

    page = {
        "parent": {"database_id": database_id},
        "properties": properties,
    }

    if icon_url:
        page["icon"] = {"type": "external", "external": {"url": icon_url}}

    notion_client.pages.create(**page)

    write_activity_to_d1(activity, activity_type, activity_subtype, lap_json if garmin_client is not None else None)


def update_activity(notion_client: NotionClient, existing_activity: dict, new_activity: dict) -> None:
    # Update an existing activity in the Notion database with new data
    activity_name = new_activity.get('activityName', 'Unnamed Activity')
    activity_type, activity_subtype = format_activity_type(
        new_activity.get('activityType', {}).get('typeKey', 'Unknown'),
        activity_name
    )

    # Get icon for the activity type
    icon_url = ACTIVITY_ICONS.get(activity_subtype if activity_subtype != activity_type else activity_type)

    properties = {
        "Garmin活動ID": {"number": new_activity.get('activityId')},
        "活動類型": {"select": {"name": activity_type}},
        "活動子類型": {"select": {"name": activity_subtype}},
        "距離": {"number": round(new_activity.get('distance', 0) / 1000, 2)},
        "時間": {"number": round(new_activity.get('duration', 0) / 60, 2)},
        "卡路里": {"number": round(new_activity.get('calories', 0))},
        "平均配速": {"rich_text": [{"text": {"content": format_pace(new_activity.get('averageSpeed', 0))}}]},
        "平均功率": {"number": round(new_activity.get('avgPower', 0), 1)},
        "最大功率": {"number": round(new_activity.get('maxPower', 0), 1)},
        "訓練效果": {
            "select": {"name": format_training_effect(new_activity.get('trainingEffectLabel', 'Unknown'))}
        },
        "有氧": {"number": round(new_activity.get('aerobicTrainingEffect', 0), 1)},
        "有氧效果": {
            "select": {"name": format_training_message(new_activity.get('aerobicTrainingEffectMessage', 'Unknown'))}
        },
        "無氧": {"number": round(new_activity.get('anaerobicTrainingEffect', 0), 1)},
        "無氧效果": {
            "select": {"name": format_training_message(new_activity.get('anaerobicTrainingEffectMessage', 'Unknown'))}
        },
        "個人紀錄": {"checkbox": new_activity.get('pr', False)},
        "我的最愛": {"checkbox": new_activity.get('favorite', False)}
    }

    properties.update(build_extended_properties(new_activity))

    update = {
        "page_id": existing_activity['id'],
        "properties": properties,
    }

    if icon_url:
        update["icon"] = {"type": "external", "external": {"url": icon_url}}

    notion_client.pages.update(**update)


def main():
    load_dotenv()

    # Initialize Garmin and Notion clients using environment variables
    garmin_client, garmin_configuration = get_garmin_client()
    notion_client, notion_dbs = get_notion_client()

    database_id = notion_dbs.activities

    # Get all activities
    activities = get_all_activities(garmin_client, garmin_configuration.activity_fetch_limit)

    # Process all activities
    for activity in activities:
        activity_date_raw: str = activity.get('startTimeGMT')
        activity_date: datetime = (
            datetime
            .strptime(activity_date_raw, '%Y-%m-%d %H:%M:%S')  # Parse as format received from Garmin
            .replace(tzinfo=UTC)  # Set timezone to UTC, as Garmin times are in GMT/UTC. Close enough.
        )

        activity_name = format_entertainment(activity.get('activityName', 'Unnamed Activity'))
        activity_type, activity_subtype = format_activity_type(
            activity.get('activityType', {}).get('typeKey', 'Unknown'),
            activity_name
        )

        # Check if activity already exists in Notion
        existing_activity = activity_exists(
            notion_client, database_id, activity.get('activityId'), activity_date, activity_type, activity_name
        )

        if existing_activity:
            if activity_needs_update(existing_activity, activity):
                update_activity(notion_client, existing_activity, activity)
                # print(f"Updated: {activity_type} - {activity_name}")
        else:
            create_activity(notion_client, database_id, activity, garmin_client)
            # print(f"Created: {activity_type} - {activity_name}")


if __name__ == '__main__':
    main()
