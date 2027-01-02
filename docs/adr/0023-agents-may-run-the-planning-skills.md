# Agents may run the planning skills

On 2027-01-02, the owner decided that the main agent of a thread may start `wayfinder`, `to-spec`, or `to-tickets` on its own judgment or at the owner's request. The author marks the skills with `disable-model-invocation: true` in `SKILL.md` for Claude Code and `allow_implicit_invocation: false` in `agents/openai.yaml` for Codex. The author's default blocked agent invocation, and our instructions repeated that restriction.

A harmless probe with the same marks was tested that day on Claude Code 2.1.358 and codex-cli 0.180.0.

- **Claude Code.** The skill is absent from the agent's skill list. The Skill tool refuses it even after permission in plain words and says to ask the user to run it and not to replicate its workflow. Invocation works when the user's message starts with the command or contains `/name` as a separate word. The setting `skillOverrides: "on"` leaves the mark in effect. Reading the file and following it works.
- **Codex.** The skill is absent from the agent's skill list. Using `$name` in a prompt works, and so does reading the file and following it.

Because Claude Code's refusal forbids replicating the workflow, the global instructions record the owner's explicit permission to read and follow the installed files for these three skills alone.

## Considered options

- **Edit the installed files or keep our own copies.** An update restores the marks, and copies go stale.
- **Start a new thread with the command as its first message.** This only works in T3, requires a new thread, and treats the agent's message as the owner's.
- **Start only after the owner says yes.** This was recommended to the owner, who also chose to let the agent start a run on its own judgment.
- **Ask before every publication.** The owner chose one approval before the first issue, covering publications across the run.
- **Name all publications only at the start.** The owner chose to have the agent also name each later item before creating it.

## Consequences

- A long round of questions can start without the owner asking for it.
- A skill update can change what an agent follows.
- The publishing question is required by the instructions alone.
- None of the three skills has been tried in a real run under these rules.
