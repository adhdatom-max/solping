# Instructions for coding agents

Read AI_POLICY.md, CONTRIBUTING.md and the README before changing files. Follow applicable project documentation.

- Keep changes scoped and preserve existing behavior unless explicitly requested.
- Inspect existing tests and run relevant checks; report failures and checks not run.
- Never invent results or conceal errors.
- Never access or expose secrets, bypass security, deploy to production or perform destructive operations or transactions without explicit approval.
- Do not change licensing or add dependencies without checking compatibility and explaining the need.
- Describe changes, AI involvement and verification in the pull request. Human review is required before acceptance.

## Project-specific constraints
Distinguish observations, inference and predictions. Prevent look-ahead bias and data leakage; never fabricate market data, outcomes or confidence scores.

## AI governance and scope
Follow the [AI contribution policy](AI_POLICY.md) and its human review, disclosure and validation requirements. Work only on the authorized task and files; ask before expanding scope. Do not submit or merge autonomous changes without human authorization.

## Build and test commands
Python 3.9 or newer; standard library only. No compilation build is required for the static site. From the repository root, run these offline tests:
```sh
cd collectors
python3 market_context.py --self-test
python3 dex_context.py --self-test
python3 history_v5.py --self-test
```
For an export generated from authorized local engine data, run from the repository root:
```sh
python3 pipeline/validate_export.py ./site/data.json
```
Do not run live collectors or publish data without approval. Never fabricate test results.
