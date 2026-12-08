-- One row per receipt: the latest extraction, parsed and typed, joined with its upload.
SELECT
  e.receipt_id,
  e.extraction_id,
  e.extractor,
  e.model,
  e.prompt_version,
  get_json_object(e.payload_json, '$.result') AS extraction_result,
  get_json_object(e.payload_json, '$.receipt_type') AS receipt_type,
  get_json_object(e.payload_json, '$.retailer.name') AS retailer_name,
  get_json_object(e.payload_json, '$.retailer.zip_code') AS retailer_zip_code,
  get_json_object(e.payload_json, '$.retailer.city') AS retailer_city,
  upper(get_json_object(e.payload_json, '$.retailer.country')) AS retailer_country,
  try_cast(get_json_object(e.payload_json, '$.purchase_date') AS DATE) AS purchase_date,
  try_cast(get_json_object(e.payload_json, '$.stay_start') AS DATE) AS stay_start,
  try_cast(get_json_object(e.payload_json, '$.stay_end') AS DATE) AS stay_end,
  datediff(
    try_cast(get_json_object(e.payload_json, '$.stay_end') AS DATE),
    try_cast(get_json_object(e.payload_json, '$.stay_start') AS DATE)
  ) AS nights,
  upper(get_json_object(e.payload_json, '$.currency')) AS currency,
  CAST(get_json_object(e.payload_json, '$.total_amount') AS DECIMAL(12, 2)) AS total_amount,
  CAST(get_json_object(e.payload_json, '$.confidence') AS DOUBLE) AS confidence,
  e.error IS NOT NULL AS has_extraction_error,
  e.input_tokens,
  e.output_tokens,
  e.latency_ms,
  e.extracted_at,
  u.file_name,
  u.content_type,
  u.file_sha256,
  u.submitted_by,
  u.policy_id AS requested_policy_id,
  u.processing_mode,
  u.source,
  u.uploaded_at
FROM bronze_receipt_extractions e
JOIN bronze_receipt_uploads u ON u.receipt_id = e.receipt_id
QUALIFY row_number() OVER (PARTITION BY e.receipt_id ORDER BY e.extracted_at DESC) = 1
