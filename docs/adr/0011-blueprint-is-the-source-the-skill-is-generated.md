# The blueprint is the source of the workflow; the skill is generated from it

The route a task takes was written only in the `multi-llm-default` skill. Adopting the Open Factory Spec (OFS) adds a blueprint that describes the same route, and two handwritten copies drift (ADR 0001). So the blueprint in `factory.yaml` holds the order, roles, and gates, the stage files and the orchestrator's worker file hold the text, and `SKILL.md` is generated from them and committed. The harnesses still need the skill because they load skills, not blueprints. The gate fails when the generated file is out of date.

## Considered options

- **Keep the skill as the source and let each blueprint stage point to a step in it.** Rejected: less machinery, but the order and gates would still be written twice, and a check could compare only the headings.
- **Write both by hand and test that they agree.** Rejected: a test finds a missing step, not a contradiction.
- **Write the tier, review, and tests rules as OFS transition conditions.** Rejected: OFS has the orchestrator judge those, while ADR 0009 and ADR 0010 give the judgment to Jev and code. The rules go in our own `x-coding-rules` extension, and the transitions only read the launch plan's result.

## Consequences

- Workflow text is edited in the factory files, never in `SKILL.md`.
- Another OFS tool that ignores `x-coding-rules` can read the route but does not enforce our rules.
- Harnesses that do not orchestrate do not follow the blueprint. They follow the global instructions, which stay handwritten, as do the delivery rules every harness shares.
