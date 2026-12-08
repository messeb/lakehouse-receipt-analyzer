-- Bronze: every extractor run, including failures. Append-only.
CREATE TABLE IF NOT EXISTS bronze_receipt_extractions (
  extraction_id STRING NOT NULL,
  receipt_id STRING NOT NULL,
  extractor STRING NOT NULL COMMENT 'fixture, openai or databricks',
  model STRING COMMENT 'Model or serving endpoint name',
  prompt_version STRING,
  payload_json STRING NOT NULL COMMENT 'Validated ReceiptExtraction as JSON (input for silver)',
  raw_response STRING COMMENT 'Unmodified model answer for audits',
  error STRING,
  input_tokens BIGINT,
  output_tokens BIGINT,
  latency_ms BIGINT,
  extracted_at TIMESTAMP NOT NULL
) COMMENT 'Raw extractor results (bronze)'
