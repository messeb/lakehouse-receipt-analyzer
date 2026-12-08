-- Operational: current workflow state, one row per receipt. Compare-and-set on `version`.
CREATE TABLE IF NOT EXISTS ops_receipt_state (
  receipt_id STRING NOT NULL,
  status STRING NOT NULL COMMENT 'in_progress, auto_validated, manual_validation_needed, manual_validated, auto_rejected, manual_rejected',
  version INT NOT NULL COMMENT 'Increments with every status change (optimistic locking)',
  lease_owner STRING COMMENT 'Worker currently processing the receipt',
  lease_until TIMESTAMP COMMENT 'Processing lease expiry; expired leases are picked up again',
  attempts INT NOT NULL COMMENT 'Number of processing attempts',
  updated_at TIMESTAMP NOT NULL,
  updated_by STRING
) COMMENT 'Current status per receipt (system of record for the workflow)'
