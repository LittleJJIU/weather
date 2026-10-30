SET NAMES utf8mb4;
SET time_zone='+08:00';
-- After additive schema, before backfill: pause ALL alarm/dictionary writers first.
-- External pre-DDL backup remains mandatory; these are additional row snapshots.
DELIMITER $$
DROP PROCEDURE IF EXISTS weather_alarm_contract_backup$$
CREATE PROCEDURE weather_alarm_contract_backup()
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  IF NOT (DATABASE() <=> @alarm_target_database) OR DATABASE() IS NULL
     OR COALESCE(@alarm_environment,'') NOT IN ('development','test','production')
     OR (@alarm_environment='production' AND COALESCE(@alarm_allow_production,0)<>1)
     OR COALESCE(@alarm_backup_confirmed,0)<>1 OR COALESCE(@alarm_backup_ref,'')=''
     OR COALESCE(@alarm_writers_paused,0)<>1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Explicit target, external backup, and paused writers required';
  END IF;
  IF (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm'
      AND COLUMN_NAME IN ('avg_width_px','location_desc','distance_m'))<>3 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Apply and verify the additive schema before creating row snapshots';
  END IF;
  IF (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm'
      AND COLUMN_NAME IN ('size','position'))<>2 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Legacy columns already retired: use 06_verify_without_legacy_columns, not old backfill/rollback';
  END IF;
  CREATE TABLE IF NOT EXISTS alarm_contract_backup_20261030 LIKE alarm;
  CREATE TABLE IF NOT EXISTS crack_type_contract_backup_20261030 LIKE crack_type;
  CREATE TABLE IF NOT EXISTS alarm_contract_state_20261030 (
    id INT PRIMARY KEY, row_count BIGINT NOT NULL, dictionary_count BIGINT NOT NULL,
    backup_ref VARCHAR(255) NOT NULL, backed_up_at DATETIME NOT NULL, backfilled BOOLEAN NOT NULL DEFAULT FALSE
  );
  CREATE TABLE IF NOT EXISTS alarm_contract_review_20261030 (
    alarm_id INT PRIMARY KEY, expected_size DOUBLE NULL, expected_position VARCHAR(64) NULL,
    min_width_px DOUBLE NULL, max_width_px DOUBLE NULL, avg_width_px DOUBLE NULL,
    location_desc VARCHAR(128) NULL, distance_m DOUBLE NULL,
    reviewed_by VARCHAR(128) NOT NULL, evidence VARCHAR(1000) NOT NULL
  );
  IF NOT EXISTS (SELECT 1 FROM alarm_contract_state_20261030 WHERE id=1) THEN
    IF EXISTS (SELECT 1 FROM alarm_contract_backup_20261030) OR EXISTS (SELECT 1 FROM crack_type_contract_backup_20261030) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Partial/unregistered snapshot exists; do not overwrite it';
    END IF;
    START TRANSACTION;
    INSERT INTO alarm_contract_backup_20261030 SELECT * FROM alarm;
    INSERT INTO crack_type_contract_backup_20261030 SELECT * FROM crack_type;
    INSERT INTO alarm_contract_state_20261030
      SELECT 1, (SELECT COUNT(*) FROM alarm), (SELECT COUNT(*) FROM crack_type), @alarm_backup_ref, NOW(), FALSE;
    COMMIT;
  END IF;
END$$
CALL weather_alarm_contract_backup()$$
DROP PROCEDURE weather_alarm_contract_backup$$
DELIMITER ;
