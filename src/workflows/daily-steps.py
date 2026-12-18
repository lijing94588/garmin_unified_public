from datetime import date, datetime, timedelta

import pytz
from dotenv import load_dotenv

from src.helpers import get_garmin_client, get_notion_client, execute_d1_query

local_tz = pytz.timezone("Asia/Taipei")


def get_all_daily_steps(garmin):
    """
    Get last x days of daily step count data from Garmin Connect.
    """
    startdate = date.today() - timedelta(days=1)
    daterange = [startdate + timedelta(days=x)
                 for x in range((date.today() - startdate).days)]  # excl. today
    daily_steps = []
    for d in daterange:
        daily_steps += garmin.get_daily_steps(d.isoformat(), d.isoformat())
    return daily_steps


def get_floors_and_intensity(garmin, cdate: str):
    """
    樓層爬升/下降、強度分鐘都藏在 get_user_summary() 這支「每日總覽」API裡，
    不用額外呼叫別的API。這幾個欄位已經在Wellness功能開發時實際驗證過。
    """
    try:
        summary = garmin.get_user_summary(cdate)
        if not summary:
            return None, None, None, None, None, None
        return (
            summary.get('floorsAscended'),
            summary.get('floorsDescended'),
            summary.get('userFloorsAscendedGoal'),
            summary.get('moderateIntensityMinutes'),
            summary.get('vigorousIntensityMinutes'),
            summary.get('intensityMinutesGoal'),
        )
    except Exception as e:
        print(f"  Warning: Could not fetch floors/intensity data for {cdate}: {e}")
        return None, None, None, None, None, None


def daily_steps_exist(client, database_id, activity_date):
    """
    Check if daily step count already exists in the Notion database.
    """
    query = client.databases.query(
        database_id=database_id,
        filter={
            "and": [
                {"property": "日期", "date": {"equals": activity_date}},
                {"property": "活動類型", "title": {"equals": "Walking"}}
            ]
        }
    )
    results = query['results']
    return results[0] if results else None


def steps_need_update(existing_steps, new_steps):
    """
    Compare existing steps data with imported data to determine if an update is needed.
    """
    existing_props = existing_steps['properties']
    activity_type = "Walking"

    return (
        existing_props['總步數']['number'] != new_steps.get('totalSteps') or
        existing_props['步數目標']['number'] != new_steps.get('stepGoal') or
        existing_props['總距離']['number'] != new_steps.get('totalDistance') or
        existing_props['活動類型']['title'] != activity_type
    )


def build_extended_properties(floors_up, floors_down, floors_goal, moderate_min, vigorous_min, intensity_goal):
    properties = {}
    if floors_up is not None:
        properties["樓層爬升"] = {"number": floors_up}
    if floors_down is not None:
        properties["樓層下降"] = {"number": floors_down}
    if floors_goal is not None:
        properties["樓層目標"] = {"number": floors_goal}
    if moderate_min is not None:
        properties["中等強度分鐘"] = {"number": moderate_min}
    if vigorous_min is not None:
        properties["劇烈強度分鐘"] = {"number": vigorous_min}
    if intensity_goal is not None:
        properties["強度分鐘目標"] = {"number": intensity_goal}
    return properties


def update_daily_steps(client, existing_steps, new_steps, extended_properties):
    """
    Update an existing daily steps entry in the Notion database with new data.
    """
    total_distance = new_steps.get('totalDistance')
    if total_distance is None:
        total_distance = 0
    properties = {
        "活動類型": {"title": [{"text": {"content": "Walking"}}]},
        "總步數": {"number": new_steps.get('totalSteps')},
        "步數目標": {"number": new_steps.get('stepGoal')},
        "總距離": {"number": round(total_distance / 1000, 2)}
    }
    properties.update(extended_properties)

    update = {
        "page_id": existing_steps['id'],
        "properties": properties,
    }

    client.pages.update(**update)


def create_daily_steps(client, database_id, steps, extended_properties):
    """
    Create a new daily steps entry in the Notion database.
    """
    total_distance = steps.get('totalDistance')
    if total_distance is None:
        total_distance = 0
    properties = {
        "活動類型": {"title": [{"text": {"content": "Walking"}}]},
        "日期": {"date": {"start": steps.get('calendarDate')}},
        "總步數": {"number": steps.get('totalSteps')},
        "步數目標": {"number": steps.get('stepGoal')},
        "總距離": {"number": round(total_distance / 1000, 2)}
    }
    properties.update(extended_properties)

    page = {
        "parent": {"database_id": database_id},
        "properties": properties,
    }

    client.pages.create(**page)


def write_daily_steps_to_d1(steps_date, steps, floors_up, floors_down, floors_goal,
                             moderate_min, vigorous_min, intensity_goal):
    total_distance = steps.get('totalDistance') or 0
    sql = """
        INSERT OR REPLACE INTO daily_steps (
            date, total_steps, step_goal, total_distance_km,
            floors_up, floors_down, floors_goal,
            moderate_intensity_min, vigorous_intensity_min, intensity_goal, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    params = [
        steps_date, steps.get('totalSteps'), steps.get('stepGoal'), round(total_distance / 1000, 2),
        floors_up, floors_down, floors_goal,
        moderate_min, vigorous_min, intensity_goal,
        datetime.now(local_tz).isoformat(),
    ]
    result = execute_d1_query(sql, params)
    if result:
        print(f"  已備份至D1: {steps_date}")


def main():
    load_dotenv()

    # Initialize Garmin and Notion clients using environment variables
    garmin_client, _ = get_garmin_client()
    notion_client, notion_dbs = get_notion_client()

    database_id = notion_dbs.daily_steps

    daily_steps = get_all_daily_steps(garmin_client)
    for steps in daily_steps:
        steps_date = steps.get('calendarDate')

        floors_up, floors_down, floors_goal, moderate_min, vigorous_min, intensity_goal = \
            get_floors_and_intensity(garmin_client, steps_date)
        extended_properties = build_extended_properties(
            floors_up, floors_down, floors_goal, moderate_min, vigorous_min, intensity_goal
        )

        existing_steps = daily_steps_exist(notion_client, database_id, steps_date)
        if existing_steps:
            if steps_need_update(existing_steps, steps):
                update_daily_steps(notion_client, existing_steps, steps, extended_properties)
        else:
            create_daily_steps(notion_client, database_id, steps, extended_properties)

        # D1備份：每天都同步一次(INSERT OR REPLACE本身就是安全的)
        write_daily_steps_to_d1(
            steps_date, steps, floors_up, floors_down, floors_goal,
            moderate_min, vigorous_min, intensity_goal
        )


if __name__ == '__main__':
    main()
