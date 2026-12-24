# This repo owns the global agent instructions for every harness

The Multi-LLM default only works if every harness loads it on every task, and the only file all of them always load is the global instructions file. So this repo holds that file and the multi-LLM skill, linked into Claude Code, Codex, agy, opencode, and pi; it replaces an older instructions file (no longer used) and an older multi-LLM skill kept elsewhere, which had already drifted from the owner's rules. A small script, `bin/link-instructions`, links the instructions, the role table, and the skills from one stable clone, so one `git pull` updates them together. (At first the skills were copies installed with `npx skills`, and drifted from the role table.)

## Considered Options

- Keep the older skill and make it the default: rejected, two sources had already contradicted each other on effort.
- Rely on the skill description to trigger: rejected, descriptions fire only on matching requests, which is the "keep asking" problem.
- Own router replacing `/ask-matt`: rejected, workflow routing stays with `/ask-matt`; this repo only decides who does the work.
