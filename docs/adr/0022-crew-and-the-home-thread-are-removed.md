# crew and the home thread are removed

Until now, the owner gave work to a repository from T3 through the skill `home-thread`: one pinned thread that started the workflow `crew` for a change, which took it from the owner's words to a merged PR, while `crew-watch` reported how it ended. A T3 Code captain with `multi-llm-default` and `merge-change` replaces them (ADR 0021). On 2027-01-02 the owner decided to remove `crew`, `crew-watch` and `home-thread` now.

It replaces two things in [ADR 0021](0021-captain-run-changes-merge-through-a-script.md): its last consequence, that `crew` stays until a restart with a worker in the middle of an edit and a GitLab change were tested with a captain, and its rejected option "Remove `crew` now". The rest of ADR 0021 stays.

- **`crew` and `crew-watch` are removed now.** A captain starts one child thread per change, which follows `multi-llm-default` and merges through `merge-change`. The owner accepted the gaps below instead of waiting for the tests.
- **`home-thread` is removed too.** The skill could also work without `crew`: it then started one thread per repository. The owner chose to remove it as well, so that there is one way in.

## Considered options

- **Keep `crew` until one real GitLab change went through a captain.** Rejected: the owner accepted that gap and chose to remove `crew` now.
- **Keep `home-thread` without `crew`.** Rejected: there would be two ways in, with two sets of rules.

## Consequences

- Accepted gaps: a real GitLab change with a captain is untested. So is a restart of T3 with a worker in the middle of an edit, or with a question open.
- What ADR 0021 lists as lost against `crew` (exact resume, the enforced fail-first check, the enforced read-only reviewer check) has no replacement.
- `merge-change` holds the merge rules alone, so nothing has to be kept in step with a second file.
- There are no written steps for a captain to clone and register a repository that is not yet a T3 project.
- The leftovers on a machine are removed by hand, as the README says, because `link-instructions` does not remove the links of a deleted skill.
- The files can be found in the Git history before this change.
