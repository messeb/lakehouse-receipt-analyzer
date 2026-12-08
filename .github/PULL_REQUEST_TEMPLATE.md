## What and why

## Data product impact

- [ ] Output port schema changed → contract version bumped in `product/contracts/` (SemVer: breaking = major)
- [ ] Policies changed → `version` in `config/policies.yaml` bumped
- [ ] Rules changed → `RULES_VERSION` in `src/receipt_analyzer/rules.py` bumped
- [ ] Prompt changed → `PROMPT_VERSION` bumped and `make benchmark` run

## Checks

- [ ] `make check` passes
- [ ] No receipts or personal data committed
