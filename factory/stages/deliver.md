Follow the Delivery section of your global instructions. A later code change, also one for CI or a PR comment, goes back to the stage `check`.

### Merge a captain-run change

Merge a captain-run change only with `merge-change`: never with `gh`, `glab`, a T3 tool, or auto-merge. When the project's AGENTS.md says the owner merges, the gate `owner_merge` applies instead.

1. Wait until the PR is green and mergeable.
2. Ask the merge question, at the gate `captain_merge`. When AGENTS.md on the default branch has the line `Captain-run changes merge without asking the user.`, ask nothing and go on with step 3.
   - Use the blocking question tool, with this as the only question in the dialog.
   - The question stands alone, because the owner may see nothing else. It lists the review findings with how each was settled, and every commit made after the last review, or says that there are none.
   - Write its text to a file outside the repository first, and ask exactly that text: `merge-change` compares the two.
   - Its last line is exactly `Merge <PR URL> at commit <full sha>?`, with the full 40-character SHA of the PR's head.
   - The options are `Merge` first, then `Hold`, with exactly these labels.
3. Run this in the checkout of the change, with the same URL and SHA as in the question. Leave out `--question` only when the project opted out:

   ```sh
   "$SKILL_DIR/scripts/merge-change" --pr <PR URL> --commit <full sha> --question <file>
   ```

   - Exit 0: it is merged.
   - Exit 2: a command failed or an argument is wrong. Fix the cause and run it again.
   - Exit 3: refused, and the message names the reason. Settle that reason, never work around it. When the PR's head changed, ask the merge question again.
   - Exit 4: the forge has accepted the merge but not finished it. Run it again later.

`merge-change` refuses code that has no review. When the owner decided that a code change goes without one, tell them to merge it on the forge.
