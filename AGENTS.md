# coding-rules

## Gate

`uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/gate` is the whole gate (about 96 seconds with 4 jobs on a loaded 8-core machine; no fast part). It runs the test files in parallel; `--jobs N` sets how many at a time (default: half of the CPUs, 4 at most). CI runs it on every PR and on pushes to `main`.

On a push to `main`, CI skips the tests when a PR's run already passed on exactly the same files.

## Generated files

Edit `factory/` and run `uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/build-factory` to update `roles.json` or any file marked as generated. Never edit generated files by hand. The gate fails when they are out of date.

## Stable clone

Every harness on a machine reads the instructions, role table and skills through links into `~/coding-rules`. After you merge a PR here, run `git -C ~/coding-rules pull --ff-only`. That clone is only pulled, never edited. When you find local edits there, report them to the user; never stash or discard them.

## Agent skills

### Issue tracker

Issues live in GitHub Issues for auss/coding-rules, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
