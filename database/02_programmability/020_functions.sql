-- Small read-only helpers shared by the procedures.
DELIMITER $$
-- TRUE when the code is an active value of its indicator. New data may only use active values.
CREATE DEFINER='{{DEFINER}}'@'localhost' FUNCTION fn_indicator_ok(p_name VARCHAR(30), p_value TEXT)
RETURNS BOOLEAN READS SQL DATA SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
RETURN p_value IS NOT NULL AND EXISTS(
  SELECT 1 FROM IndicatorValue WHERE IndicatorName=p_name AND IndicatorValue=p_value AND IsActive=1);
END$$

-- TRUE when an indicator domain has any values, for example REGION_US.
CREATE DEFINER='{{DEFINER}}'@'localhost' FUNCTION fn_indicator_domain_exists(p_name VARCHAR(40))
RETURNS BOOLEAN READS SQL DATA SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
RETURN EXISTS(SELECT 1 FROM IndicatorValue WHERE IndicatorName=p_name AND IsActive=1);
END$$

-- TRUE when the code belongs to a lookup domain served by v_lookup (indicators, roles, statuses).
-- Form validation uses this, so a combo box and its validation always read the same list.
CREATE DEFINER='{{DEFINER}}'@'localhost' FUNCTION fn_lookup_ok(p_name VARCHAR(40), p_value TEXT)
RETURNS BOOLEAN READS SQL DATA SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
RETURN p_value IS NOT NULL AND EXISTS(
  SELECT 1 FROM v_lookup WHERE LookupName=p_name AND Code=p_value AND IsActive=1);
END$$
DELIMITER ;
