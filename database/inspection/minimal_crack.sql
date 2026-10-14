SET NAMES utf8mb4;

CREATE DATABASE IF NOT EXISTS crack
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE crack;

CREATE TABLE IF NOT EXISTS alarm (
  id INT NOT NULL AUTO_INCREMENT,
  type_code VARCHAR(32) NOT NULL,
  size DOUBLE NULL,
  min_width DOUBLE NULL,
  max_width DOUBLE NULL,
  pic_src VARCHAR(255) NULL,
  position VARCHAR(64) NULL,
  handle TINYINT NOT NULL DEFAULT 0 COMMENT '0=待处理, 1=误报, 2=已处理',
  create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_alarm_type_code (type_code),
  KEY idx_alarm_handle (handle),
  KEY idx_alarm_create_time (create_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS crack_type (
  id INT NOT NULL AUTO_INCREMENT,
  type VARCHAR(32) NOT NULL,
  threshold DOUBLE NULL,
  code VARCHAR(32) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_crack_type_type (type),
  UNIQUE KEY uk_crack_type_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sys_user (
  id BIGINT NOT NULL AUTO_INCREMENT,
  username VARCHAR(64) NOT NULL,
  password VARCHAR(255) NOT NULL,
  grade INT NOT NULL DEFAULT 0,
  status INT NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sys_user_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

DELETE FROM crack_type
WHERE type IS NULL OR type = '' OR code IN ('NONE', 'NORMAL', 'DANGER');

INSERT INTO crack_type (type, threshold, code) VALUES
  ('无裂缝', 0, 'NONE'),
  ('普通裂缝', 1, 'NORMAL'),
  ('危险裂缝', 20, 'DANGER')
ON DUPLICATE KEY UPDATE
  type = VALUES(type),
  threshold = VALUES(threshold);
