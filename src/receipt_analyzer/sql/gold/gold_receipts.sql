-- Output port `receipts`: one row per receipt with its classification, current status and payout amount.
WITH first_decision AS (
  SELECT receipt_id, min(created_at) AS decided_at
  FROM ops_receipt_status_events
  WHERE from_status = 'in_progress'
  GROUP BY receipt_id
)
SELECT
  u.receipt_id,
  u.uploaded_at,
  CAST(u.uploaded_at AS DATE) AS upload_date,
  u.submitted_by,
  u.processing_mode,
  u.source,
  coalesce(d.policy_id, u.policy_id) AS policy_id,
  s.status,
  s.version AS status_version,
  s.updated_at AS status_updated_at,
  s.status IN ('auto_validated', 'manual_validated') AS is_payable,
  s.status IN ('auto_validated', 'manual_validated', 'manual_rejected') AS is_final,
  r.extraction_result,
  r.receipt_type,
  r.retailer_name,
  r.retailer_city,
  r.retailer_country,
  r.purchase_date,
  r.stay_start,
  r.stay_end,
  r.nights,
  r.currency,
  r.total_amount,
  r.confidence,
  r.extractor,
  r.model,
  d.decision_source,
  d.outcome AS decision_outcome,
  d.claimed_amount,
  CASE WHEN s.status IN ('auto_validated', 'manual_validated') THEN d.eligible_amount ELSE CAST(0 AS DECIMAL(12, 2)) END
    AS payable_amount,
  d.findings_json,
  d.rules_version,
  d.decided_at AS last_decided_at,
  timestampdiff(SECOND, u.uploaded_at, f.decided_at) AS seconds_to_first_decision
FROM bronze_receipt_uploads u
JOIN ops_receipt_state s ON s.receipt_id = u.receipt_id
LEFT JOIN silver_receipts r ON r.receipt_id = u.receipt_id
LEFT JOIN silver_receipt_decisions d ON d.receipt_id = u.receipt_id
LEFT JOIN first_decision f ON f.receipt_id = u.receipt_id
