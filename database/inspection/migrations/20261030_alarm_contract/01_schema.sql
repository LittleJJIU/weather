SET NAMES utf8mb4;
SET time_zone='+08:00';
-- MySQL 8.0. DDL commits independently; external backup required BEFORE this file.
-- Required session variables: @alarm_target_database, @alarm_environment,
-- @alarm_backup_ref, @alarm_backup_confirmed=1. Production additionally requires @alarm_allow_production=1.
DELIMITER $$
DROP PROCEDURE IF EXISTS weather_alarm_contract_schema$$
CREATE PROCEDURE weather_alarm_contract_schema()
BEGIN
  IF DATABASE() IS NULL OR NOT (DATABASE() <=> @alarm_target_database)
     OR COALESCE(@alarm_environment,'') NOT IN ('development','test','production')
     OR (@alarm_environment='production' AND COALESCE(@alarm_allow_production,0)<>1)
     OR COALESCE(@alarm_backup_confirmed,0)<>1 OR COALESCE(@alarm_backup_ref,'')='' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Select explicit target/environment and confirm external backup first';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME='min_width')
     OR NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME='max_width') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Apply the earlier 20261014 width-range migration first';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME='avg_width_px') THEN
    ALTER TABLE alarm ADD COLUMN avg_width_px DOUBLE NULL COMMENT 'Explicit mean crack width in px; unknown stays NULL';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME='location_desc') THEN
    ALTER TABLE alarm ADD COLUMN location_desc VARCHAR(128) NULL COMMENT 'Explicit text location';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm' AND COLUMN_NAME='distance_m') THEN
    ALTER TABLE alarm ADD COLUMN distance_m DOUBLE NULL COMMENT 'Explicit distance from patrol start in metres';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='alarm'
      AND ((COLUMN_NAME IN ('avg_width_px','distance_m') AND (DATA_TYPE<>'double' OR IS_NULLABLE<>'YES'))
        OR (COLUMN_NAME='location_desc' AND (DATA_TYPE<>'varchar' OR CHARACTER_MAXIMUM_LENGTH<>128 OR IS_NULLABLE<>'YES')))) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Existing new columns have incompatible definitions; inspect manually';
  END IF;
END$$
CALL weather_alarm_contract_schema()$$
DROP PROCEDURE weather_alarm_contract_schema$$
DELIMITER ;
