# The aistupidlevel.info 30-day coding board is a second opinion on the role table

The role table comes from our own measured worker results ([ADR 0003](0003-role-table-from-measured-history.md)), but that history is thin for Test writer and Scout and says nothing about models we have not run. aistupidlevel.info scores about 25 models on coding tasks every four hours, and its 30-day coding board (`/api/v1/models?period=1m&sortBy=coding`) is precise enough to separate them (confidence intervals of about 1 point). So the weekly scoring run puts that board next to our numbers as a second opinion. Measured history still decides. The board may order candidates only where our sample is too small to act on, and the recommendation labels that as outside evidence. The owner fetches the board by hand on a free key, and no script reads the site. Details and evidence: [research note](../research/aistupidlevel-for-model-mapping.md).

## Considered options

- **Build the role table from the board.** Rejected: the site calls each model's raw API, with no harness and no effort level, so it cannot see broken briefs, overclaims, or ignored instructions. On 2026-11-09 it scored gpt-6.1-terra 93, level with claude-sonnet-5-5, while Terra did poorly in our own history.
- **The combined board.** Rejected: its reasoning and tool-use scores ranked gpt-6.1-sol last of our candidates (88), against our best reviewer and implementer. The coding board ranks Sol 94.
- **`/analytics/recommendations`.** Rejected: it returns fixed slots (`bestForCode`, `mostReliable`, and others) that named models outside `roles.json` and map to no role or tier.
- **A live "degraded now" check in `plan-workers`.** Deferred: the free plan says "Anything that refreshes by itself needs Pro", and raw-API degradation may not carry over to harness results. The free plan's email watchlist covers 3 models without any API use.

## Consequences

- The free key allows 10 calls a day and 1 a minute; a monthly or weekly fetch by hand uses one call. The key lives only on the owner's machine, never in this repo.
- Snapshots stay outside the repo: the site's terms require attribution and forbid republishing its data in bulk. A scorecard that quotes the board cites aistupidlevel.info.
- claude-haiku-5-5, composer-2.5, and glm-5.3-flash are not on the board, so those rows get no second opinion.
