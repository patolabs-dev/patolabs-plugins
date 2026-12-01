# PLP-394: `gpt-6.2-sol` on Codex, native trials of 2026-12-01

Status: access refused before any model answer; `gpt-6.1-sol` kept on the three tiers.
Nothing is established about `gpt-6.2-sol`. Authority: PLP-ADR-0066 (accepted 2026-12-01).
Contract: [plp-394-native-smoke-v1.json](plp-394-native-smoke-v1.json), committed before the
first launch.

## Result

Codex CLI 0.172.0 (`cli_version` of the session records), one session per slot, in the order of
the contract, no replay.

| Slot | Model and effort in `turn_context` | Exit | Duration | Verdict |
|---|---|---|---|---|
| balanced-implementer | `gpt-6.2-sol`, medium | 1 | 4 s | unavailable, holder kept |
| frontier-reviewer | `gpt-6.2-sol`, high | 1 | 4 s | unavailable, holder kept |
| apex-architect | `gpt-6.2-sol`, max | 1 | 4 s | unavailable, holder kept |

Observed cause, in the JSON stream and on stderr: "Your access token could not be refreshed
because your refresh token was revoked. Please log out and sign in again." Each session wrote
`thread.started`, `turn.started`, `error` and `turn.failed`; the final message is empty. Why the
token was revoked is unknown. `turn_context` states what the client applied to the session, not
what a service executed: no turn completed.

`codex login status` printed "Logged in using ChatGPT" before the launches. It did not show that
the token was revoked: do not use it as proof of access before a trial.

The runner went on to slots 2 and 3 after the refusal of slot 1. The contract does not ask for
that stop. The three slots count as played.

## Access, efforts and version (PLP-394)

- Minimum Codex version for this model: unknown. The 0.171.0 release notes of `openai/codex` say
  that it is added to the catalogues. Local model cache written by a 0.171.0 client: efforts
  `low` to `ultra`.
- Access through a ChatGPT login: unknown; the trials did not reach it.

## Decision

- Maintainer: the three roles of PLP-ADR-0066, one verdict per tier, rule and limits recorded in
  the ADR and in the contract before the launches. Access refusal keeps the holder.
- `DEFAULT_MAPPINGS["codex"]`, effort scopes and the routing documentation are unchanged.
- apex (architect): not promoted, on its own verdict, not from the other two.
- Running the trials again needs a new written decision: PLP-ADR-0066 sets zero replay and ends
  with PLP-394.
