SET NAMES utf8mb4;
SET time_zone='+08:00';
-- READ ONLY. Connect explicitly to an intended database; no USE/default production target.
SELECT DATABASE() AS selected_database, VERSION() AS mysql_version;
SELECT type_code, COUNT(*) AS records FROM alarm GROUP BY type_code;
SELECT type, code, threshold FROM crack_type ORDER BY id;
SELECT a.type_code, COUNT(*) AS unknown_records FROM alarm a
WHERE a.type_code IS NULL OR BINARY a.type_code NOT IN ('NONE','NORMAL','DANGER','无裂缝','普通裂缝','危险裂缝')
GROUP BY a.type_code;
SELECT COUNT(*) AS records, SUM(size IS NULL) AS size_unknown,
       SUM(min_width IS NULL) AS min_unknown, SUM(max_width IS NULL) AS max_unknown,
       SUM(LOWER(pic_src) LIKE '%.mp4') AS mp4_paths_not_proof_of_measurement,
       SUM(position IS NULL OR position='') AS position_empty,
       SUM(position REGEXP '^[0-9]+(\\.[0-9]+)?$') AS numeric_position_unit_unproven,
       SUM(size<0 OR min_width<0 OR max_width<0 OR min_width>max_width) AS invalid_widths
FROM alarm;
SELECT id, type_code, size, min_width, max_width, position, pic_src FROM alarm
WHERE position IS NOT NULL AND position<>'' ORDER BY id LIMIT 100;
SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm';
SELECT type_code, COUNT(*) AS records FROM alarm
WHERE create_time >= DATE_SUB(NOW(), INTERVAL 7 DAY) GROUP BY type_code;
-- STOP if unknown types, wrong dictionary mappings/thresholds, or unreviewed anomalies exist.
