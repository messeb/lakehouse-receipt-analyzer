-- Output port `kpis`: daily volume, automation rate, payout and latency (Data QoS service levels).
SELECT
  upload_date,
  count(*) AS receipts,
  count_if(status = 'in_progress') AS in_progress,
  count_if(status = 'auto_validated') AS auto_validated,
  count_if(status = 'manual_validation_needed') AS manual_validation_needed,
  count_if(status = 'manual_validated') AS manual_validated,
  count_if(status = 'auto_rejected') AS auto_rejected,
  count_if(status = 'manual_rejected') AS manual_rejected,
  round(
    count_if(decision_source = 'rules' AND status IN ('auto_validated', 'auto_rejected'))
      / nullif(count_if(status <> 'in_progress'), 0),
    4
  ) AS automation_rate,
  sum(payable_amount) AS payable_amount,
  sum(claimed_amount) AS claimed_amount,
  percentile_approx(seconds_to_first_decision, 0.5) AS p50_seconds_to_decision,
  percentile_approx(seconds_to_first_decision, 0.95) AS p95_seconds_to_decision
FROM gold_receipts
GROUP BY upload_date
