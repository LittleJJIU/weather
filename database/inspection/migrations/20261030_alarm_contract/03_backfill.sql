SET NAMES utf8mb4;
SET time_zone='+08:00';
-- No automatic inference from media suffixes, size, or numeric position.
-- Review table is intentionally empty by default. Fill it ONLY from verified source evidence.
DELIMITER $$
DROP PROCEDURE IF EXISTS weather_alarm_contract_backfill$$
CREATE PROCEDURE weather_alarm_contract_backfill()
main: BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  IF DATABASE() IS NULL OR NOT (DATABASE() <=> @alarm_target_database)
     OR COALESCE(@alarm_environment,'') NOT IN ('development','test','production')
     OR (@alarm_environment='production' AND COALESCE(@alarm_allow_production,0)<>1)
     OR COALESCE(@alarm_writers_upgraded,0)<>1 OR COALESCE(@alarm_writers_paused,0)<>1
     OR COALESCE(@alarm_backup_confirmed,0)<>1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Explicit target, backup and upgraded/paused writers required';
  END IF;
  IF (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm'
      AND COLUMN_NAME IN ('size','position'))<>2 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Legacy columns already retired: use 06_verify_without_legacy_columns, not old backfill/rollback';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM alarm_contract_state_20261030 WHERE id=1 AND backup_ref=@alarm_backup_ref) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Registered snapshot does not match the confirmed backup';
  END IF;
  IF (SELECT COUNT(*) FROM crack_type)<>(SELECT dictionary_count FROM alarm_contract_state_20261030 WHERE id=1)
     OR EXISTS (SELECT 1 FROM crack_type t LEFT JOIN crack_type_contract_backup_20261030 b ON t.id=b.id
       WHERE b.id IS NULL OR NOT (BINARY t.code <=> BINARY b.code) OR NOT (BINARY t.type <=> BINARY b.type)
          OR NOT (t.threshold <=> b.threshold)) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dictionary changed since snapshot; preserve mappings and thresholds for review';
  END IF;
  IF (SELECT COUNT(*) FROM crack_type WHERE (BINARY code='NONE' AND type='无裂缝') OR
        (BINARY code='NORMAL' AND type='普通裂缝') OR (BINARY code='DANGER' AND type='危险裂缝'))<>3
     OR (SELECT COUNT(DISTINCT BINARY code) FROM crack_type WHERE code IN ('NONE','NORMAL','DANGER'))<>3 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Dictionary mapping must be reviewed before conversion';
  END IF;
  IF EXISTS (SELECT 1 FROM alarm WHERE type_code IS NULL OR BINARY type_code NOT IN
        ('NONE','NORMAL','DANGER','无裂缝','普通裂缝','危险裂缝')) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Unknown alarm type: stop and report; never coerce it to NONE';
  END IF;
  IF (SELECT backfilled FROM alarm_contract_state_20261030 WHERE id=1) THEN
    SELECT 'Already applied; run validation, do not replace the snapshot' AS status;
    LEAVE main;
  END IF;
  IF (SELECT COUNT(*) FROM alarm)<>(SELECT row_count FROM alarm_contract_state_20261030 WHERE id=1)
     OR EXISTS (SELECT 1 FROM alarm a LEFT JOIN alarm_contract_backup_20261030 b ON b.id=a.id
       WHERE b.id IS NULL OR NOT (a.type_code <=> b.type_code) OR NOT (a.size <=> b.size)
         OR NOT (a.position <=> b.position) OR NOT (a.avg_width_px <=> b.avg_width_px)
         OR NOT (a.min_width <=> b.min_width) OR NOT (a.max_width <=> b.max_width)
         OR NOT (a.location_desc <=> b.location_desc) OR NOT (a.distance_m <=> b.distance_m)) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Rows changed since snapshot; pause writers and inspect rather than overwrite';
  END IF;
  IF EXISTS (SELECT 1 FROM alarm_contract_review_20261030 r LEFT JOIN alarm a ON a.id=r.alarm_id
      WHERE a.id IS NULL OR NOT (r.expected_size <=> a.size) OR NOT (r.expected_position <=> a.position)
       OR TRIM(r.reviewed_by)='' OR TRIM(r.evidence)='' OR r.min_width_px<0 OR r.max_width_px<0
       OR r.avg_width_px<0 OR r.distance_m<0 OR r.min_width_px>r.max_width_px
       OR r.avg_width_px<r.min_width_px OR r.avg_width_px>r.max_width_px
       OR (a.avg_width_px IS NOT NULL AND r.avg_width_px IS NOT NULL AND a.avg_width_px<>r.avg_width_px)
       OR (a.min_width IS NOT NULL AND r.min_width_px IS NOT NULL AND a.min_width<>r.min_width_px)
       OR (a.max_width IS NOT NULL AND r.max_width_px IS NOT NULL AND a.max_width<>r.max_width_px)
       OR (a.location_desc IS NOT NULL AND r.location_desc IS NOT NULL AND a.location_desc<>r.location_desc)
       OR (a.distance_m IS NOT NULL AND r.distance_m IS NOT NULL AND a.distance_m<>r.distance_m)) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid/unproven/conflicting review rows; no data updated';
  END IF;
  START TRANSACTION;
  UPDATE alarm a JOIN crack_type t ON a.type_code=t.type AND t.code IN ('NONE','NORMAL','DANGER')
    SET a.type_code=t.code;
  UPDATE alarm a JOIN alarm_contract_review_20261030 r ON a.id=r.alarm_id
    SET a.min_width=COALESCE(a.min_width,r.min_width_px), a.max_width=COALESCE(a.max_width,r.max_width_px),
        a.avg_width_px=COALESCE(a.avg_width_px,r.avg_width_px),
        a.location_desc=COALESCE(a.location_desc,r.location_desc), a.distance_m=COALESCE(a.distance_m,r.distance_m);
  UPDATE alarm_contract_state_20261030 SET backfilled=TRUE WHERE id=1;
  COMMIT;
END$$
CALL weather_alarm_contract_backfill()$$
DROP PROCEDURE weather_alarm_contract_backfill$$
DELIMITER ;
