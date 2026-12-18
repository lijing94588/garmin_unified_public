import os
from dataclasses import dataclass

from notion_client import Client


@dataclass(frozen=True)
class NotionDatabases:
    activities: str
    personal_records: str
    sleep: str
    daily_steps: str
    health_metrics: str
    wellness: str


class _DatabasesCompatProxy:
    """提供與舊版 databases.query 相容的介面，底層改走 2025-09-03 data_sources.query。"""

    def __init__(self, client: Client, resolve_ds_fn):
        self._client = client
        self._databases = client.databases
        self._resolve_ds = resolve_ds_fn

    def query(self, database_id: str, **kwargs):
        data_source_id = self._resolve_ds(database_id)
        if not data_source_id:
            raise ValueError(
                f"Notion database ({database_id}) 找不到任何 data_source，"
                "請確認 Integration 已加入該資料庫的 Connections。"
            )
        return self._client.data_sources.query(data_source_id=data_source_id, **kwargs)

    def __getattr__(self, name: str):
        return getattr(self._databases, name)


class _PagesCompatProxy:
    """建立頁面時自動將 parent.database_id 轉為 2025-09-03 data_source_id（若有）。"""

    def __init__(self, client: Client, resolve_ds_fn):
        self._pages = client.pages
        self._resolve_ds = resolve_ds_fn

    def create(self, **kwargs):
        parent = kwargs.get("parent")
        if isinstance(parent, dict) and "database_id" in parent and "data_source_id" not in parent:
            data_source_id = self._resolve_ds(parent["database_id"])
            if data_source_id:
                kwargs = {
                    **kwargs,
                    "parent": {"type": "data_source_id", "data_source_id": data_source_id},
                }
        return self._pages.create(**kwargs)

    def __getattr__(self, name: str):
        return getattr(self._pages, name)


class NotionCompatClient:
    """
    封裝 notion-client (Notion API 2025-09-03)，保留對既有 workflows/ 與 backfill/
    內 `databases.query` / `pages.create(parent={"database_id": ...})` 的 100% 相容性，
    同時完整暴露原生 `data_sources` 等 2025-09-03 API。
    """

    def __init__(self, auth: str, notion_version: str = "2025-09-03"):
        self._client = Client(auth=auth, notion_version=notion_version)
        self._ds_cache: dict[str, str] = {}
        self.databases = _DatabasesCompatProxy(self._client, self.resolve_data_source_id)
        self.pages = _PagesCompatProxy(self._client, self.resolve_data_source_id)

    def resolve_data_source_id(self, database_id: str) -> str | None:
        if database_id in self._ds_cache:
            return self._ds_cache[database_id]
        db = self._client.databases.retrieve(database_id=database_id)
        data_sources = db.get("data_sources", [])
        if not data_sources:
            return None
        ds_id = data_sources[0]["id"]
        self._ds_cache[database_id] = ds_id
        return ds_id

    def __getattr__(self, name: str):
        return getattr(self._client, name)


def get_notion_client() -> tuple[NotionCompatClient, NotionDatabases]:
    print("Initializing Notion client (API 2025-09-03)...")

    notion_databases = NotionDatabases(
        activities=os.getenv("NOTION_DB_ID"),
        personal_records=os.getenv("NOTION_PR_DB_ID"),
        sleep=os.getenv("NOTION_SLEEP_DB_ID"),
        daily_steps=os.getenv("NOTION_STEPS_DB_ID"),
        health_metrics=os.getenv("NOTION_HEALTH_METRICS_DB_ID"),
        wellness=os.getenv("NOTION_WELLNESS_DB_ID"),
    )

    notion_token = os.getenv("NOTION_TOKEN")
    notion_client = NotionCompatClient(auth=notion_token, notion_version="2025-09-03")

    print("Notion client initialized.")

    return notion_client, notion_databases
