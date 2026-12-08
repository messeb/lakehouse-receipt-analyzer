-- Why receipts are rejected or need a human: finding codes per policy (input for rule and prompt tuning).
SELECT
  coalesce(policy_id, '(none)') AS policy_id,
  code,
  severity,
  count(*) AS findings,
  count(DISTINCT receipt_id) AS receipts
FROM silver_decision_findings
GROUP BY coalesce(policy_id, '(none)'), code, severity
