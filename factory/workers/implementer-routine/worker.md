---
description: Implements specified changes in known files.
workerRole: implement
harness: {type: claude, model: claude-sonnet-5-6, reasoningLevel: medium}
x-coding-rules:
  alternatives:
    - {type: cursor-agent, model: composer-2.5, x-coding-rules: {testsFirst: true}}
    - {type: opencode, model: zai-coding-plan/glm-5.4, reasoningLevel: high, x-coding-rules: {testsFirst: true}}
    - {type: codex, model: gpt-6.2-sol, reasoningLevel: low}
---
