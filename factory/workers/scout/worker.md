---
description: Researches a question or explores the codebase, and changes nothing.
workerRole: custom
harness: {type: claude, model: claude-haiku-5-5, reasoningLevel: low}
x-coding-rules:
  alternatives:
    - {type: codex, model: gpt-6-luna, reasoningLevel: low}
    - {type: opencode, model: zai-coding-plan/glm-5.3-flash}
    - {type: agy, model: gemini-4-hydrogen, reasoningLevel: low}
---
