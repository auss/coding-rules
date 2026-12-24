# Scripts make the decisions; only Claude Code and Codex orchestrate

The first acceptance runs (a small fix in each of the five harnesses) went wrong wherever the skill left a step to the agent's judgment. Agents guessed their own family name. agy started a reviewer by typing into Codex's interactive screen through Herdr and answered its folder and hook trust prompts for the owner. Question tools answered themselves in non-interactive mode. opencode on its default free model ignored the rule entirely.

So the steps an agent can get wrong move into scripts, and the text an agent must follow shrinks:

- `review-change` handles the common case, the cross-family review of a change. It plans the reviewer, writes the brief from the diff, runs the reviewer, and prints the findings. A lone reviewer needs no approval, because it is cheap and is the step where the harnesses behaved least consistently. It still stops and asks when no cross-family reviewer exists or every candidate's quota is below the floor in `roles.json` (`limits.quotaFloor`). ADR 0007 narrows the first case with a same-family fallback.
- `launch-worker` starts any worker in its CLI's non-interactive mode, with the planned model and effort and with stdin closed. There is no interactive screen, so nothing waits for an answer and nobody can answer for the owner; a CLI that wants trust fails, and the orchestrator reports it. Reviewers and scouts keep the CLI's permission checks (Codex's read-only sandbox, or plan mode). Implementers and test writers get permissions for their workspace up front, which is what approving the launch plan grants. Trust and hook decisions are never granted by flag. Herdr is no longer part of the skill.
- Inside T3 Code, workers start through T3's delegation tool so they show up as child threads. `review-change --plan-only` gives the model, effort, and brief for that.
- Only Claude Code and Codex orchestrate: plan workers, ask for approval, start implementers or test writers. agy, opencode, pi, and cursor still load the global instructions, but after a code change they only run `review-change`. A rule a weak model has to follow is now one command.

Larger work keeps one approval per task, asked with the harness's question tool, Approve first.
