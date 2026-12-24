# Foundry 2.16.0 — release note, 2026-12-23

**Source candidate, PLP-436.** Both manifests declare `2.16.0`: [Claude Code](../.claude-plugin/plugin.json) and [Codex](../.codex-plugin/plugin.json). See the [migration guide](migration-2.16.0.md). Preparation does not establish a tag, GitHub Release, host installation or loaded-version evidence.

## Scope

- **PLP-413:** [targeted command wake](devhub-command-worker.md#réveiller-une-seule-commande-après-recette), including the exact command and approval receipt conditions for `--resume-command`, and the [opt-in nominative DevHub recipe capability](devhub-command-worker.md#recette-devhub-nominative-opt-in) (not enabled by this release).
- **PLP-414:** [proposal-only Codex fixture qualification](qualification/plp-414-codex-campaign.md). This is an offline classifier, not an activated executor or a live host qualification.
- **PLP-415:** [native delivery evidence evaluator](delivery-contract.md#native-delivery-evidence-evaluator), including its limits on collection, persistence and tracker state. It is not a deployment mechanism.
- **PLP-435:** [technical reviewer rearm](model-routing.md#technical-reviewer-rearm-after-a-deterministic-escalation-plp-435) and [optional exact paired QA observation](review-packet.md#optional-exact-paired-qa-observation-plp-435), with their authority boundaries. The rearm does not itself constitute approval to merge or activate a provider.

- **PLP-440:** [explicit Claude 5.6 pins](model-routing.md#claude-sonnet-56-and-opus-56-explicit-pins-plp-440) and [bounded native compatibility smoke](qualification/plp-440-native-smoke.md). The two observed coordinates are Opus 5.6/high readonly and Sonnet 5.6/medium worker on Claude Code 2.1.353. No promotion or default route change.

**Command-worker compatibility:** deploy a compatible DevHub first, with nominative V2 OFF, and verify recipe-mode reads before publishing the new Foundry worker. Unknown mode (including an older DevHub returning HTTP 404) defers execution without fallback. See the [migration guide](migration-2.16.0.md#devhub-compatibility-before-operating-a-2160-command-worker). Publication and activation remain separately authorized.

The [changelog](../CHANGELOG.md) contains the five merged changes. The release PR does not change model routing, project pins or activation settings. Qualification of the remaining host and multi-project integration and any real pilot are outside this release's scope.
