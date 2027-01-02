Integrate the work, verify it, and fix what is wrong, review findings included. Go on when the change is ready and its checks pass.

- For a bug, rerun the original reproduction from the Spec and confirm the expected result. Remove temporary debug output.
- Before a review starts, commit the change on its own branch, rebase it on the current remote default branch, and run the project's full gate on that commit. Start the review only when the gate passed.
- After any later code change (the glossary's **Code change**), however small, run the gate again and have the change reviewed again. That includes a fix for a review finding, a fix for CI, and a rebase that brings in code.
- Make at most two rounds of review fixes. When the review after the second round still needs a code change, stop at the gate `fix_rounds`.
- The review also lists the requirements it could not verify. Prove each one yourself, for example by running the change or checking the machine, or report it as open.
- Skip the stage `review` only when the plan says `review: none`, or the owner approved skipping it.
- If work planned with `review: none` grows to touch code (the glossary's **Code change**), review it anyway and say so in your report.
