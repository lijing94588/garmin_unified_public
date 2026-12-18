import os

import httpx


def get_d1_config():
    return {
        "account_id": os.getenv("CLOUDFLARE_ACCOUNT_ID"),
        "api_token": os.getenv("CLOUDFLARE_API_TOKEN"),
        "database_id": os.getenv("CLOUDFLARE_D1_DATABASE_ID"),
    }


def execute_d1_query(sql: str, params: list = None) -> dict | None:
    """
    透過 Cloudflare D1 的 HTTP API 執行一段SQL(通常是 INSERT OR REPLACE)。

    設計原則：D1寫入是「備份用途」，不是核心功能，所以這裡刻意設計成
    任何失敗(缺設定、網路問題、SQL錯誤)都只印警告、回傳None，
    絕對不會讓整個同步流程(Notion那邊)因此中斷。
    """
    config = get_d1_config()
    account_id = config["account_id"]
    api_token = config["api_token"]
    database_id = config["database_id"]

    if not all([account_id, api_token, database_id]):
        print("  Warning: Cloudflare D1 環境變數未設定齊全，跳過D1寫入。")
        return None

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{database_id}/query"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    body = {"sql": sql, "params": params or []}

    try:
        response = httpx.post(url, headers=headers, json=body, timeout=15)
        response.raise_for_status()
        result = response.json()
        if not result.get("success"):
            print(f"  Warning: D1寫入失敗: {result}")
            return None
        return result
    except Exception as e:
        print(f"  Warning: D1寫入時發生例外: {e}")
        return None
