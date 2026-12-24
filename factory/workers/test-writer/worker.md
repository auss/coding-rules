---
description: Writes the failing tests first, when the change has behavior a test can check.
workerRole: custom
harness: {type: codex, model: gpt-6-luna, reasoningLevel: medium}
x-coding-rules:
  alternatives:
    - {type: claude, model: claude-sonnet-5-6, reasoningLevel: medium}
    - {type: agy, model: gemini-4-neon, reasoningLevel: medium}
    - {type: claude, model: claude-opus-5-6, reasoningLevel: medium}
---
