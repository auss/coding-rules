# Specify the change before planning, with installed skills

The blueprint starts with `specify`. The orchestrator writes the task file and settles decisions that affect the change before `plan` picks workers. It uses the installed `grilling` skill for open decisions. For bugs, it uses `diagnosing-bugs` through the proven cause and records the reproduction and evidence in the Spec. As in [ADR 0013](0013-review-checks-the-spec-with-an-installed-skill.md), the factory calls the installed skills. The owner rejected copies because they go stale.

## Considered options

- **Write our own specification prompt.** The installed skills already cover clarification and diagnosis.
- **Use `/pstack:figure-it-out`.** One stage can call the skills for the specific work it needs and pass the same task file to planning.
- **Use a separate route for bugs.** Bugs need diagnosis first, then use the same planning, implementation, and review stages.
- **Always ask the owner to approve the spec.** A clear request or ticket already gives the orchestrator enough to proceed.

## Consequences

- Harnesses that do not orchestrate do not follow the stages (ADR 0011), so the global instructions repeat the rules they need in short form.
- The installed skills can change independently of the blueprint.
- A bug needs a reproducible failure before planning. The `check` stage uses the original reproduction to verify the fix.
- The new stage has yet to be tried on a real task.
