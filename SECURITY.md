# Security

Report vulnerabilities privately through GitHub's **Report a vulnerability** (Security tab). Do not open a
public issue.

What this product handles:

* **Personal data.** Receipts can show names, addresses, card digits and hotel guests. Local data lives in
  `data/` (gitignored). On Databricks, Unity Catalog grants on the schema and the volume govern access.
* **Secrets.** Action endpoint tokens come from environment variables, or a Databricks secret scope; they are
  never stored in `config/actions.yaml`. LLM keys are read from `OPENAI_API_KEY`, or from the Databricks SDK
  credentials.
* **Prompt injection.** Receipt text is untrusted input to the LLM. The model only extracts into a strict
  JSON schema. Deterministic rules make the payout decision, and amounts above the limit always need a human.
