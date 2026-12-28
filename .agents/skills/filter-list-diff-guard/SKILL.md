---
name: filter-list-diff-guard
description: >-
  Compare old vs new generated ad-block filter lists to catch unintended rule
  drops, duplicates, or overly broad rules. Use when editing filter-profiles.json,
  filter lists, or generator scripts (フィルター差分・重複・過剰ブロック検査).
---

# Filter List Differential Guard

1. Capture the current generated filter output as a baseline before modifying generator scripts or source rules.
2. After changes, run the generator and diff old vs new outputs (line counts, added rules, removed rules, duplicate count).
3. Flag any overly broad wildcard/domain rule or unexpected deletion for explicit human approval before committing.
4. Confirm `gitleaks=0`, zero trailing whitespace, and fresh generator/test `exit code 0` (or report `UNVERIFIED`).

## Verified Pitfalls (Max 10)
- Add only Stage-2-verified lessons (`Symptom -> Root Cause -> Verified Fix & Check`) after human `git diff` approval.
