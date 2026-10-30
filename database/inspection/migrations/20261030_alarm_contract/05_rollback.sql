SET NAMES utf8mb4;
SET time_zone='+08:00';
-- DML rollback only. Keep additive columns, compatibility application, and backups.
DELIMITER $$
DROP PROCEDURE IF EXISTS weather_alarm_contract_rollback$$
CREATE PROCEDURE weather_alarm_contract_rollback()
main: BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  IF (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm'
      AND COLUMN_NAME IN ('size','position'))<>2 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Legacy columns already retired: use 06_verify_without_legacy_columns, not old backfill/rollback';
  END IF;
  IF DATABASE() IS NULL OR NOT (DATABASE() <=> @alarm_target_database)
     OR COALESCE(@alarm_environment,'') NOT IN ('development','test','production')
     OR (@alarm_environment='production' AND COALESCE(@alarm_allow_production,0)<>1)
     OR COALESCE(@alarm_rollback_confirmed,0)<>1 OR COALESCE(@alarm_writers_paused,0)<>1
     OR NOT EXISTS (SELECT 1 FROM alarm_contract_state_20261030 WHERE id=1 AND backup_ref=@alarm_backup_ref) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Rollback requires explicit target, matching snapshot, confirmation and paused writers';
  END IF;
  IF NOT (SELECT backfilled FROM alarm_contract_state_20261030 WHERE id=1) THEN
    SELECT 'Already rolled back or not yet applied' AS status;
    LEAVE main;
  END IF;
  IF EXISTS (SELECT 1 FROM alarm_contract_backup_20261030 b LEFT JOIN alarm a ON a.id=b.id
      LEFT JOIN alarm_contract_review_20261030 r ON r.alarm_id=a.id
      LEFT JOIN crack_type_contract_backup_20261030 t ON b.type_code IN (t.code,t.type)
      WHERE a.id IS NULL OR BINARY a.type_code NOT IN (b.type_code,t.code)
       OR NOT (a.size <=> b.size) OR NOT (a.position <=> b.position)
       OR NOT (a.min_width <=> COALESCE(b.min_width,r.min_width_px))
       OR NOT (a.max_width <=> COALESCE(b.max_width,r.max_width_px))
       OR NOT (a.avg_width_px <=> COALESCE(b.avg_width_px,r.avg_width_px))
       OR NOT (a.location_desc <=> COALESCE(b.location_desc,r.location_desc))
       OR NOT (a.distance_m <=> COALESCE(b.distance_m,r.distance_m))) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Migration fields changed after backfill; manual reconciliation needed';
  END IF;
  START TRANSACTION;
  UPDATE alarm a JOIN alarm_contract_backup_20261030 b ON a.id=b.id
    SET a.type_code=b.type_code, a.min_width=b.min_width, a.max_width=b.max_width,
        a.avg_width_px=b.avg_width_px, a.location_desc=b.location_desc, a.distance_m=b.distance_m;
  UPDATE alarm_contract_state_20261030 SET backfilled=FALSE WHERE id=1;
  COMMIT;
END$$
CALL weather_alarm_contract_rollback()$$
DROP PROCEDURE weather_alarm_contract_rollback$$
DELIMITER ;
