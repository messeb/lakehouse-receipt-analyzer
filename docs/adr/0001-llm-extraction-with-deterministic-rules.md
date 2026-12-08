# ADR 0001: Vision LLM for extraction, deterministic rules for the decision

* Status: accepted
* Date: 2026-12-08

## Context

Receipts arrive as phone photos, scans and PDFs, from any merchant and in several languages. We must decide
whether a receipt is valid for a purpose (a time range, specific groceries, hotel stays) and how much to pay.
The decision triggers payouts, so it must be explainable, reproducible and auditable.

The options we evaluated:

1. **Classical ML/OCR pipeline:** OCR (Tesseract, Textract or Document Intelligence), then layout parsing,
   then trained classifiers for receipt type and item categories.
2. **Vision LLM with structured outputs**, as in
   [py-openai-receipt-extractor](https://github.com/messeb/py-openai-receipt-extractor): the image goes to the
   model, which returns JSON that conforms to a schema.
3. **Vision LLM end-to-end:** the model also decides whether the receipt is valid.
4. **Databricks AI Functions:** `ai_parse_document` followed by `ai_query` with `responseFormat`, in SQL only.

## Decision

Use a **hybrid** approach:

* A **vision LLM with strict JSON-schema output** extracts the facts (option 2). This works with any
  OpenAI-compatible endpoint, including Databricks Model Serving, so the model is configuration rather
  than code.
* A **versioned, deterministic rules engine** makes the decision from those facts and `config/policies.yaml`.
  The LLM never decides about money.
* A **keyword lexicon** acts as a safety net for item categories. Blocked categories such as alcohol and
  tobacco are enforced even when the model mislabels them.
* **AI Functions** (option 4) ship as an optional batch job (`receipt_ai_functions_batch`) for backfills and
  model comparison. Its output uses the same schema.

## Evidence

* Item categorisation on 134 labelled receipt lines (`samples/item_categories.csv`,
  `receipt-analyzer train-categorizer`, 2-fold CV):

  | approach | accuracy | macro F1 |
  |---|---|---|
  | TF-IDF (char 2–5) + logistic regression | 0.30 | 0.31 |
  | keyword lexicon | 0.985 | 0.99 |

  The lexicon was written against these lines, so its score is optimistic. The point stands, though: with
  23 classes and short, abbreviated German receipt text, a classical model needs thousands of labelled lines
  per domain. A vision LLM reads the whole receipt, including context such as the merchant, the header and
  the line layout, without any training data.
* OCR + classical ML would need separate models for document type, field extraction (dates, totals, stay
  periods) and items, plus OCR tuning for photos. That means more moving parts and more labelled data.
* LLM-only decisions cannot be reproduced exactly, are hard to audit, and do not change when a policy changes.
  Rules can: every decision stores `rules_version`, `prompt_version`, the model and the findings.

## Consequences

* Model quality is measured, not assumed:
  - `receipt-analyzer benchmark` compares any configured extractor with the labelled samples (field accuracy,
    status accuracy, item categories, tokens, latency).
  - Run it before you change the model or the prompt.
* There is a per-receipt LLM cost (images about 1–2k input tokens) and 3–15 s of latency. Async mode hides
  the latency.
* Low confidence, an extraction error or an amount over the limit sends the receipt to a human. Automation
  proposes; humans approve the irreversible.
* If volumes grow and labels accumulate from manual reviews (`ops_receipt_decisions` with `source = 'manual'`),
  a fine-tuned or classical model can replace the lexicon. The `Extractor` protocol and the separate rules
  layer make that a local change.
