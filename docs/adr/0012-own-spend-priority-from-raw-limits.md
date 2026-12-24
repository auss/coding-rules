# Workers are ranked by our own spend priority, calculated from raw limits

quota-axi's `spendPriority` ranked the candidates (ADR 0009), but it exists only for providers quota-axi can read, it counts 5-hour limits, and its scopes decide which limits bind which model. A 5-hour limit close to its reset raised a candidate's rank although its weekly quota had not changed: from 0.03 to 1.65 in one worked example. A second quota source, which has no such number, could not be compared with it at all. So `quota.py` reads only the raw limits (name, percentage left, reset, length) and calculates the rest with one formula. (Since ADR 0016 the raw limits come from T3 first, and from quota-axi when T3 has no valid number.)

- **Spend priority**: per limit `gap = (left - burn * timeLeft) / timeLeft`, with `burn = used / timeElapsed`; per candidate the mean of the gaps, weighted by length. Limits of a day or shorter do not count, and of equally long limits only the lower gap does.
- **Capacity check**: replaces the quota floor everywhere the floor was used. The floor alone let a worker start on a 5-hour limit that would run out within minutes.
- **Which limits count**: all of them, for every model of the provider, except those the factory lists. The list replaces `scope`.
- **Unknown quota**: explained in the plan with a fixed reason code per source and one action, for every candidate that could have been picked, chosen or not. A provider that no source can read has no action and is listed only when chosen. An unknown candidate ranks behind every measured one that passes, so it usually loses, and an expired login would otherwise go unnoticed. It is information only: no extra question and no other exit code.

## Considered options

- **Keep quota-axi's `spendPriority` where it exists.** Rejected: a candidate could then win because of where its number came from.
- **Ignore limits we do not know.** Rejected: a new limit would be missed until workers fail on it. The accepted cost is that a new limit for one model, or for paid extra usage, can wrongly push a whole provider down or out until it is listed. The plan names the limit, so the owner sees why.
- **Quote the source's error, or run its suggested command.** Rejected: that text has no stable wording and can hold an email or a key. Details come from a fixed list, and the sign-in commands from the factory.
- **Guess from a limit's label which models it binds.** Rejected: labels are free text.

## Consequences

- Times are calculated for the moment of the reading, because the percentage belongs to that moment.
- The average pace is a rough guess shortly after a reset, so a healthy candidate can fail the capacity check for a few minutes.
- A limit longer than a day without a reset or a length leaves the candidate without a spend priority. It then ranks after those that have one.
- The provider names each source knows are committed in the factory, because the gate runs where neither source is installed. A provider that quota-axi adds later must be added there first.

Limit names and lengths, checked on 2026-12-24 with quota-axi 0.1.75:

| Provider | Limits | Length given |
|---|---|---|
| Claude | `five_hour`, `seven_day`, `seven_day_opus`, `model:<id or slug>` (Fable: `model:fable`), `extra_usage` | yes, except `extra_usage` |
| Codex | `five_hour`, `weekly`, `model:<id>:5h`, `model:<id>:7d`, `code_review_five_hour`, `code_review_weekly`, `spend_control` | yes, when the vendor sends it |
| Cursor | `included_usage`, `auto_usage`, `api_usage`, `spend_limit`, `grok_bot` | no, but the monthly ones have a start date |
| `agy` | `gemini_5h`, `gemini_weekly`, `claude_gpt_5h`, `claude_gpt_weekly` | no; the factory gives it |
| Z.ai | `five_hour`, `mcp_month` | `five_hour` with `--full` only |

Lengths, start dates, and the reading time are only in quota-axi's `--full` output.
