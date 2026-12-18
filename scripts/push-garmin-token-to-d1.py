"""
手動把 .env 裡的 GARMIN_AUTH_TOKEN 推送到 Cloudflare D1 的 credentials 表。

整合後的統一獨立版本（不依賴 src.helpers，可在任何目錄直接執行）：
    uv run python scripts/push-garmin-token-to-d1.py

使用時機：當你在本機用 scripts/generate-garmin-token.py 重新產生了
新的 token、貼進 .env 之後，執行這支腳本，就能讓 D1 裡的 token 更新成最新的，
所有共用此 D1 的同步與分析工作流程下次執行時都會自動讀到。
"""
import os
from datetime import datetime, UTC

import httpx
from dotenv import load_dotenv


def main():
    load_dotenv()

    token = os.getenv("GARMIN_AUTH_TOKEN")
    if not token:
        print("錯誤：.env 裡找不到 GARMIN_AUTH_TOKEN，請先把新產生的 token 貼進 .env 再執行這支腳本。")
        return

    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    api_token = os.getenv("CLOUDFLARE_API_TOKEN")
    database_id = os.getenv("CLOUDFLARE_D1_DATABASE_ID")

    if not all([account_id, api_token, database_id]):
        print(
            "失敗：請檢查 .env 裡 CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN / "
            "CLOUDFLARE_D1_DATABASE_ID 這三個變數是否都設定正確。"
        )
        return

    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/d1/database/{database_id}/query"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    body = {
        "sql": "INSERT OR REPLACE INTO credentials (key, value, updated_at) VALUES (?, ?, ?)",
        "params": ["garmin_auth_token", token, datetime.now(UTC).isoformat()],
    }

    try:
        response = httpx.post(url, headers=headers, json=body, timeout=15)
        response.raise_for_status()
        result = response.json()
        if result.get("success"):
            print("成功：已將 .env 裡的 GARMIN_AUTH_TOKEN 推送到 D1。")
        else:
            print(f"失敗：D1 回應內容: {result}")
    except Exception as e:
        print(f"失敗：{e}")


if __name__ == "__main__":
    main()
