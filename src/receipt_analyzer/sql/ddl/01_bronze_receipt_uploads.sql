-- Bronze: one row per uploaded file. Append-only, never updated.
CREATE TABLE IF NOT EXISTS bronze_receipt_uploads (
  receipt_id STRING NOT NULL COMMENT 'UUID of the receipt (primary key)',
  file_uri STRING NOT NULL COMMENT 'Location of the original file (local path or /Volumes/...)',
  file_name STRING NOT NULL COMMENT 'File name as uploaded',
  content_type STRING NOT NULL COMMENT 'MIME type: image/png, image/jpeg, image/webp, application/pdf',
  file_sha256 STRING NOT NULL COMMENT 'SHA-256 of the file bytes, used for duplicate detection',
  file_size_bytes BIGINT NOT NULL,
  submitted_by STRING COMMENT 'User or system that submitted the receipt',
  policy_id STRING COMMENT 'Requested policy; NULL means auto-match',
  processing_mode STRING NOT NULL COMMENT 'sync (direct response) or async',
  source STRING NOT NULL COMMENT 'Channel: streamlit, api, cli, volume',
  uploaded_at TIMESTAMP NOT NULL
) COMMENT 'Raw receipt uploads (bronze)'
