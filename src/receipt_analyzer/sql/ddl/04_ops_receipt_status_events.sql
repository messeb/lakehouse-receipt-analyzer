-- Operational: status history. Append-only; drives the action dispatcher.
CREATE TABLE IF NOT EXISTS ops_receipt_status_events (
  event_id STRING NOT NULL,
  receipt_id STRING NOT NULL,
  version INT NOT NULL,
  from_status STRING,
  to_status STRING NOT NULL,
  actor STRING NOT NULL COMMENT 'system:<component> or the reviewer',
  comment STRING,
  created_at TIMESTAMP NOT NULL
) COMMENT 'Receipt status changes (event log)'
