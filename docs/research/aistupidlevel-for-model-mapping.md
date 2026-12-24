# Would aistupidlevel.info help with task-to-model mapping?

Researched 2026-11-09 against primary sources only (the site's own pages, API docs, terms, robots.txt, and its GitHub repo metadata). Anything not seen first-hand is marked UNVERIFIED.

## Summary

- Verdict: do not use it to map roles to models; at most add one optional, advisory "degraded today" check at selection time (option c), after a design discussion.
- It measures the raw provider API on 7 fixed repo-debugging tasks, not Codex, Claude Code, Cursor or opencode, and it has no effort levels. That is not how we run workers.
- It has no reviewer, test writer, scout or tier breakdown, and it lacks Haiku 5.5, Composer 2.5 and GLM-5.3-flash.
- Its one distinctive signal is drift detection against a model's own past (hourly canary, daily detector), which our weekly scoring cannot give.
- The API needs a key, and scheduled polling needs a paid plan (Pro, $120/yr); the free tier is 10 calls/day.

## Findings

### 1. What it measures, how, how often

- Three suites: coding 50%, reasoning 25%, tool use 25% in the combined score. [Methodology](https://aistupidlevel.info/methodology)
- Coding suite: every 4 hours, 7 tasks (6 repository debugging tasks, 1 hard single-function task), 7 attempts each, median per task, graded by running the project's tests plus hidden tests. Correctness is 60% of the score. [Methodology](https://aistupidlevel.info/methodology)
- Reasoning: 4 multi-turn sessions daily. Tool use: 9 sandboxed tasks daily. [Methodology](https://aistupidlevel.info/methodology)
- Every score carries a ±1.96 SE interval from run-to-run repeatability, and ties are marked. [Methodology](https://aistupidlevel.info/methodology)
- The methodology is published in detail (weights, tests, drift constants, a PDF paper), but the task bank is private, so it is not reproducible by us. The web app is MIT-licensed (113 stars, last push 2026-10-30), but the tasks are not in it. [About](https://aistupidlevel.info/about), [GitHub API](https://api.github.com/repos/StudioPlatforms/aistupidmeter-web)
- The site says it receives no vendor money and has no affiliate links. [About](https://aistupidlevel.info/about) This is self-reported (UNVERIFIED independently).

### 2. Models, effort, harness

- 25 models tested. The list includes Claude Opus 5.5, Sonnet 5.5, Fable 5.1, GPT-6.1 Sol, GPT-6.1 Terra, GPT-6 Sol, GPT-6 Astra, GPT-6 Luna, Gemini 3.8 Flash, Gemini 4 Argon, GLM-5.3, DeepSeek and Kimi. [Methodology, section 13](https://aistupidlevel.info/methodology)
- Scores are "the model as served through its provider's public API, run with our own keys". The FAQ repeats this. [Methodology](https://aistupidlevel.info/methodology), [FAQ](https://aistupidlevel.info/faq)
- No page I read mentions reasoning effort levels. The methodology only notes that "output includes hidden reasoning", and its efficiency measure is weighted 0. Per-effort scores therefore do not exist as far as I can tell. I searched the methodology, FAQ, API docs and pricing text for "effort" and found nothing. [Methodology](https://aistupidlevel.info/methodology)
- No harness measurement. Tasks are single prompts returning a corrected file, not agent runs in Codex, Claude Code, Cursor or opencode. [Methodology](https://aistupidlevel.info/methodology)

### 3. API, auth, terms

- Base URL `https://aistupidlevel.info/api/v1`, key required (Bearer or `X-API-Key`). I confirmed `GET /api/v1/models` without a key returns HTTP 401. [API docs](https://aistupidlevel.info/api-docs)
- Endpoints: `/models`, `/models/:id`, `/models/:id/history`, `/index`, `/alerts`, `/incidents`, `/providers`, `/analytics/degradations`, `/analytics/recommendations` ("which model to use for each task type"), `/analytics/provider-reliability`, `/analytics/transparency`, `/drift/:id`, `/me`. [API docs](https://aistupidlevel.info/api-docs)
- Limits: Free 10/day and 1/min; Pro 10,000/day and 60/min. "Anything that refreshes by itself needs Pro." Free keys cannot ask for `period=latest` (403). [API docs](https://aistupidlevel.info/api-docs), [Pricing](https://aistupidlevel.info/pricing)
- Terms: attribution required; scraping instead of using the keyed API is forbidden; bulk republishing or reselling needs a licence. Keyed automated use within plan limits is allowed. [Terms, section 07 and 08](https://aistupidlevel.info/terms), [API docs](https://aistupidlevel.info/api-docs)
- Sample response: I could not fetch a live one without a key. The documented envelope has `success`, `version`, `generated_at`, `license`, `period`, `sort_by`, `count`, and `data[]` with `id`, `name`, `provider`, `currentScore`, `trend`, `status`, `confidenceLower`, `confidenceUpper`, `lastUpdated`. Live values are UNVERIFIED. The shape of `/analytics/recommendations` is also UNVERIFIED. [API docs](https://aistupidlevel.info/api-docs)
- robots.txt allows `/api/models/` and `/api/drift/` but disallows `/api/` and `/v1/`; I did not scrape any of it. [robots.txt](https://aistupidlevel.info/robots.txt)

### 4. Short-term degradation

- Hourly canary: 2 probes (`prime_check`, `merge_intervals`), 2 attempts each, Welch's t-test of the last 6h and 24h against the prior 7 days; fires at a fall of at least 12 points at p < 0.01. Four days of cold start after a test-version change. [Methodology, section 06](https://aistupidlevel.info/methodology)
- Daily Page-Hinkley detector per suite. Measured delay: a 5-point sustained drop is detected in about 5-8 days, a 10-point drop in 2-4 days. It misses drops of about 2 points or less. One-day dips are left to the canary. [Methodology, section 08](https://aistupidlevel.info/methodology)
- Past fault: until 13 September 2026 the canary raised 446 incidents that the site later retracted as invalid. Treat the signal as young. [Methodology, section 06](https://aistupidlevel.info/methodology)
- Signal latency is hours (canary) to days (drift). Our weekly scoring has a latency of up to a week plus a 30-day window.

### 5. Mapping to our roles

- No per-role breakdown. Boards are combined, coding, reasoning, tool use, plus speed and price sorts. [API docs](https://aistupidlevel.info/api-docs)
- Nothing resembles reviewer, test writer or scout work. The closest is "coding", which is bug-fixing from a bug report, loosely the implementer role. `/analytics/recommendations` is the only per-task-type feature; its categories are UNVERIFIED.

## Coverage table vs roles.json

| roles.json id | On the site? | Notes |
|---|---|---|
| gpt-6.1-sol | Yes (GPT-6.1 Sol) | no effort split |
| gpt-6-luna | Yes (GPT-6 Luna) | also GPT-5.6 Luna |
| gpt-6-astra | Yes (GPT-6 Astra) | |
| gpt-6.1-terra | Yes (GPT-6.1 Terra) | |
| claude-opus-5-5 | Yes (Claude Opus 5.5) | |
| claude-sonnet-5-5 | Yes (Claude Sonnet 5.5) | |
| claude-haiku-5-5 | No | not in the list of 25; our scout default |
| composer-2.5 | No | Cursor model, no public API route |
| glm-5.3 | Yes (GLM-5.3) | measured via Zhipu API, not opencode/zai plan |
| glm-5.3-flash | No | |
| gemini-3.8-flash | Yes (Gemini 3.8 Flash) | |
| gemini-4-argon | Yes (Gemini 4 Argon) | |

Names matched by reading the site's model list (methodology section 13); API ids were not checked (UNVERIFIED). 9 of 12 covered, but only through raw API, with no effort and no harness.

## Fit options

**(a) Replace measured-history scoring.** Pros: public, statistically careful, larger sample than our own results. Cons: conflicts directly with ADR 0003 ("measured history, not model reputation"). It tests raw API on 7 debugging tasks, while we need harness-run results at specific efforts, and our effort caps and table entries (Sol low as reviewer, Sonnet low as routine implementer) cannot be expressed there. It has no reviewer or scout notion and misses 3 of our models. The private task bank cannot be audited. Not viable.

**(b) A prior for thin roles (Test writer, Scout).** Pros: those rows are provisional for lack of data (ADR 0003, scoring/RUN.md). Cons: the site has no data for those roles either; "coding" score is a weak proxy for test writing, and none for read-only scouting. It lacks Haiku 5.5 and GLM-5.3-flash, the scouts that matter most. A raw-API prior can also mislead for models whose harness behaviour differs. Little gain; at best a tie-breaker for choosing a model to trial.

**(c) Live selection-time signal like quota (ADR 0002/0009).** Pros: it is the one thing we lack. Our scoring is weekly, so a model that degrades on Tuesday stays in the table until the next run. Quota selection already has the pattern: drop or rank-last a candidate, flag it in the launch plan. Cons: needs a Pro key ($120/yr) and a stored secret; adds a network dependency to `plan-workers` (must degrade to no-signal like quota-axi does); degradation of the raw API may not carry over to Codex or Claude Code harness behaviour; the canary had a false-alarm history; ADR 0009 already sends data to one third party (Jev). Terms permit keyed use but require attribution.

**(d) Don't use it.** Pros: zero new dependency, no attribution or cost, consistent with the "simplest direct path" stance. Cons: no early warning between weekly scorings. Our own infrastructure-failure detection (ADR 0002) already covers outright outages.

## Recommendation (my judgment)

Choose (d) for now, and keep (c) as a small, optional follow-up only if the owner has actually seen degradation hurt a launch. Never (a), and (b) is not worth it. If (c) is pursued, treat it as advisory only: flag a degraded candidate in the launch plan (like the quota floor, rank last, owner decides) and never remove a candidate on this signal alone. One check per launch, cached for hours, because the site says coding scores change at most every 4 hours. Before any build, spend one Pro month to look at real `/drift/:id` and `/alerts` output and compare against our own worker history for the same days; that evidence is cheaper than a design.

## Open questions for the design discussion

1. Has raw-API degradation ever actually caused a bad worker run here, and would it have shown through the harness? How would we check, given the site measures no harnesses?
2. Is $120/yr plus a stored key and an extra network call at launch acceptable (the secrets rule applies)?
3. Skip, rank last, or only flag a degraded model? What threshold counts (site WARNING vs ALERT)?
4. How do we map site model names to roles.json ids (for example `zai-coding-plan/glm-5.3`, `composer-2.5`)? What happens to the 3 models it does not cover?
5. Because the site cannot see effort levels, is a signal for "model X" valid for "X at low"?
6. If the site is down, rate-limited (429) or the key lapses: fall back to no signal silently, or fail loudly?
7. Should this be a separate retrospective input rather than a live check (a cheaper way to learn if it ever matters)?
8. Does the scoring judge (ADR 0003) need to record when a signal was active so we can test whether it predicted worse results?

## Sources

- Methodology: https://aistupidlevel.info/methodology
- API reference: https://aistupidlevel.info/api-docs
- Terms of service (19 Oct 2026): https://aistupidlevel.info/terms
- About: https://aistupidlevel.info/about
- FAQ: https://aistupidlevel.info/faq
- Pricing: https://aistupidlevel.info/pricing
- robots.txt: https://aistupidlevel.info/robots.txt
- Source repo metadata: https://api.github.com/repos/StudioPlatforms/aistupidmeter-web
- Repo files: GLOSSARY.md, roles.json, docs/adr/0002, 0003, 0007, 0009, scoring/RUN.md, scoring/JUDGE.md

## Addendum: free-plan check (2026-11-09)

One keyed call to `GET /api/v1/models` on a free key:

- HTTP 200, `period: "24h"` (the free default; `latest` is paid), `count: 25`, all models in one call. Headers: `X-RateLimit-Limit: 10`, `X-RateLimit-Remaining: 9`. Quota resets 00:00 UTC. [API docs](https://aistupidlevel.info/api-docs)
- Each entry carries `currentScore`, `periodAvg`, `stability`, `status`, `trend`, `confidenceLower`/`confidenceUpper`, `dataPoints` (8 in 24h), `usesReasoningEffort`, `suiteUpdatedAt`. No effort level, no task-type field (`taskSlug` was null).
- Coverage confirmed against roles.json ids: present - gpt-6.1-sol, gpt-6-astra, gpt-6.1-terra, gpt-6-luna, claude-opus-5-5, claude-sonnet-5-5, glm-5.3, gemini-3.8-flash, gemini-4-argon. Absent - claude-haiku-5-5, composer-2.5, glm-5.3-flash.
- On this day all 25 models were `excellent` with scores 85-95 and confidence intervals of about +/-4.4, so our candidates (sol 95, opus-5-5 94, sonnet-5-5 93, glm-5.3 93, luna 90) are not statistically separable.
- Policy: the API docs say "Anything that refreshes by itself needs Pro"; the pricing page says the free tier "is for building against, not for running on". The terms (section 08) allow use "within your plan's limits, in your own products and analysis" and do not mention polling. A scheduled free-tier poll is therefore against the site's stated intent, though not an explicit term. [Pricing](https://aistupidlevel.info/pricing), [Terms](https://aistupidlevel.info/terms)
- The free plan includes a watchlist of 3 models with email alerts, which gives a degradation signal with no API use. [Pricing](https://aistupidlevel.info/pricing)

### Long-term data on a free key (2026-11-09)

- `GET /api/v1/models?period=1m` works on a free key: 25 models, with `dataPoints` of 134-251 per model and confidence intervals of about +/-0.3-0.5 (+/-1.7 for gpt-6.1-sol), so 30-day averages do separate models. Combined 30-day scores: claude-opus-5-5 95, gemini-4-argon 94, claude-sonnet-5-5 93, gpt-6-astra 93, gpt-6.1-terra 92, gpt-6-luna 91, glm-5.3 91, gemini-3.8-flash 90, gpt-6.1-sol 88. `period=7d` is documented with the same parameter but was not called.
- `GET /api/v1/models/:id/history?period=1m&sortBy=coding` works on a free key: 170 points for gpt-6.1-sol, each with a timestamp, score, `suite` and 12 axis scores (correctness, spec, debugging, safety, and others). Sol's daily coding mean rose from about 90-92 (13-29 Oct) to 95-97 (30 Oct - 9 Nov). Its low combined score therefore comes from the reasoning or tooling boards, not coding.
- The combined ranking puts gpt-6.1-sol last among our candidates, while our own measured history (ADR 0003) has it as the best reviewer and implementer. That is the clearest evidence so far that the site's combined board does not predict harness results.
- The free plan's pricing page says "30 days of history", so a free key cannot go back further than one month.
- The per-minute limit is enforced (HTTP 429, "wait 52s") on a second call inside one minute.

### Recommendations endpoint on a free key (2026-11-09)

- `GET /api/v1/analytics/recommendations?period=1m` returns HTTP 200 with six fixed slots, not one model per task type: `bestForCode`, `mostReliable`, `fastestResponse`, `bestValue`, `poorValue`, `avoidNow`.
- Result: `bestForCode` = gpt-5.5 (coding 97, "highest on the coding leaderboard"), `mostReliable` = claude-opus-4-8 (coding varied +/-0.9 over its last 30 runs). `fastestResponse` and `bestValue` were null; `poorValue` and `avoidNow` were empty.
- Neither recommended model is in roles.json, and nothing maps to our roles (implementer, reviewer, test writer, scout) or tiers. The reasons cite "last 30 runs", so `period=1m` may not change the window; UNVERIFIED.
- `avoidNow` is the only slot that could feed selection, as a degradation flag; it was empty on this day.
