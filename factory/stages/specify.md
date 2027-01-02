Look up the facts yourself, including what the code and ticket already tell you.

If the work is too big or too vague for one change, stop. Ask the owner to run `/wayfinder` when the way is unclear, `/to-spec` to capture an agreed direction, or `/to-tickets` to split large, understood work. Only the owner can start these three skills.

For a clear request or ticket, write the task file without asking the owner.

When a decision that changes what gets built is still open, load the installed `grilling` skill and have the owner settle it before you plan. Use the skill only on those points. Ask each round, and the confirmation the skill ends with, through your question tool instead of as chat text, which the owner may not see. Each question stands alone, with the recommended answer first. When a round has more questions than one call of the tool takes, make more calls. Never settle such a decision yourself and only mention it in the launch plan. A captain's suggestion does not settle it either.

For a bug, where behavior differs from what was intended, use the installed `diagnosing-bugs` skill through the proven cause. Start with the way the user encounters the bug, then minimize the reproduction. Keep throwaway reproductions and debug output out of the repository. The fix comes after planning. In the Spec, record the original reproduction command, the minimal reproduction, the expected and actual results, the cause with evidence, and what must be true after the fix. If diagnosis points to a design problem, write a normal Spec for the design change and ask the owner first if it changes behavior they rely on.

If the bug cannot be reproduced, explain what you tried and what you need to continue diagnosis. The fix requires a proven cause. When nobody is available to answer a required question, state what is open and stop. On a ticket, add `needs-info` and comment with the questions.

If a needed skill is missing, show the owner `npx skills add mattpocock/skills --skill <name> --global`.

### Write the task file

Write a short Markdown file, outside the repository (for example in your scratch directory), with these two sections, Request first:

```markdown
## Request
<the owner's request, verbatim>

## Spec
<what must be true when the change is done, one line each, so that somebody else can check it>
<a few lines: the files you expect to change, the blast radius, any migration, concurrency, security-sensitive path, or public interface>
```

Only these two sections are sent to Jev (typesafe.ai), which picks the task's tier and decides whether the change needs a review and tests. The Request runs up to the `## Spec` heading, so headings inside a pasted request are kept; put anything else after the Spec, where it is not sent. Put no secrets in either. Without a ticket, this file is also the spec that the review checks the change against.
