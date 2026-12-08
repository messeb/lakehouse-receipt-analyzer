-- One row per finding of every automated (rules) decision: why receipts are rejected or reviewed.
SELECT
  d.receipt_id,
  d.decision_id,
  d.policy_id,
  d.outcome,
  pos AS finding_index,
  get_json_object(finding, '$.code') AS code,
  get_json_object(finding, '$.severity') AS severity,
  get_json_object(finding, '$.message') AS message,
  d.decided_at
FROM ops_receipt_decisions d
LATERAL VIEW posexplode(from_json(d.findings_json, 'ARRAY<STRING>')) x AS pos, finding
WHERE d.source = 'rules'
