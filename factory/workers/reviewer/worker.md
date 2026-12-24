---
description: Reviews a finished change, from a family that wrote none of it.
workerRole: review
harness: {type: codex, model: gpt-6.2-sol, reasoningLevel: low}
x-coding-rules:
  alternatives:
    - {type: claude, model: claude-opus-5-6, reasoningLevel: medium}
    - {type: agy, model: gemini-4-neon, reasoningLevel: medium}
    - {type: claude, model: claude-sonnet-5-6, reasoningLevel: medium}
    - {type: codex, model: gpt-6-luna, reasoningLevel: medium}
---
