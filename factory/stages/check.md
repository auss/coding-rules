Integrate the work, verify it, and fix what is wrong, review findings included. Go on when the change is ready and its checks pass.

- For a bug, rerun the original reproduction from the Spec and confirm the expected result. Remove temporary debug output.
- The review also lists the requirements it could not verify. Prove each one yourself, for example by running the change or checking the machine, or report it as open.
- Skip the stage `review` only when the plan says `review: none`, or the owner approved skipping it.
- If work planned with `review: none` grows to touch code (the glossary's **Code change**), review it anyway and say so in your report.
