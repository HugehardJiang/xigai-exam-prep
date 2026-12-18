-- MySQL schema for XiGai Exam Prep Psychometric Telemetry System
-- Compatible with MySQL 5.7+ and 8.0+ (utf8mb4 / InnoDB)

CREATE TABLE IF NOT EXISTS telemetry_question_stats (
    question_id VARCHAR(64) NOT NULL PRIMARY KEY,
    q_type VARCHAR(16) NOT NULL,
    n_raw INT UNSIGNED NOT NULL DEFAULT 0,
    n_eff DOUBLE NOT NULL DEFAULT 0,
    correct_eff DOUBLE NOT NULL DEFAULT 0,
    rt_sum_ms DOUBLE NOT NULL DEFAULT 0,
    rt_count INT UNSIGNED NOT NULL DEFAULT 0,
    elo_b DOUBLE NOT NULL DEFAULT 0,
    opt_counts_json TEXT NOT NULL,
    wrong_counts_json TEXT NOT NULL,
    missed_counts_json TEXT NOT NULL,
    rt_buckets_json TEXT NOT NULL,
    quality_json TEXT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS telemetry_rejection_stats (
    reason VARCHAR(32) NOT NULL PRIMARY KEY,
    total_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
