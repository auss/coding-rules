# T3 is the first quota source, quota-axi the fallback

quota-axi alone can leave providers with unknown quota: it can report that Claude, Codex, or Cursor needs a sign-in, and it cannot read Claude or Codex behind a proxy. T3 now has `t3 usage limits`, which prints the limits of the accounts it runs, so the reasons ADR 0009 gave against it are gone. `plan-workers` reads T3 and quota-axi at the same time and takes, per account, the first valid number: T3's, then quota-axi's, otherwise the quota is unknown. The two are never mixed within one account.

T3's number is valid when all of this holds:

- **Recent**: it is at most 30 minutes old by its own `checkedAt`, and no limit that counts for a candidate has reset since. After a failed read T3 keeps the last good numbers without a notice, so only `checkedAt` tells the age.
- **The worker's login**: the row has no `sourceLabel`, and the second part of its `id` is the name of the T3 instance the worker will use. (For a login behind a proxy, ADR 0017 replaces this rule.)
- **Cursor** is the exception: its row counts without a login match, but only with Cursor's own limits (`totalPercentUsed`, `autoPercentUsed`, `apiPercentUsed`). T3 can show a proxy's Grok quota under the same id.

## Considered options

- **Force T3 to refresh.** Rejected: the only way is an undocumented server call that needs an access token.
- **Accept an older number.** Rejected: a plan would rest on quota that other sessions have used since.
- **One source for the whole reading.** Rejected: T3 cannot read every provider, so quota-axi's numbers for the rest would be lost.
- **Always run quota-axi for every separate account too.** Rejected: it starts once per account and reads a login that T3 has already measured.

## Consequences

- T3 refreshes only while someone uses it, and we never force it. After a long break its numbers are too old, and the plan says "Open T3's Usage page, then plan again."
- T3's JSON has no version. An output we do not recognise counts as a failed source, a malformed row only for its own account, and quota-axi's numbers still count.
- T3 has 30 seconds. It had 10 until 2026-12-26, which was too short on a loaded machine: a plan then rested on unknown quota, and its worker started on a spent account. Without `t3` on the PATH, quota-axi alone is used and the plan does not mention T3.
- When T3 answers but has no valid number, the plan names T3's action, not quota-axi's, so it no longer asks for `codex login` where Codex runs through a proxy. The exception is a Cursor row without Cursor's own limits: nothing in T3 brings them back, so quota-axi's action counts.
- A login matches by instance name only. The same login in two folders is merged when T3 gives both rows the same email and plan, or quota-axi the same account id.
- `agy` is still read from quota-axi: T3 keeps its own Gemini login, which cannot be matched to the terminal's yet. (Replaced by ADR 0018: T3's Gemini accounts are candidates, and only the terminal's login is read from quota-axi alone.)
- Claude and Codex accounts behind a proxy stay unknown until they are counted as a pool. (Done: ADR 0017.)
