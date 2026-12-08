-- Operational: every automated or manual decision. Append-only; the latest one counts.
CREATE TABLE IF NOT EXISTS ops_receipt_decisions (
  decision_id STRING NOT NULL,
  receipt_id STRING NOT NULL,
  extraction_id STRING COMMENT 'Extraction the decision is based on (NULL for manual decisions)',
  source STRING NOT NULL COMMENT 'rules or manual',
  policy_id STRING,
  outcome STRING NOT NULL COMMENT 'auto_validated, manual_validation_needed, auto_rejected, manual_validated, manual_rejected',
  claimed_amount DECIMAL(12, 2),
  eligible_amount DECIMAL(12, 2) NOT NULL COMMENT 'Amount to pay out if the receipt is validated',
  currency STRING,
  findings_json STRING NOT NULL COMMENT 'JSON array of {code, severity, message}',
  evaluations_json STRING COMMENT 'Per-policy evaluation (which purposes the receipt is valid for)',
  rules_version STRING,
  decided_by STRING NOT NULL,
  decided_at TIMESTAMP NOT NULL
) COMMENT 'Classification decisions (rules engine and manual review)'
