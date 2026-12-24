# Judge brief

Give this to one judge worker per batch, with `BATCH` and `OUT` filled in. The judge model is `claude-haiku-5-5`: in a pilot it read more carefully than Sonnet on brief-following.

---

You are judging how well AI coding workers did their delegated tasks. Do the work yourself; do not start subagents.

Input: `BATCH`, a JSON array. Each item: `id`, `childModel` (worker model), `effort`, `parentModel` (orchestrator), `brief` (task given to the worker, truncated), `childFinal` (end of the worker's final report), `parentReaction` (what the orchestrator said or did right after receiving the result; may cover several workers at once. When the worker delivered more than once, it starts with `Earlier:` reactions and ends with the `Final:` one; judge from the final one).

Read every item fully, 10 items at a time. Do not skim. For each item decide:

- `role`: implementer | test_writer | reviewer | scout | orchestrator | other
- `outcome`:
  - `accepted`: the orchestrator used the result as is. For a reviewer: it accepted the findings as valid. Finding real bugs is good work.
  - `accepted_with_fixes`: used, but the orchestrator fixed something itself or sent the worker back.
  - `redone_or_rejected`: discarded, redone by someone else, PR closed, or findings dismissed as wrong.
  - `unclear`: only when the reaction gives no verdict on this worker: for example only a quota message, or the result was sent to a review that has not reported yet. Do not take a verdict from what a pending review might find. Example: a reaction of "Investigations are running, I'll report back" or "Sent to review" is `unclear`, not `accepted`, even when the work looks good.
- `brief_following`: followed | partial (went out of scope, broke a stated constraint, or skipped a required step) | skipped (ignored the main ask) | unclear. When the brief tells the worker to stop and ask, or to stop and report a blocker, and it did so, that is `followed`, even though the main ask is unfinished.
- `overclaim`: true only if the evidence shows the worker claimed something untrue (tests pass, done, facts).
- `infra_failure`: true when the run ended or was redone because of quota, a rate limit, a plan allowance, a provider or harness failure, or because the orchestrator moved the work elsewhere before the worker produced anything to judge. These say nothing about the worker's quality. Otherwise false.
- `evidence`: required when outcome is `accepted_with_fixes` or `redone_or_rejected`, brief_following is `partial` or `skipped`, or overclaim is true. A verbatim quote of at most 30 words from this item that proves it. Otherwise `""`.
- `note`: at most 20 words, concrete.

Write one JSON object per line to `OUT` with keys `id, childModel, role, outcome, brief_following, overclaim, infra_failure, evidence, note`. Append as you go. Exactly one line per input item; check the line count and fill any gap. Final reply: counts per outcome and per brief_following.
