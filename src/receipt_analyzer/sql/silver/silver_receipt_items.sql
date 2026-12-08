-- One row per line item of the latest extraction of each receipt.
SELECT
  r.receipt_id,
  r.extraction_id,
  pos AS item_index,
  get_json_object(item, '$.description') AS description,
  get_json_object(item, '$.category') AS category,
  CAST(get_json_object(item, '$.quantity') AS DOUBLE) AS quantity,
  CAST(get_json_object(item, '$.unit_price') AS DECIMAL(12, 2)) AS unit_price,
  CAST(get_json_object(item, '$.total_price') AS DECIMAL(12, 2)) AS total_price,
  r.receipt_type,
  r.currency,
  r.purchase_date
FROM silver_receipts r
JOIN bronze_receipt_extractions e ON e.extraction_id = r.extraction_id
LATERAL VIEW posexplode(from_json(get_json_object(e.payload_json, '$.items'), 'ARRAY<STRING>')) x AS pos, item
