-- Latest decision per receipt (rules engine or manual review).
SELECT
  receipt_id,
  decision_id,
  extraction_id,
  source AS decision_source,
  policy_id,
  outcome,
  claimed_amount,
  eligible_amount,
  currency,
  findings_json,
  evaluations_json,
  rules_version,
  decided_by,
  decided_at
FROM ops_receipt_decisions
QUALIFY row_number() OVER (PARTITION BY receipt_id ORDER BY decided_at DESC) = 1
