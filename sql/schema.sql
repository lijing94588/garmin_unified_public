-- =============================================================================
-- garmin_unified — Consolidated Cloudflare D1 Schema (11 Tables)
-- =============================================================================
-- Execute once against your D1 database:
--   npx wrangler d1 execute <YOUR_D1_DB_NAME> --remote --file=sql/schema.sql
--
-- Note on column naming:
--   - Tables in Section 1 (7 tables) use English column names.
--   - Tables in Section 2 (4 tables: weekly_resilience_metrics,
--     daily_training_load, daily_recovery_metrics, pr_events) currently use
--     Traditional Chinese column names for backward compatibility with existing
--     downstream integrations. Future versions are planned to migrate these
--     to English snake_case.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Core Garmin Sync Tables
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS credentials (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS sleep (
    date TEXT PRIMARY KEY,
    total_sleep_minutes REAL,
    light_sleep_minutes REAL,
    deep_sleep_minutes REAL,
    rem_sleep_minutes REAL,
    awake_minutes REAL,
    resting_hr INTEGER,
    avg_spo2 REAL,
    lowest_spo2 REAL,
    highest_spo2 REAL,
    overnight_hrv REAL,
    hrv_status TEXT,
    avg_respiration REAL,
    lowest_respiration REAL,
    highest_respiration REAL,
    avg_sleep_stress REAL,
    body_battery_change INTEGER,
    sleep_feedback TEXT,
    sleep_personalized_insight TEXT,
    sleep_score INTEGER,
    sleep_score_qualifier TEXT,
    skin_temp_deviation_c REAL,
    skin_temp_data_exists INTEGER,
    skin_temp_calibration_days INTEGER,
    synced_at TEXT
);

CREATE TABLE IF NOT EXISTS activities (
    activity_id INTEGER PRIMARY KEY,
    date TEXT,
    started_at_local TEXT,
    activity_type TEXT,
    activity_subtype TEXT,
    activity_name TEXT,
    category TEXT,
    distance_km REAL,
    duration_min REAL,
    calories REAL,
    avg_pace TEXT,
    avg_power REAL,
    max_power REAL,
    training_effect TEXT,
    aerobic REAL,
    aerobic_effect TEXT,
    anaerobic REAL,
    anaerobic_effect TEXT,
    is_pr INTEGER,
    is_favorite INTEGER,
    avg_hr REAL,
    max_hr REAL,
    training_load REAL,
    moderate_intensity_min REAL,
    vigorous_intensity_min REAL,
    body_battery_change REAL,
    lap_count REAL,
    moving_duration_sec REAL,
    cadence REAL,
    max_cadence REAL,
    steps REAL,
    vertical_oscillation REAL,
    ground_contact_time REAL,
    stride_length REAL,
    vertical_ratio REAL,
    elevation_gain REAL,
    elevation_loss REAL,
    max_elevation REAL,
    min_elevation REAL,
    location_name TEXT,
    lap_data_json TEXT,
    synced_at TEXT
);

CREATE TABLE IF NOT EXISTS personal_records (
    type_id INTEGER,
    date TEXT,
    activity_type TEXT,
    record_name TEXT,
    value TEXT,
    pace TEXT,
    is_pr INTEGER,
    synced_at TEXT,
    PRIMARY KEY (type_id, date)
);

CREATE TABLE IF NOT EXISTS daily_steps (
    date TEXT PRIMARY KEY,
    total_steps INTEGER,
    step_goal INTEGER,
    total_distance_km REAL,
    floors_up INTEGER,
    floors_down INTEGER,
    floors_goal INTEGER,
    moderate_intensity_min INTEGER,
    vigorous_intensity_min INTEGER,
    intensity_goal INTEGER,
    synced_at TEXT
);

CREATE TABLE IF NOT EXISTS health_metrics (
    date TEXT PRIMARY KEY,
    vo2max REAL,
    hrv_avg REAL,
    hrv_status TEXT,
    weight_kg REAL,
    bmi REAL,
    endurance_score REAL,
    race_5k TEXT,
    race_10k TEXT,
    race_half_marathon TEXT,
    race_marathon TEXT,
    lactate_threshold_hr INTEGER,
    lactate_threshold_pace TEXT,
    hrv_avg_7d REAL,
    synced_at TEXT
);

CREATE TABLE IF NOT EXISTS wellness (
    date TEXT PRIMARY KEY,
    resting_hr INTEGER,
    hrv REAL,
    sleep_minutes INTEGER,
    sleep_score INTEGER,
    recovery_score INTEGER,
    body_battery INTEGER,
    stress_level TEXT,
    data_source TEXT,
    data_quality TEXT,
    data_hash TEXT,
    advice_status TEXT,
    subjective_note TEXT,
    synced_at TEXT
);

-- -----------------------------------------------------------------------------
-- 2. Mental Resilience & Daily Recovery Tables
--    NOTE: Column names below are intentionally Traditional Chinese for
--    compatibility with existing Notion schemas and downstream consumers.
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS weekly_resilience_metrics (
    "週結束日期" TEXT PRIMARY KEY,
    "日期" TEXT,
    "週總負荷" REAL,
    "週平均日負荷" REAL,
    "Monotony" REAL,
    "Strain" REAL,
    "風險評語" TEXT,
    "本週訓練次數" INTEGER,
    "本週PR次數" INTEGER,
    "Easy佔比" REAL,
    "Moderate佔比" REAL,
    "Hard佔比" REAL,
    "Hard後接Easy比例" REAL,
    "Monotony風險門檻" REAL,
    "Strain風險門檻" REAL,
    "未分類佔比" REAL,
    "垂直比變化" REAL,
    "步頻變化" REAL,
    "EF變化" REAL,
    "垂直振幅變化" REAL,
    "觸地時間變化" REAL,
    "步幅長度變化" REAL,
    "垂直比評語" TEXT,
    "步頻評語" TEXT,
    "EF評語" TEXT,
    "週末CTL" REAL,
    "週末ATL" REAL,
    "週末TSB" REAL,
    "週末TSB狀態評語" TEXT,
    "訓練分佈評語" TEXT,
    "跑姿佐證評語" TEXT,
    "HRV佐證評語" TEXT,
    "跑步平均心率" REAL,
    "跑步平均配速" REAL,
    "跑步距離" REAL,
    "跑步時間" REAL,
    "跑步心率解耦平均" REAL,
    "跑步HR漂移平均" REAL,
    "跑步MRS平均" REAL,
    "跑步心率效率斜率" REAL,
    "跑步恢復負擔變化" REAL,
    "跑步恢復負擔比" REAL,
    "跑步訓練頻率CV" REAL,
    "跑步訓練次數" INTEGER,
    "睡眠分析樣本天數" INTEGER,
    "高負荷日次夜睡眠平均" REAL,
    "低負荷日次夜睡眠平均" REAL,
    "睡眠負荷差異" REAL,
    "睡眠負荷關聯評語" TEXT,
    "恢復日樣本數" INTEGER,
    "訓練日樣本數" INTEGER,
    "恢復日評語" TEXT,
    "本週睡眠負債小時" REAL,
    "本週平均睡眠時數" REAL,
    "睡眠負債評語" TEXT,
    "恢復面資料天數" REAL,
    "本週HRV平均" REAL,
    "週末HRV相對基準百分比" REAL,
    "本週靜息心率平均" REAL,
    "週末靜息心率相對基準" REAL,
    "本週平均睡眠總分" REAL,
    "本週深層睡眠平均h" REAL,
    "本週REM睡眠平均h" REAL,
    "本週BodyBattery平均" REAL,
    "本週恢復評分平均" REAL,
    "本週疲勞高天數" REAL,
    "本週痠痛高天數" REAL,
    "本週壓力高天數" REAL,
    "恢復面評語" TEXT,
    "更新時間" TEXT
);

CREATE TABLE IF NOT EXISTS daily_training_load (
    "日期" TEXT PRIMARY KEY,
    "當日訓練負荷" REAL,
    "CTL_體能" REAL,
    "ATL_疲勞" REAL,
    "TSB_狀態" REAL,
    "狀態評語" TEXT,
    "當日睡眠負債小時" REAL,
    "近7日平均睡眠時數" REAL,
    "睡眠負債評語" TEXT,
    "當日HRV" REAL,
    "HRV_7日均" REAL,
    "HRV_28日均" REAL,
    "HRV相對基準百分比" REAL,
    "靜息心率" REAL,
    "靜息心率相對基準" REAL,
    "睡眠總分" REAL,
    "睡眠時數" REAL,
    "BodyBattery" REAL,
    "恢復評分" REAL,
    "疲勞程度" TEXT,
    "肌肉痠痛" TEXT,
    "壓力程度" TEXT,
    "更新時間" TEXT
);

CREATE TABLE IF NOT EXISTS daily_recovery_metrics (
    "日期" TEXT PRIMARY KEY,
    "HRV主值" REAL,
    "HRV_7日均" REAL,
    "HRV_28日均" REAL,
    "HRV相對基準百分比" REAL,
    "夜間HRV" REAL,
    "Wellness_HRV" REAL,
    "HRV日均" REAL,
    "HRV七日平均" REAL,
    "HRV狀態" TEXT,
    "靜息心率" REAL,
    "靜息心率_7日均" REAL,
    "靜息心率相對基準" REAL,
    "睡眠總分" REAL,
    "睡眠時數" REAL,
    "睡眠時數_7日均" REAL,
    "深層睡眠h" REAL,
    "REM睡眠h" REAL,
    "淺層睡眠h" REAL,
    "清醒時數h" REAL,
    "平均血氧" REAL,
    "最低血氧" REAL,
    "平均呼吸速率" REAL,
    "平均睡眠壓力" REAL,
    "皮膚溫度差異" REAL,
    "BodyBattery" REAL,
    "BodyBattery恢復量" REAL,
    "恢復評分" REAL,
    "睡眠評分" REAL,
    "壓力分數" REAL,
    "壓力程度" TEXT,
    "疲勞程度" TEXT,
    "肌肉痠痛" TEXT,
    "今日建議狀態" TEXT,
    "Vo2max" REAL,
    "EnduranceScore" REAL,
    "體重kg" REAL,
    "乳酸閾值心率" REAL,
    "更新時間" TEXT
);

CREATE TABLE IF NOT EXISTS pr_events (
    "PR日期" TEXT PRIMARY KEY,
    "活動名稱" TEXT,
    "PR前訓練頻率" REAL,
    "PR前平均日負荷" REAL,
    "PR前Monotony" REAL,
    "全期基準Monotony" REAL,
    "相對基準變化" TEXT
);
