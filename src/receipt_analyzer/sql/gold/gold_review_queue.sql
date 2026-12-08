-- Output port `review_queue`: receipts waiting for a human, oldest first.
SELECT
  receipt_id,
  submitted_by,
  policy_id,
  receipt_type,
  retailer_name,
  purchase_date,
  claimed_amount,
  currency,
  confidence,
  findings_json,
  status_updated_at AS waiting_since
FROM gold_receipts
WHERE status = 'manual_validation_needed'
