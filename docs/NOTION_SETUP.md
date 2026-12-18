# Notion Setup Guide / Notion 資料庫建置指南

This guide explains how to configure your Notion Integration (API version **`2025-09-03`**) and create all **9 Notion databases** expected by `garmin_unified`.

本指南說明如何建立 Notion Integration（API 版本 **`2025-09-03`**）以及本專案所需的全部 **9 個 Notion 資料庫**。

---

## ⚠️ Important Language & Naming Note / 欄位命名提醒

For backward compatibility with existing dashboards and downstream tools:
- **8 databases** use **Traditional Chinese** property names (`Activity`, `Sleep`, `Personal Records`, `Daily Steps`, `Wellness`, `Weekly Resilience Metrics`, `Daily Training Load`, `PR Events`).
- **1 database** (`Health Metrics`) uses **English** property names.
- All property names, casing, and Notion property types (`title`, `date`, `number`, `select`, `checkbox`, `rich_text`) must match **exactly** as listed below.

---

## Step 1: Create a Notion Integration & Share Databases / 建立整合並授權

1. Open [https://www.notion.so/my-integrations](https://www.notion.so/my-integrations) → **New integration**.
2. Copy the **Internal Integration Secret** (`NOTION_TOKEN`).
3. For every database you create below, open the database page in Notion → click `...` (top-right) → **Connections** → add your Integration.
4. Copy each database's 32-character ID from its URL (`https://www.notion.so/<DATABASE_ID>?v=...`).

---

## Step 2: Core Sync Databases (6 Databases)

### 1. Activity (`NOTION_DB_ID` / `NOTION_ACTIVITY_DB_ID`)
| Property Name | Notion Type | Notes / Options |
|---|---|---|
| `活動名稱` | Title | Primary title |
| `日期` | Date | Activity start timestamp |
| `Garmin活動ID` | Number | Garmin `activityId` |
| `活動類型` | Select | `Breathwork`, `Relaxation`, `Cardio`, `Cycling`, `Hiking`, `Rowing`, `Running`, `Strength`, `Stretching`, `Swimming`, `Walking`, `Yoga/Pilates`, `Other` |
| `活動子類型` | Select | Auto-populated subtypes |
| `類別` | Select | `跑步`, `騎車`, `其他` |
| `距離` / `時間` / `卡路里` | Number | km, min, kcal |
| `平均配速` | Text (`rich_text`) | e.g. `5:30 min/km` |
| `平均功率` / `最大功率` | Number | Watts |
| `訓練效果` | Select | e.g. `Aerobic Base`, `Tempo`, `Threshold`, `VO2Max`, `Recovery`, etc. |
| `有氧` / `無氧` | Number | Training effect score |
| `有氧效果` / `無氧效果` | Select | `No Benefit`, `Some Benefit`, `Recovery`, `Maintaining`, `Impacting`, `Highly Impacting`, `Overreaching` |
| `個人紀錄` / `我的最愛` | Checkbox | Boolean |
| `平均心率` / `最大心率` / `訓練負荷` | Number | bpm, load |
| `中等強度分鐘` / `劇烈強度分鐘` / `Body Battery消耗量` / `圈數` / `移動時間(秒)` | Number | Common metrics |
| `步頻` / `最大步頻` / `步數` / `垂直振幅` / `觸地時間` / `步幅長度` / `垂直比` | Number | Running dynamics |
| `爬升高度` / `下降高度` / `最高海拔` / `最低海拔` | Number | Cycling elevation |
| `地點名稱` / `逐圈資料(JSON)` | Text (`rich_text`) | Location & compact lap JSON |

### 2. Sleep (`NOTION_SLEEP_DB_ID`)
| Property Name | Notion Type | Notes |
|---|---|---|
| `日期` | Title | `DD.MM.YYYY` |
| `醒來日期` | Date | `YYYY-MM-DD` |
| `醒來完整日期與時間` | Date | Start–End UTC ISO |
| `睡眠時間(起訖)` | Text (`rich_text`) | `HH:MM → HH:MM` |
| `持續時間(h)` / `淺層睡眠(h)` / `深層睡眠(h)` / `REM(h)` / `清醒/睡不安穩(h)` | Number | Hours (1 decimal) |
| `持續時間` / `淺層睡眠` / `深層睡眠` / `REM` / `清醒/睡不安穩` | Text (`rich_text`) | `Xh Ym` |
| `靜止心率` / `平均血氧飽和度` / `最低血氧飽和度` / `最高血氧飽和度` | Number | |
| `夜間HRV` / `平均呼吸速率` / `最低呼吸速率` / `最高呼吸速率` / `平均睡眠壓力` / `Body Battery恢復量` / `睡眠總分` / `皮膚溫度差異(°C)` / `皮膚溫度校準天數` | Number | |
| `HRV狀態` / `睡眠評語` / `個人化睡眠洞察` / `睡眠總分評級` | Text (`rich_text`) | |
| `皮膚溫度有資料` | Checkbox | |

### 3. Personal Records (`NOTION_PR_DB_ID`)
| Property Name | Notion Type | Notes |
|---|---|---|
| `類別` | Title | Record name (`1K`, `5K`, `10K`, `Longest Run`, etc.) |
| `日期` | Date | PR timestamp |
| `活動類型` | Select | e.g. `Running`, `Cycling`, `Walking` |
| `typeId` | Number | Garmin PR `typeId` |
| `個人紀錄` | Checkbox | Current active PR |
| `紀錄` / `配速` | Text (`rich_text`) | Formatted value & pace |

### 4. Daily Steps (`NOTION_STEPS_DB_ID`)
| Property Name | Notion Type | Notes |
|---|---|---|
| `活動類型` | Title | `"Walking"` |
| `日期` | Date | `YYYY-MM-DD` |
| `總步數` / `步數目標` / `總距離` / `樓層爬升` / `樓層下降` / `樓層目標` / `中等強度分鐘` / `劇烈強度分鐘` / `強度分鐘目標` | Number | |

### 5. Health Metrics (`NOTION_HEALTH_METRICS_DB_ID`)
*(Uses English property names)*

| Property Name | Notion Type |
|---|---|
| `Name` | Title |
| `Date` | Date |
| `Vo2max` / `HRV(avg)` / `HRV.avg(7 days)` / `Weight(kg)` / `BMI` / `EnduranceScore` / `LactateThresholdHR` | Number |
| `HRV(status)` / `Race5K` / `Race10K` / `RaceHalfMarathon` / `RaceMarathon` / `LactateThresholdPace` | Text (`rich_text`) |

### 6. Wellness (`NOTION_WELLNESS_DB_ID`)
| Property Name | Notion Type | Notes |
|---|---|---|
| `紀錄名稱` | Title | `Wellness YYYY-MM-DD` |
| `日期` / `最後同步時間` | Date | |
| `資料來源` / `資料品質` / `壓力程度` / `今日建議狀態` | Select | Stress: `低`/`中`/`高`/`未知`; Advice: `正常`/`留意`/`減量`/`休息`/`資料不足` |
| `來源紀錄 ID` / `資料雜湊` / `主觀感受` | Text (`rich_text`) | |
| `靜息心率` / `HRV` / `睡眠時間` / `睡眠評分` / `恢復評分` / `Body Battery` | Number | |
| `疲勞程度` / `肌肉痠痛` | Select | *(Optional manual input columns read by Resilience Analysis)* |

---

## Step 3: Mental Resilience Databases (3 Databases)

### 7. Weekly Resilience Metrics (`NOTION_WEEKLY_DB_ID`)
- **Title**: `週結束日期`
- **Date**: `日期`, `更新時間`
- **Select**: `風險評語`, `垂直比評語`, `步頻評語`, `EF評語`, `週末TSB狀態評語`
- **Text (`rich_text`)**: `訓練分佈評語`, `跑姿佐證評語`, `HRV佐證評語`, `睡眠負荷關聯評語`, `恢復日評語`, `睡眠負債評語`, `恢復面評語`
- **Number**: `週總負荷`, `週平均日負荷`, `Monotony`, `Strain`, `本週訓練次數`, `本週PR次數`, `Easy佔比`, `Moderate佔比`, `Hard佔比`, `未分類佔比`, `Hard後接Easy比例`, `Monotony風險門檻`, `Strain風險門檻`, `垂直比變化`, `步頻變化`, `EF變化`, `垂直振幅變化`, `觸地時間變化`, `步幅長度變化`, `週末CTL`, `週末ATL`, `週末TSB`, `睡眠分析樣本天數`, `高負荷日次夜睡眠平均`, `低負荷日次夜睡眠平均`, `睡眠負荷差異`, `恢復日樣本數`, `訓練日樣本數`, `本週睡眠負債小時`, `本週平均睡眠時數`, `恢復面資料天數`, `本週HRV平均`, `週末HRV相對基準百分比`, `本週靜息心率平均`, `週末靜息心率相對基準`, `本週平均睡眠總分`, `本週深層睡眠平均h`, `本週REM睡眠平均h`, `本週BodyBattery平均`, `本週恢復評分平均`, `本週疲勞高天數`, `本週痠痛高天數`, `本週壓力高天數`

### 8. Daily Training Load (`NOTION_DAILY_DB_ID`)
- **Title**: `日期`
- **Date**: `日期_值`, `更新時間`
- **Select**: `狀態評語`, `疲勞程度`, `肌肉痠痛`, `壓力程度`
- **Text (`rich_text`)**: `睡眠負債評語`
- **Number**: `當日訓練負荷`, `CTL_體能`, `ATL_疲勞`, `TSB_狀態`, `當日睡眠負債小時`, `近7日平均睡眠時數`, `當日HRV`, `HRV_7日均`, `HRV_28日均`, `HRV相對基準百分比`, `靜息心率`, `靜息心率相對基準`, `睡眠總分`, `睡眠時數`, `BodyBattery`, `恢復評分`

### 9. PR Events (`NOTION_PR_EVENTS_DB_ID`)
- **Title**: `PR日期`
- **Date**: `日期`
- **Text (`rich_text`)**: `活動名稱`, `相對基準變化`
- **Number**: `PR前訓練頻率`, `PR前平均日負荷`, `PR前Monotony`, `全期基準Monotony`
