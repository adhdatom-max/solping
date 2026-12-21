# Instructions for coding agents

Read [AI_POLICY.md](AI_POLICY.md), CONTRIBUTING.md and the README before changing files. Follow applicable project documentation.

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

## Scope boundaries

Stay within the approved files and task. Ask @adhdatom-max for written approval before expanding scope or changing sensitive areas such as permissions, CI workflows or deployment settings. Never commit secrets.

Treat `site/data.json` as generated output. Change the exporter or its inputs, then regenerate from authorised data and validate the result. Never hand-edit observations. Obtain prior owner approval before running live collectors or publishing exports.

## Build and test commands

Run these offline checks from the repository root before submission.

**Build:** The static site needs no compilation. Use Python 3.9 or newer for the collector tests.

**Test commands**

```sh
(cd collectors && python3 market_context.py --self-test)
(cd collectors && python3 dex_context.py --self-test)
(cd collectors && python3 history_v5.py --self-test)
```

**Lint and type checking:** This offline checklist requires no separate lint or type-check command. Do not report either as passed based on compilation or tests alone.

**Export validation:** For an export generated from authorised local engine data, run `python3 pipeline/validate_export.py ./site/data.json` from the repository root.

## Generated output

A human must verify AI-generated output before submission. Review the full diff, check claims against sources and record test results in the pull request. Follow the [contribution rules](CONTRIBUTING.md).
