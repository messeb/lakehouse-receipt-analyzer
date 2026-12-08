-- Operational: history of data quality runs (served by the /quality observability endpoint).
CREATE TABLE IF NOT EXISTS ops_data_quality_results (
  run_id STRING NOT NULL,
  check_name STRING NOT NULL,
  dimension STRING NOT NULL COMMENT 'Data QoS dimension: accuracy, completeness, consistency, uniqueness, timeliness, validity',
  severity STRING NOT NULL COMMENT 'error or warn',
  ok BOOLEAN NOT NULL,
  observed STRING,
  run_at TIMESTAMP NOT NULL
) COMMENT 'Data quality check results'
