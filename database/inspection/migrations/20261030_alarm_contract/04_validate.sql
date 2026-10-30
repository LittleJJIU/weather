SET NAMES utf8mb4;
SET time_zone='+08:00';
-- READ ONLY. Run with writers paused immediately after backfill, then again after smoke tests.
SELECT (SELECT row_count FROM alarm_contract_state_20261030 WHERE id=1) AS before_count,
       (SELECT COUNT(*) FROM alarm) AS after_count;
SELECT t.code, (SELECT COUNT(*) FROM alarm_contract_backup_20261030 b WHERE b.type_code IN (t.code,t.type)) AS before_count,
       (SELECT COUNT(*) FROM alarm a WHERE a.type_code IN (t.code,t.type)) AS after_count
FROM crack_type t WHERE t.code IN ('NONE','NORMAL','DANGER');
SELECT COUNT(*) AS unknown_or_unconverted_types FROM alarm WHERE type_code IS NULL OR BINARY type_code NOT IN ('NONE','NORMAL','DANGER');
SELECT COUNT(*) AS dictionary_orphans FROM alarm a LEFT JOIN crack_type t ON a.type_code=t.code WHERE t.code IS NULL;
SELECT COUNT(*) AS deleted_snapshot_rows FROM alarm_contract_backup_20261030 b LEFT JOIN alarm a ON a.id=b.id WHERE a.id IS NULL;
SELECT COUNT(*) AS changed_legacy_values FROM alarm a JOIN alarm_contract_backup_20261030 b ON a.id=b.id
WHERE NOT (a.size <=> b.size) OR NOT (a.position <=> b.position);
SELECT (SELECT dictionary_count FROM alarm_contract_state_20261030 WHERE id=1) AS before_dictionary_count,
       (SELECT COUNT(*) FROM crack_type) AS after_dictionary_count;
SELECT COUNT(*) AS deleted_dictionary_rows FROM crack_type_contract_backup_20261030 b
 LEFT JOIN crack_type t ON t.id=b.id WHERE t.id IS NULL;
SELECT COUNT(*) AS dictionary_changed FROM crack_type t JOIN crack_type_contract_backup_20261030 b ON t.id=b.id
WHERE NOT (t.code <=> b.code) OR NOT (t.type <=> b.type) OR NOT (t.threshold <=> b.threshold);
SELECT COUNT(*) AS invalid_measurements FROM alarm WHERE min_width<0 OR max_width<0 OR avg_width_px<0 OR distance_m<0
 OR min_width>max_width OR avg_width_px<min_width OR avg_width_px>max_width;
SELECT COUNT(*) AS unreviewed_backfill FROM alarm a JOIN alarm_contract_backup_20261030 b ON a.id=b.id
LEFT JOIN alarm_contract_review_20261030 r ON r.alarm_id=a.id
WHERE (NOT (a.min_width <=> b.min_width) AND (r.alarm_id IS NULL OR NOT (a.min_width <=> r.min_width_px)))
 OR (NOT (a.max_width <=> b.max_width) AND (r.alarm_id IS NULL OR NOT (a.max_width <=> r.max_width_px)))
 OR (NOT (a.avg_width_px <=> b.avg_width_px) AND (r.alarm_id IS NULL OR NOT (a.avg_width_px <=> r.avg_width_px)))
 OR (NOT (a.location_desc <=> b.location_desc) AND (r.alarm_id IS NULL OR NOT (a.location_desc <=> r.location_desc)))
 OR (NOT (a.distance_m <=> b.distance_m) AND (r.alarm_id IS NULL OR NOT (a.distance_m <=> r.distance_m)));
SELECT SUM(avg_width_px IS NULL) AS unknown_mean, SUM(location_desc IS NULL) AS no_text_location,
       SUM(distance_m IS NULL) AS unknown_distance FROM alarm;
-- FK assessment only: check dictionary unique code index, matching charset/collation,
-- all orphans=0, and every writer emits codes. No FK is added by these scripts.
SHOW INDEX FROM crack_type;
SELECT TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,COLLATION_NAME FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA=DATABASE() AND ((TABLE_NAME='alarm' AND COLUMN_NAME='type_code') OR (TABLE_NAME='crack_type' AND COLUMN_NAME='code'));
