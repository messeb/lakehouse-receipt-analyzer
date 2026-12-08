-- Operational: outbox of status-driven actions (payout, notifications). One row per event and action.
CREATE TABLE IF NOT EXISTS ops_action_runs (
  action_run_id STRING NOT NULL,
  event_id STRING NOT NULL,
  receipt_id STRING NOT NULL,
  action_name STRING NOT NULL,
  status STRING NOT NULL COMMENT 'pending, succeeded, failed (will retry), dead (gave up), skipped',
  attempts INT NOT NULL,
  last_http_status INT,
  last_error STRING,
  response_excerpt STRING,
  next_attempt_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL,
  updated_at TIMESTAMP NOT NULL
) COMMENT 'Action dispatcher runs (idempotency key: event_id + action_name)'
