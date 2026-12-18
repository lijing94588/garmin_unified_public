import os
import time
from dataclasses import dataclass
from datetime import datetime, UTC

from dotenv import load_dotenv
from garminconnect import Garmin
from garminconnect.exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
)

from ._get_d1_client import execute_d1_query


@dataclass(frozen=True)
class GarminConfiguration:
    activity_fetch_limit: int


def get_garmin_client() -> tuple[Garmin, GarminConfiguration]:
    load_dotenv()

    print("Initializing Garmin client...")

    garmin_client = _get_garmin_client()
    garmin_configuration = _get_garmin_configuration()

    print("Garmin client authenticated successfully.")

    _write_token_to_d1(garmin_client)

    return garmin_client, garmin_configuration


def _get_token_from_d1() -> str | None:
    """
    從D1的 credentials 表讀取目前最新的Garmin token。
    這個D1資料庫是跟另一個repo(garmin_notion_analyzer_M)共用的，
    等於兩邊都讀寫同一份token，不用再各自維護、互相同步。

    讀不到(D1沒設定/資料庫是空的/網路問題)就回傳None，讓外層退回用
    GARMIN_AUTH_TOKEN這個Secret當作起始值，不會讓整個流程中斷。
    """
    try:
        sql = "SELECT value FROM credentials WHERE key = ?"
        result = execute_d1_query(sql, ["garmin_auth_token"])
        if not result:
            return None
        rows = (result.get('result') or [{}])[0].get('results', [])
        if rows and rows[0].get('value'):
            return rows[0]['value']
        return None
    except Exception as e:
        print(f"Warning: could not read Garmin token from D1: {e}")
        return None


def _write_token_to_d1(garmin_client: Garmin) -> None:
    """
    把這次登入後(可能已經被Garmin自動更新過的)token內容寫回D1，
    讓下次不管是這個repo還是garmin_notion_analyzer_M執行，
    都能讀到最新的token，不用手動同步兩邊。

    D1寫入失敗不該讓整個同步流程中斷，只印警告。
    """
    try:
        token_str = garmin_client.client.dumps()
        sql = """
            INSERT OR REPLACE INTO credentials (key, value, updated_at)
            VALUES (?, ?, ?)
        """
        params = ["garmin_auth_token", token_str, datetime.now(UTC).isoformat()]
        result = execute_d1_query(sql, params)
        if result:
            print("Refreshed Garmin token written to D1.")
    except Exception as e:
        print(f"Warning: could not write refreshed Garmin token to D1: {e}")


def _get_garmin_client() -> Garmin:
    # 優先用D1裡的最新token，讀不到才退回用GARMIN_AUTH_TOKEN這個Secret/環境變數
    # 當作起始值(例如D1裡的credentials表第一次還是空的時候)
    garmin_auth_token = _get_token_from_d1()
    if garmin_auth_token:
        print("Using Garmin token from D1.")
    else:
        garmin_auth_token = os.getenv("GARMIN_AUTH_TOKEN")
        if garmin_auth_token:
            print("D1 has no token yet, using GARMIN_AUTH_TOKEN as the starting value.")

    if not garmin_auth_token:
        raise ValueError(
            "GARMIN_AUTH_TOKEN is required (D1 is empty and no fallback secret is set). "
            "See README_AUTH_SETUP.md for instructions on generating a token."
        )

    garmin_client = Garmin()
    last_exception = None
    for attempt in range(3):
        try:
            garmin_client.login(tokenstore=garmin_auth_token)
            return garmin_client
        except (GarminConnectAuthenticationError, GarminConnectConnectionError) as error:
            last_exception = error
            if attempt < 2:
                print(
                    f"Garmin authentication attempt {attempt + 1}/3 failed. "
                    "Retrying in 2 seconds..."
                )
                time.sleep(2)

    raise ValueError(
        "Unable to authenticate with Garmin after 3 attempts. "
        "Regenerate the token by running scripts/generate-garmin-token.py, then run "
        "scripts/push-garmin-token-to-d1.py to push the new token into D1."
    ) from last_exception


def _get_garmin_configuration():
    return GarminConfiguration(
        activity_fetch_limit=int(os.getenv("GARMIN_ACTIVITIES_FETCH_LIMIT", "10")),
    )
