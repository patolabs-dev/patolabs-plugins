# Foundry 2.16.0 — release note, 2026-12-23

**Source candidate, PLP-436.** Both manifests declare `2.16.0`: [Claude Code](../.claude-plugin/plugin.json) and [Codex](../.codex-plugin/plugin.json). See the [migration guide](migration-2.16.0.md). Preparation does not establish a tag, GitHub Release, host installation or loaded-version evidence.

## Scope

- **PLP-413:** [targeted command wake](devhub-command-worker.md#réveiller-une-seule-commande-après-recette), including the exact command and approval receipt conditions for `--resume-command`.
- **PLP-414:** [proposal-only Codex fixture qualification](qualification/plp-414-codex-campaign.md). This is an offline classifier, not an activated executor or a live host qualification.
- **PLP-415:** [native delivery evidence evaluator](delivery-contract.md#native-delivery-evidence-evaluator), including its limits on collection, persistence and tracker state. It is not a deployment mechanism.
- **PLP-435:** [technical reviewer rearm](model-routing.md#technical-reviewer-rearm-after-a-deterministic-escalation-plp-435) and [optional exact paired QA observation](review-packet.md#optional-exact-paired-qa-observation-plp-435), with their authority boundaries. The rearm does not itself constitute approval to merge or activate a provider.

The [changelog](../CHANGELOG.md) contains the four merged changes. The release PR does not change model routing, project pins or activation settings. Qualification of the remaining host and multi-project integration and any real pilot are outside this release's scope.
