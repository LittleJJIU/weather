-- Read-only verification for the current schema. No DDL, UPDATE, or backfill.
SET NAMES utf8mb4;
SET time_zone='+08:00';
SELECT DATABASE() AS selected_database;
SELECT COLUMN_NAME,COLUMN_TYPE FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' ORDER BY ORDINAL_POSITION;
SELECT COUNT(*) AS retired_columns_should_be_zero FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME IN ('size','position');
SELECT type_code,COUNT(*) AS total FROM alarm GROUP BY type_code;
SELECT type_code,COUNT(*) AS recent_seven_day_total FROM alarm
WHERE create_time BETWEEN DATE_SUB(NOW(),INTERVAL 7 DAY) AND NOW() GROUP BY type_code;
SELECT COUNT(*) AS invalid_measurements FROM alarm
WHERE min_width<0 OR max_width<0 OR avg_width_px<0 OR distance_m<0
 OR min_width>max_width OR avg_width_px<min_width OR avg_width_px>max_width;
SELECT COUNT(*) AS total, SUM(avg_width_px IS NULL) AS unknown_average,
 SUM(location_desc IS NULL AND distance_m IS NULL) AS unknown_location FROM alarm;
