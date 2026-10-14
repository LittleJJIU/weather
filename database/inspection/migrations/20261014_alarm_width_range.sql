-- Additive and repeatable on MySQL. Select the inspection database before applying.
-- Historical measurements stay NULL; do not infer video extrema from the average.
SET @width_range_sql = (
  SELECT IF(COUNT(*) = 0,
    'ALTER TABLE alarm ADD COLUMN min_width DOUBLE NULL', 'SELECT 1')
  FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'alarm' AND COLUMN_NAME = 'min_width'
);
PREPARE width_range_statement FROM @width_range_sql;
EXECUTE width_range_statement;
DEALLOCATE PREPARE width_range_statement;

SET @width_range_sql = (
  SELECT IF(COUNT(*) = 0,
    'ALTER TABLE alarm ADD COLUMN max_width DOUBLE NULL', 'SELECT 1')
  FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'alarm' AND COLUMN_NAME = 'max_width'
);
PREPARE width_range_statement FROM @width_range_sql;
EXECUTE width_range_statement;
DEALLOCATE PREPARE width_range_statement;
