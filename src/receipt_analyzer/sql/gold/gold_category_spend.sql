-- Spend per receipt type and item category for payable receipts.
SELECT
  i.receipt_type,
  i.category,
  i.currency,
  count(*) AS items,
  sum(i.total_price) AS amount
FROM silver_receipt_items i
JOIN gold_receipts g ON g.receipt_id = i.receipt_id
WHERE g.is_payable
GROUP BY i.receipt_type, i.category, i.currency
