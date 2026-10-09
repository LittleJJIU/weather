-- ============================================================
-- Database: metaweb
-- ============================================================
CREATE DATABASE IF NOT EXISTS `metaweb`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE `metaweb`;

-- ------------------------------------------------------------
-- Table: source_videos
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `source_videos` (
  `id`          INT           NOT NULL AUTO_INCREMENT,
  `filename`    VARCHAR(255)  NOT NULL,
  `file_path`   VARCHAR(255)  NOT NULL,
  `upload_time` DATETIME      DEFAULT CURRENT_TIMESTAMP,
  `duration`    FLOAT         DEFAULT NULL,
  PRIMARY KEY (`id`),
  INDEX `idx_filename` (`filename`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------
-- Table: simulation_tasks
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `simulation_tasks` (
  `id`                INT          NOT NULL AUTO_INCREMENT,
  `task_type`         VARCHAR(50)  DEFAULT 'SimToDetect',
  `status`            VARCHAR(50)  DEFAULT 'Pending',
  `created_at`        DATETIME     DEFAULT CURRENT_TIMESTAMP,
  `result_video_path` VARCHAR(255) DEFAULT NULL,
  `meta_data`         JSON         DEFAULT NULL,
  `source_video_id`   INT          DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------
-- Table: events
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `events` (
  `id`            INT          NOT NULL AUTO_INCREMENT,
  `device_id`     VARCHAR(50)  DEFAULT NULL,
  `type`          VARCHAR(20)  NOT NULL COMMENT 'danger, warning, info',
  `title`         VARCHAR(100) NOT NULL,
  `description`   VARCHAR(500) DEFAULT NULL,
  `timestamp`     DATETIME     DEFAULT CURRENT_TIMESTAMP,
  `snapshot_path` VARCHAR(255) DEFAULT NULL,
  `video_path`    VARCHAR(500) DEFAULT NULL,
  `meta_data`     JSON         DEFAULT NULL,
  `status`        VARCHAR(20)  DEFAULT 'pending' COMMENT 'pending, confirmed, ignored',
  PRIMARY KEY (`id`),
  INDEX `idx_timestamp` (`timestamp`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------
-- Table: traffic_stats
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `traffic_stats` (
  `id`               INT          NOT NULL AUTO_INCREMENT,
  `device_id`        VARCHAR(50)  DEFAULT NULL,
  `timestamp`        DATETIME     DEFAULT CURRENT_TIMESTAMP,
  `vehicle_count`    INT          DEFAULT 0,
  `avg_speed`        FLOAT        DEFAULT 0.0,
  `congestion_level` FLOAT        DEFAULT 0.0 COMMENT '0.0 - 1.0',
  PRIMARY KEY (`id`),
  INDEX `idx_ts_timestamp` (`timestamp`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------
-- Table: simulation_records
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `simulation_records` (
  `id`         VARCHAR(64)  NOT NULL,
  `map_type`   VARCHAR(50)  DEFAULT NULL,
  `density`    DOUBLE       DEFAULT NULL,
  `duration`   INT          DEFAULT NULL,
  `video_url`  VARCHAR(255) DEFAULT NULL,
  `thumb_url`  VARCHAR(255) DEFAULT NULL,
  `size_bytes` BIGINT       DEFAULT NULL,
  `status`     VARCHAR(20)  DEFAULT 'success',
  `created_at` DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------
-- Table: users
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `users` (
  `id`              INT          NOT NULL AUTO_INCREMENT,
  `username`        VARCHAR(50)  NOT NULL,
  `hashed_password` VARCHAR(255) NOT NULL,
  `role`            VARCHAR(20)  DEFAULT 'admin',
  `created_at`      DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE INDEX `idx_username` (`username`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
-- ------------------------------------------------------------
-- Table: devices
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `devices` (
  `id`         VARCHAR(50)  NOT NULL,
  `name`       VARCHAR(100) NOT NULL,
  `type`       VARCHAR(20)  NOT NULL COMMENT 'Camera, Radar, Lidar',
  `ip_address` VARCHAR(45)  NOT NULL,
  `location`   VARCHAR(200) DEFAULT NULL,
  `status`     VARCHAR(20)  DEFAULT 'offline' COMMENT 'online, offline, maintenance',
  `video_path` VARCHAR(500) DEFAULT NULL,
  `ai_enabled` TINYINT(1)   DEFAULT 1,
  `model_type` VARCHAR(10)  DEFAULT '2d' COMMENT '2d=夜间检测, 3d=MonoDINO 3D检测',
  `created_at` DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
