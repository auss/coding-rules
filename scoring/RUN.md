# Weekly scoring run

Re-scores the role table from the last 30 days of worker results in T3. It reads `roles.json` and suggests changes for the owner to make in `factory/`. Run it from a weekly T3 scheduled task; setting up that schedule is the owner's approval for its judge workers.

1. Extract, with `OUT=~/.local/share/coding-rules/scoring/$(date +%F)`:

   ```sh
   python3 scoring/extract.py --out "$OUT"
   ```

   With fewer than 50 results, skip to step 6 and report that.

2. Judge: one worker per `batch-N.json`, on `claude-haiku-5-5` with effort low, at most 4 at a time. Give each the brief in [JUDGE.md](JUDGE.md) with `BATCH=$OUT/batch-N.json` and `OUT=$OUT/judged-N.jsonl`. Wait for completion events. Check that each `judged-N.jsonl` has as many lines as its batch has items; rerun a judge whose file is short.

3. Score:

   ```sh
   python3 scoring/score.py --items "$OUT/items.json" --judged "$OUT"/judged-*.jsonl --roles roles.json > "$OUT/scorecard.md"
   ```

4. Spot-check 10 negative labels (`partial`, `skipped`, `redone_or_rejected`, overclaims), weighted toward models in `roles.json`: confirm each evidence quote is in its item and is about that worker. Count how many hold.

5. Recommend. Go through every role in `roles.json` and say keep, reorder, add, or remove, each with the numbers behind it. Treat `score.py`'s suggestions as input, not as the answer:
   - Respect `limits` in `roles.json` (for example `excludeFamilies`); never recommend what they forbid.
   - Say when a sample is too small to act on, and name the roles whose listed models have little or no data.
   - Discount results driven by quota or rate limits, and say how much they moved a number.
   - When the spot-check or the judges' reports show a systematic error in `extract.py`, `score.py`, or `JUDGE.md`, recommend the fix.
   - Second opinion ([ADR 0008](../docs/adr/0008-aistupidlevel-coding-board-is-a-second-opinion.md)): read the newest file in `~/.local/share/coding-rules/scoring/aistupidlevel/`. Never call aistupidlevel.info yourself; the owner fetches it by hand. If the file is missing or more than 7 days old, say so and skip this bullet. Otherwise, for each model in `roles.json`, quote its `currentScore` and `confidenceLower`-`confidenceUpper`, matched by `name` to the part of the model id after the last `/`. Name every role where the board's order disagrees with the measured one. Measured results decide: use the board only to order candidates whose sample you called too small, and label that "outside evidence (aistupidlevel.info)".

6. Report to the owner: the window and result count, notable shifts against the previous run's `scorecard.md` (if there is one), the spot-check result, the date of the aistupidlevel.info snapshot (or that there was none), and the recommendations from step 5. Point to `$OUT/scorecard.md`.

## Second opinion snapshot (owner, by hand)

The free aistupidlevel.info plan forbids scheduled calls, so the scheduled run only reads what you fetch. Store the key in `~/.config/coding-rules/aistupidlevel.key` (mode 600), then, before a scheduled run:

```sh
mkdir -p ~/.local/share/coding-rules/scoring/aistupidlevel
curl -fsS -H "X-API-Key: $(cat ~/.config/coding-rules/aistupidlevel.key)" \
  "https://aistupidlevel.info/api/v1/models?period=1m&sortBy=coding" \
  > ~/.local/share/coding-rules/scoring/aistupidlevel/$(date +%F)-coding-1m.json
```
