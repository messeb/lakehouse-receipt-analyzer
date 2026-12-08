-- Per policy: volume, outcome mix and money.
SELECT
  coalesce(policy_id, '(none)') AS policy_id,
  count(*) AS receipts,
  count_if(decision_outcome = 'auto_validated') AS auto_validated,
  count_if(decision_outcome = 'manual_validation_needed') AS sent_to_review,
  count_if(decision_outcome = 'auto_rejected') AS auto_rejected,
  count_if(status = 'manual_validated') AS manual_validated,
  count_if(status = 'manual_rejected') AS manual_rejected,
  sum(claimed_amount) AS claimed_amount,
  sum(payable_amount) AS payable_amount,
  avg(confidence) AS avg_confidence
FROM gold_receipts
GROUP BY coalesce(policy_id, '(none)')
