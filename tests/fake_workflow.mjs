#!/usr/bin/env node
// Strict Node.js harness for running durable T3 workflow .ts files without T3 or npm packages.
// Requires Node >= 22.18 (native TypeScript type stripping).

import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

class HarnessError extends Error {
  constructor(message) {
    super(message);
    this.name = "HarnessError";
  }
}

class StepFailure extends Error {
  constructor(message, extra = {}) {
    super(message);
    this.name = "StepFailure";
    this.extra = extra;
  }
}

class StopSignal extends Error {
  constructor(reason) {
    super(reason);
    this.name = "StopSignal";
    this.reason = reason;
  }
}

class SkipSignal extends Error {
  constructor(reason) {
    super(reason);
    this.name = "SkipSignal";
    this.reason = reason;
  }
}

class CutOffSignal extends Error {
  constructor(stepName) {
    super(`Cut off after effect of step ${stepName}`);
    this.name = "CutOffSignal";
    this.stepName = stepName;
  }
}

function checkOptions(caller, opts, allowed, required = []) {
  if (opts === null || typeof opts !== "object" || Array.isArray(opts)) {
    throw new HarnessError(`${caller}: options must be an object`);
  }
  const allowedSet = new Set(allowed);
  for (const key of Object.keys(opts)) {
    if (!allowedSet.has(key)) {
      throw new HarnessError(`${caller}: unknown option "${key}" (allowed: ${allowed.join(", ")})`);
    }
  }
  for (const key of required) {
    if (!(key in opts) || opts[key] === undefined) {
      throw new HarnessError(`${caller}: missing required option "${key}"`);
    }
  }
}

// --- Option ---
const Option = {
  some(value) {
    return { _tag: "Some", value };
  },
  none() {
    return { _tag: "None" };
  },
  isOption(x) {
    return Boolean(x && typeof x === "object" && (x._tag === "Some" || x._tag === "None"));
  },
  isSome(x) {
    return Boolean(x && typeof x === "object" && x._tag === "Some");
  },
  isNone(x) {
    return Boolean(x && typeof x === "object" && x._tag === "None");
  },
  getOrUndefined(x) {
    return Option.isSome(x) ? x.value : undefined;
  },
  getOrNull(x) {
    return Option.isSome(x) ? x.value : null;
  },
  getOrElse(x, fallback) {
    return Option.isSome(x) ? x.value : fallback();
  },
};

// --- Schema ---
const Schema = {
  String: { _kind: "string" },
  NonEmptyString: { _kind: "non_empty_string" },
  Number: { _kind: "number" },
  Boolean: { _kind: "boolean" },
  Void: { _kind: "void" },
  Null: { _kind: "null" },
  Unknown: { _kind: "unknown" },
  Any: { _kind: "unknown" },
  optional(inner) {
    return { _kind: "optional", inner };
  },
  NullOr(inner) {
    return { _kind: "null_or", inner };
  },
  Array(inner) {
    return { _kind: "array", inner };
  },
  Struct(fields) {
    return { _kind: "struct", fields };
  },
  Literals(values) {
    return { _kind: "literals", values: [...values] };
  },
  Literal(...values) {
    return { _kind: "literals", values };
  },
  Record(keyOrObj, value) {
    if (value === undefined && keyOrObj && typeof keyOrObj === "object" && "key" in keyOrObj && "value" in keyOrObj) {
      return { _kind: "record", key: keyOrObj.key, value: keyOrObj.value };
    }
    return { _kind: "record", key: keyOrObj, value };
  },
  Union(...members) {
    const list = members.length === 1 && Array.isArray(members[0]) ? members[0] : members;
    return { _kind: "union", members: list };
  },
};

function validateSchema(schema, value, path = "value") {
  if (schema === undefined || schema === null) return;
  switch (schema._kind) {
    case "unknown":
      return;
    case "void":
      if (value !== undefined) {
        throw new Error(`${path}: expected undefined (Void), got ${typeof value}`);
      }
      return;
    case "null":
      if (value !== null) {
        throw new Error(`${path}: expected null, got ${typeof value}`);
      }
      return;
    case "string":
      if (typeof value !== "string") {
        throw new Error(`${path}: expected string, got ${typeof value}`);
      }
      return;
    case "non_empty_string":
      if (typeof value !== "string" || value.length === 0) {
        throw new Error(`${path}: expected non-empty string`);
      }
      return;
    case "number":
      if (typeof value !== "number" || Number.isNaN(value)) {
        throw new Error(`${path}: expected number, got ${typeof value}`);
      }
      return;
    case "boolean":
      if (typeof value !== "boolean") {
        throw new Error(`${path}: expected boolean, got ${typeof value}`);
      }
      return;
    case "null_or":
      if (value === null) return;
      validateSchema(schema.inner, value, path);
      return;
    case "optional":
      if (value === undefined) return;
      validateSchema(schema.inner, value, path);
      return;
    case "array":
      if (!Array.isArray(value)) {
        throw new Error(`${path}: expected array, got ${typeof value}`);
      }
      for (let i = 0; i < value.length; i++) {
        validateSchema(schema.inner, value[i], `${path}[${i}]`);
      }
      return;
    case "struct":
      if (value === null || typeof value !== "object" || Array.isArray(value)) {
        throw new Error(`${path}: expected object, got ${value === null ? "null" : Array.isArray(value) ? "array" : typeof value}`);
      }
      for (const [k, fieldSchema] of Object.entries(schema.fields)) {
        const hasKey = Object.prototype.hasOwnProperty.call(value, k) && value[k] !== undefined;
        if (fieldSchema._kind === "optional") {
          if (hasKey) validateSchema(fieldSchema.inner, value[k], `${path}.${k}`);
        } else {
          if (!hasKey) {
            throw new Error(`${path}.${k}: missing required field "${k}"`);
          }
          validateSchema(fieldSchema, value[k], `${path}.${k}`);
        }
      }
      return;
    case "literals":
      if (!schema.values.includes(value)) {
        throw new Error(`${path}: expected one of ${JSON.stringify(schema.values)}, got ${JSON.stringify(value)}`);
      }
      return;
    case "record":
      if (value === null || typeof value !== "object" || Array.isArray(value)) {
        throw new Error(`${path}: expected record object`);
      }
      for (const [k, v] of Object.entries(value)) {
        validateSchema(schema.key, k, `${path}.<key:${k}>`);
        validateSchema(schema.value, v, `${path}.${k}`);
      }
      return;
    case "union": {
      const errors = [];
      for (const member of schema.members) {
        try {
          validateSchema(member, value, path);
          return;
        } catch (err) {
          errors.push(err.message);
        }
      }
      throw new Error(`${path}: did not match any union member (${errors.join("; ")})`);
    }
    default:
      throw new HarnessError(`Unknown schema kind: ${String(schema._kind)}`);
  }
}

// --- Effect ---
class Fx {
  constructor(run) {
    this._isFx = true;
    this._run = run;
  }
  *[Symbol.iterator]() {
    return yield this;
  }
}

async function runEffect(fx) {
  if (!(fx instanceof Fx)) {
    throw new HarnessError(`Expected an Effect, got ${typeof fx}`);
  }
  return await fx._run();
}

async function runGen(iter) {
  let next = iter.next();
  while (!next.done) {
    const yielded = next.value;
    let resolved;
    try {
      resolved = await runEffect(yielded);
    } catch (err) {
      next = iter.throw(err);
      continue;
    }
    next = iter.next(resolved);
  }
  return next.value;
}

const Effect = {
  fn(first) {
    if (typeof first === "string") {
      return (genFn) => Effect.fn(genFn);
    }
    return (...args) => new Fx(() => runGen(first(...args)));
  },
  gen(genFn) {
    return new Fx(() => runGen(genFn()));
  },
  promise(thunk) {
    return new Fx(async () => await thunk());
  },
  tryPromise(thunkOrOpts) {
    const thunk = typeof thunkOrOpts === "function" ? thunkOrOpts : thunkOrOpts.try;
    return new Fx(async () => await thunk());
  },
  sync(thunk) {
    return new Fx(async () => thunk());
  },
  succeed(value) {
    return new Fx(async () => value);
  },
  fail(err) {
    return new Fx(async () => {
      throw err instanceof Error ? err : new Error(String(err));
    });
  },
  all(effects, opts) {
    if (opts !== undefined) {
      checkOptions("Effect.all", opts, ["concurrency"]);
    }
    return new Fx(async () => {
      const results = [];
      for (const eff of effects) {
        results.push(await runEffect(eff));
      }
      return results;
    });
  },
};

const Duration = {
  millis: (n) => ({ _duration: `${n} millis` }),
  seconds: (n) => ({ _duration: `${n} seconds` }),
  minutes: (n) => ({ _duration: `${n} minutes` }),
  hours: (n) => ({ _duration: `${n} hours` }),
  days: (n) => ({ _duration: `${n} days` }),
  decode: (d) => d,
};

const Schedule = {
  exponential: (d) => ({ _schedule: "exponential", base: d }),
  spaced: (d) => ({ _schedule: "spaced", duration: d }),
  recurs: (n) => ({ _schedule: "recurs", times: n }),
};

function createWorktree(project, workspace, worktreeRoot, counter) {
  checkOptions("agent.workspace", workspace, ["type", "baseRef", "branch", "startFromOrigin", "worktreePath"], ["type"]);
  if (workspace.type === "root") {
    checkOptions("agent.workspace(root)", workspace, ["type"], ["type"]);
    return project;
  }
  if (workspace.type === "existing_worktree") {
    checkOptions("agent.workspace(existing_worktree)", workspace, ["type", "worktreePath"], ["type", "worktreePath"]);
    return workspace.worktreePath;
  }
  if (workspace.type !== "worktree") {
    throw new HarnessError(`agent.workspace: unknown type "${workspace.type}"`);
  }
  checkOptions("agent.workspace(worktree)", workspace, ["type", "baseRef", "branch", "startFromOrigin"], ["type"]);
  const branch = workspace.branch || `wt-auto-${counter}`;
  // Check if a worktree for this branch already exists
  const existing = execFileSync("git", ["worktree", "list", "--porcelain"], { cwd: project, encoding: "utf8" });
  for (const block of existing.split("\n\n")) {
    if (block.includes(`branch refs/heads/${branch}\n`) || block.endsWith(`branch refs/heads/${branch}`)) {
      const firstLine = block.split("\n")[0];
      if (firstLine.startsWith("worktree ")) {
        return firstLine.slice("worktree ".length);
      }
    }
  }
  const safeName = branch.replace(/[^A-Za-z0-9._-]/g, "_");
  const targetDir = join(worktreeRoot, `${safeName}-${counter}`);
  mkdirSync(dirname(targetDir), { recursive: true });
  let baseRef = workspace.baseRef || "HEAD";
  if (workspace.startFromOrigin && !baseRef.startsWith("origin/") && baseRef !== "HEAD") {
    try {
      execFileSync("git", ["rev-parse", "--verify", `origin/${baseRef}`], { cwd: project, stdio: "ignore" });
      baseRef = `origin/${baseRef}`;
    } catch {
      // fall back to baseRef as given
    }
  }
  let branchExists = false;
  try {
    execFileSync("git", ["rev-parse", "--verify", `refs/heads/${branch}`], { cwd: project, stdio: "ignore" });
    branchExists = true;
  } catch {
    branchExists = false;
  }
  if (branchExists) {
    execFileSync("git", ["worktree", "add", targetDir, branch], { cwd: project, stdio: "pipe" });
  } else {
    execFileSync("git", ["worktree", "add", "-b", branch, targetDir, baseRef], { cwd: project, stdio: "pipe" });
  }
  return targetDir;
}

function applyAgentSideEffects(cwd, scripted) {
  if (scripted.edits && typeof scripted.edits === "object") {
    for (const [rel, content] of Object.entries(scripted.edits)) {
      const full = resolve(cwd, rel);
      mkdirSync(dirname(full), { recursive: true });
      writeFileSync(full, content, "utf8");
    }
  }
  if (Array.isArray(scripted.remove)) {
    for (const rel of scripted.remove) {
      rmSync(resolve(cwd, rel), { force: true });
    }
  }
  if (scripted.command) {
    const cmd = Array.isArray(scripted.command) ? scripted.command : ["bash", "-c", scripted.command];
    execFileSync(cmd[0], cmd.slice(1), { cwd, stdio: "pipe" });
  }
}

function normalizeChoiceSpec(c) {
  if (typeof c === "string") return { value: c, requireReason: false };
  if (c && typeof c === "object" && typeof c.value === "string") {
    checkOptions("ask.choice", c, ["value", "description", "requireReason"], ["value"]);
    return { value: c.value, description: c.description, requireReason: Boolean(c.requireReason) };
  }
  throw new HarnessError(`ask.choices: invalid choice spec ${JSON.stringify(c)}`);
}

async function main() {
  const configPath = process.argv[2];
  if (!configPath) {
    console.error("Usage: node fake_workflow.mjs <config.json>");
    process.exit(2);
  }
  const config = JSON.parse(readFileSync(configPath, "utf8"));
  const workflowFile = resolve(config.workflowFile);
  const runId = config.runId || "run-test-1";
  const worktreeRoot = config.worktreeRoot || join(dirname(configPath), "worktrees");
  const cutOffFile = config.cutOffWhenFileExists || null;

  const journal = structuredClone(config.journal || {});
  const threadCwds = structuredClone(journal.__threads__ || {});
  let threadCounter = Object.keys(threadCwds).length;

  const scriptedAgents = (config.agents || []).map((a) => ({ ...a, _used: false }));
  const scriptedQuestions = (config.questions || []).map((q) => ({ ...q, _used: false }));
  const scriptedPrWaits = (config.prWaits || []).map((w) => ({ ...w, _used: false }));

  const seenStepNames = new Set();
  const events = [];
  const recordedQuestions = [];
  const recordedAgents = [];
  const recordedPrWaits = [];
  const recordedTitles = [];
  const recordedSubjects = [];
  const recordedTags = [];
  const startedRuns = [];
  let inStepDepth = 0;
  let titleIdx = 0;
  let subjectIdx = 0;
  let tagsIdx = 0;

  const registeredWorkflows = new Map();

  function assertUniqueName(name) {
    if (typeof name !== "string" || name.length === 0) {
      throw new HarnessError(`Step name must be a non-empty string, got ${JSON.stringify(name)}`);
    }
    if (name === "onEnd" || name.startsWith("@pool:")) {
      throw new HarnessError(`Reserved step name "${name}"`);
    }
    if (seenStepNames.has(name)) {
      throw new HarnessError(`Duplicate step name "${name}" in run`);
    }
    seenStepNames.add(name);
  }

  function runStep(name, opts, effect, isTry) {
    checkOptions(isTry ? "step.try" : "step", opts, ["returns", "retry"], ["returns"]);
    return new Fx(async () => {
      assertUniqueName(name);
      if (Object.prototype.hasOwnProperty.call(journal, name)) {
        const entry = journal[name];
        events.push({ type: "step", name, replayed: true, outcome: entry.outcome });
        if (entry.outcome === "done") {
          return isTry ? { outcome: "done", value: entry.value } : entry.value;
        }
        if (isTry) return { outcome: "failed", reason: entry.reason };
        throw new StepFailure(entry.reason);
      }

      const existedBefore = cutOffFile ? existsSync(cutOffFile) : false;
      inStepDepth++;
      let value;
      try {
        value = await runEffect(effect);
      } catch (err) {
        if (err instanceof HarnessError || err instanceof CutOffSignal) throw err;
        const reason = err instanceof Error ? err.message : String(err);
        if (isTry) {
          journal[name] = { kind: "step", outcome: "failed", reason };
          events.push({ type: "step", name, replayed: false, outcome: "failed", reason });
          return { outcome: "failed", reason };
        }
        events.push({ type: "step", name, replayed: false, outcome: "failed", reason });
        throw new StepFailure(`step "${name}" failed: ${reason}`);
      } finally {
        inStepDepth--;
      }

      if (cutOffFile && !existedBefore && existsSync(cutOffFile)) {
        events.push({ type: "step", name, replayed: false, outcome: "cut_off" });
        throw new CutOffSignal(name);
      }

      try {
        validateSchema(opts.returns, value, `step(${name}).returns`);
      } catch (err) {
        const reason = `Schema validation failed in step "${name}": ${err.message}`;
        if (isTry) {
          journal[name] = { kind: "step", outcome: "failed", reason };
          events.push({ type: "step", name, replayed: false, outcome: "failed", reason });
          return { outcome: "failed", reason };
        }
        throw new StepFailure(reason);
      }

      const serialized = value === undefined ? undefined : JSON.parse(JSON.stringify(value));
      journal[name] = { kind: "step", outcome: "done", value: serialized };
      events.push({ type: "step", name, replayed: false, outcome: "done" });
      return isTry ? { outcome: "done", value: serialized } : serialized;
    });
  }

  const stepFn = (name, opts, effect) => runStep(name, opts, effect, false);
  stepFn.try = (name, opts, effect) => runStep(name, opts, effect, true);

  function matchScriptedAgent(name, isContinued) {
    for (const entry of scriptedAgents) {
      if (entry._used) continue;
      if (entry.continued !== undefined && entry.continued !== null && Boolean(entry.continued) !== isContinued) {
        continue;
      }
      if (entry.prefix && name.startsWith(entry.prefix)) return entry;
      if (entry.match && new RegExp(entry.match).test(name)) return entry;
      if (!entry.prefix && !entry.match) return entry;
    }
    return null;
  }

  function runAgent(name, opts, isTry) {
    if (opts === null || typeof opts !== "object" || Array.isArray(opts)) {
      throw new HarnessError(`${isTry ? "agent.try" : "agent"}: options must be an object`);
    }
    const isContinued = opts.thread !== undefined;
    const isNew = opts.project !== undefined;
    if (isContinued === isNew) {
      throw new HarnessError(`${isTry ? "agent.try" : "agent"}(${name}): pass exactly one of "project" or "thread"`);
    }
    if (isContinued) {
      checkOptions(
        isTry ? "agent.try(continue)" : "agent(continue)",
        opts,
        ["thread", "brief", "returns", "timeout", "quiet"],
        ["thread", "brief"],
      );
    } else {
      checkOptions(
        isTry ? "agent.try(new)" : "agent(new)",
        opts,
        ["project", "brief", "returns", "model", "workspace", "runtimeMode", "interactionMode", "title", "environment", "issue", "timeout", "quiet"],
        ["project", "brief"],
      );
    }

    return new Fx(async () => {
      assertUniqueName(name);
      if (Object.prototype.hasOwnProperty.call(journal, name)) {
        const entry = journal[name];
        const ev = {
          type: "agent",
          name,
          replayed: true,
          thread: entry.thread,
          continued: isContinued,
          brief: opts.brief,
          outcome: entry.outcome,
          value: entry.value,
        };
        events.push(ev);
        recordedAgents.push(ev);
        if (entry.outcome === "done") {
          return isTry
            ? { outcome: "done", value: entry.value, thread: entry.thread }
            : { value: entry.value, thread: entry.thread };
        }
        if (isTry) {
          return { outcome: "failed", reason: entry.reason, ...(entry.thread ? { thread: entry.thread } : {}) };
        }
        throw new StepFailure(entry.reason);
      }

      const scripted = matchScriptedAgent(name, isContinued);
      if (!scripted) {
        throw new HarnessError(`Unscripted agent call: "${name}" (continued=${isContinued})`);
      }
      scripted._used = true;

      let thread;
      let cwd;
      if (isContinued) {
        thread = opts.thread;
        cwd = threadCwds[thread];
        if (!cwd) {
          throw new HarnessError(`agent(${name}): unknown thread "${thread}"`);
        }
      } else {
        threadCounter++;
        thread = `thread-${threadCounter}`;
        cwd = opts.workspace
          ? createWorktree(opts.project, opts.workspace, worktreeRoot, threadCounter)
          : opts.project;
        threadCwds[thread] = cwd;
        journal.__threads__ = { ...threadCwds };
      }

      applyAgentSideEffects(cwd, scripted);

      const outcome = scripted.outcome || "done";
      if (outcome === "failed") {
        const reason = scripted.reason || "scripted failure";
        journal[name] = { kind: "agent", outcome: "failed", reason, thread };
        const ev = { type: "agent", name, replayed: false, thread, continued: isContinued, brief: opts.brief, cwd, outcome: "failed", reason };
        events.push(ev);
        recordedAgents.push(ev);
        if (isTry) return { outcome: "failed", reason, thread };
        throw new StepFailure(`agent "${name}" failed: ${reason}`);
      }

      const value = scripted.value;
      if (opts.returns !== undefined) {
        try {
          validateSchema(opts.returns, value, `agent(${name}).returns`);
        } catch (err) {
          const reason = `Schema validation failed in agent "${name}": ${err.message}`;
          const ev = { type: "agent", name, replayed: false, thread, continued: isContinued, brief: opts.brief, cwd, outcome: "failed", reason };
          events.push(ev);
          recordedAgents.push(ev);
          if (isTry) {
            journal[name] = { kind: "agent", outcome: "failed", reason, thread };
            return { outcome: "failed", reason, thread };
          }
          throw new StepFailure(reason);
        }
      }

      const serialized = value === undefined ? undefined : JSON.parse(JSON.stringify(value));
      journal[name] = { kind: "agent", outcome: "done", value: serialized, thread };
      const ev = {
        type: "agent",
        name,
        replayed: false,
        thread,
        continued: isContinued,
        brief: opts.brief,
        cwd,
        outcome: "done",
        value: serialized,
      };
      events.push(ev);
      recordedAgents.push(ev);
      return isTry
        ? { outcome: "done", value: serialized, thread }
        : { value: serialized, thread };
    });
  }

  const agentFn = (name, opts) => runAgent(name, opts, false);
  agentFn.try = (name, opts) => runAgent(name, opts, true);

  function matchScriptedQuestion(name, kind) {
    for (const q of scriptedQuestions) {
      if (q._used) continue;
      if (q.kind !== undefined && q.kind !== null && q.kind !== kind) continue;
      if (q.match && !new RegExp(q.match).test(name)) continue;
      return q;
    }
    return null;
  }

  function askFn(name, opts) {
    checkOptions("ask", opts, ["title", "choices", "kind", "data", "timeout"], ["title", "choices"]);
    if (!Array.isArray(opts.choices) || opts.choices.length === 0) {
      throw new HarnessError(`ask(${name}): choices must be a non-empty array`);
    }
    const normalizedChoices = opts.choices.map(normalizeChoiceSpec);

    return new Fx(async () => {
      assertUniqueName(name);
      if (Object.prototype.hasOwnProperty.call(journal, name)) {
        const entry = journal[name];
        const ans = entry.none ? Option.none() : Option.some(entry.value);
        const rec = {
          type: "ask",
          name,
          replayed: true,
          kind: opts.kind ?? null,
          title: opts.title,
          choices: normalizedChoices,
          data: opts.data ?? null,
          answer: entry.none ? null : entry.value,
        };
        events.push(rec);
        recordedQuestions.push(rec);
        return ans;
      }

      const scripted = matchScriptedQuestion(name, opts.kind ?? null);
      if (!scripted) {
        throw new HarnessError(`Unscripted question: name="${name}" kind="${opts.kind ?? ""}" title="${opts.title}"`);
      }
      scripted._used = true;

      if (scripted.beforeAnswer) {
        const cmd = Array.isArray(scripted.beforeAnswer.cmd)
          ? scripted.beforeAnswer.cmd
          : ["bash", "-c", scripted.beforeAnswer.cmd];
        execFileSync(cmd[0], cmd.slice(1), {
          cwd: scripted.beforeAnswer.cwd || config.payload?.project || process.cwd(),
          stdio: "pipe",
        });
      }

      if (scripted.timeout || scripted.withdrawn || scripted.choice === undefined || scripted.choice === null) {
        journal[name] = { kind: "ask", none: true };
        const rec = {
          type: "ask",
          name,
          replayed: false,
          kind: opts.kind ?? null,
          title: opts.title,
          choices: normalizedChoices,
          data: opts.data ?? null,
          answer: null,
        };
        events.push(rec);
        recordedQuestions.push(rec);
        return Option.none();
      }

      const matchedChoice = normalizedChoices.find((c) => c.value === scripted.choice);
      if (!matchedChoice) {
        throw new HarnessError(
          `ask(${name}): scripted choice "${scripted.choice}" is not in allowed choices ${JSON.stringify(normalizedChoices.map((c) => c.value))}`,
        );
      }
      if (matchedChoice.requireReason && (!scripted.reason || String(scripted.reason).trim() === "")) {
        throw new HarnessError(`ask(${name}): choice "${scripted.choice}" requires a non-empty reason`);
      }

      const answerObj = {
        choice: scripted.choice,
        ...(scripted.reason !== undefined && scripted.reason !== null ? { reason: scripted.reason } : {}),
      };
      journal[name] = { kind: "ask", none: false, value: answerObj };
      const rec = {
        type: "ask",
        name,
        replayed: false,
        kind: opts.kind ?? null,
        title: opts.title,
        choices: normalizedChoices,
        data: opts.data ?? null,
        answer: answerObj,
      };
      events.push(rec);
      recordedQuestions.push(rec);
      return Option.some(answerObj);
    });
  }

  function pullRequestsWait(name, pr, opts) {
    checkOptions("pullRequests.wait", opts, ["until", "timeout"], ["until"]);
    if (!["checks", "merged", "closed"].includes(opts.until)) {
      throw new HarnessError(`pullRequests.wait(${name}): invalid until "${opts.until}"`);
    }
    if (!pr || typeof pr !== "object") {
      throw new HarnessError(`pullRequests.wait(${name}): pr must be an object`);
    }
    return new Fx(async () => {
      assertUniqueName(name);
      if (Object.prototype.hasOwnProperty.call(journal, name)) {
        const entry = journal[name];
        const rec = {
          type: "pr_wait",
          name,
          replayed: true,
          pr,
          until: opts.until,
          result: entry.none ? null : entry.value,
        };
        events.push(rec);
        recordedPrWaits.push(rec);
        return entry.none ? Option.none() : Option.some(entry.value);
      }

      const scripted = scriptedPrWaits.find((w) => !w._used);
      if (!scripted) {
        throw new HarnessError(`Unscripted pullRequests.wait: "${name}"`);
      }
      scripted._used = true;

      if (scripted.timeout) {
        journal[name] = { kind: "pr_wait", none: true };
        const rec = { type: "pr_wait", name, replayed: false, pr, until: opts.until, result: null };
        events.push(rec);
        recordedPrWaits.push(rec);
        return Option.none();
      }

      const value = {
        state: scripted.state ?? "open",
        checks: scripted.checks ?? "passing",
        mergeability: scripted.mergeability ?? "mergeable",
        url: scripted.url ?? pr.url ?? "",
      };
      journal[name] = { kind: "pr_wait", none: false, value };
      const rec = { type: "pr_wait", name, replayed: false, pr, until: opts.until, result: value };
      events.push(rec);
      recordedPrWaits.push(rec);
      return Option.some(value);
    });
  }

  const T3 = {
    workflow(name, opts, body) {
      checkOptions(
        "workflow",
        opts,
        ["version", "payload", "returns", "triggers", "resumeAfter", "asks", "concurrency", "onEnd"],
        ["version", "payload"],
      );
      if (!Number.isInteger(opts.version) || opts.version < 1) {
        throw new HarnessError(`workflow(${name}): version must be a positive integer`);
      }
      const key = `${name}@${opts.version}`;
      if (registeredWorkflows.has(key)) {
        throw new HarnessError(`Duplicate workflow definition: ${key}`);
      }
      const def = { name, opts, body };
      registeredWorkflows.set(key, def);
      return def;
    },
    step: stepFn,
    agent: agentFn,
    ask: askFn,
    title(text) {
      return new Fx(async () => {
        const key = `title/${titleIdx++}`;
        assertUniqueName(key);
        const cut = String(text).slice(0, 200);
        recordedTitles.push(cut);
        events.push({ type: "title", text: cut });
      });
    },
    tags(list) {
      return new Fx(async () => {
        const key = `tags/${tagsIdx++}`;
        assertUniqueName(key);
        if (!Array.isArray(list)) throw new HarnessError("tags: expected array");
        recordedTags.push([...list]);
        events.push({ type: "tags", tags: [...list] });
      });
    },
    subject(val) {
      return new Fx(async () => {
        const key = `subject/${subjectIdx++}`;
        assertUniqueName(key);
        recordedSubjects.push(val);
        events.push({ type: "subject", value: val });
      });
    },
    stop(reason) {
      return new Fx(async () => {
        if (inStepDepth > 0) {
          throw new StepFailure(`stop() called inside step: ${reason}`);
        }
        throw new StopSignal(String(reason ?? ""));
      });
    },
    skip(reason) {
      return new Fx(async () => {
        if (inStepDepth > 0) {
          throw new StepFailure(`skip() called inside step: ${reason}`);
        }
        throw new SkipSignal(String(reason ?? ""));
      });
    },
    sleep(name, duration) {
      return new Fx(async () => {
        assertUniqueName(name);
        if (Object.prototype.hasOwnProperty.call(journal, name)) {
          events.push({ type: "sleep", name, replayed: true, duration });
          return;
        }
        journal[name] = { kind: "sleep", outcome: "done" };
        events.push({ type: "sleep", name, replayed: false, duration });
      });
    },
    within(pool, opts, body) {
      checkOptions("within", opts, ["limit"], ["limit"]);
      return body;
    },
    start(def, payload, opts) {
      checkOptions("start", opts, ["key", "subject"], ["key"]);
      return new Fx(async () => {
        if (inStepDepth === 0) throw new HarnessError("start() called outside a step");
        if (config.failStart) throw new Error(config.failStart);
        if (![...registeredWorkflows.values()].includes(def)) {
          throw new HarnessError("start: pass the definition that workflow() returned");
        }
        validateSchema(def.opts.payload, payload, `start(${def.name}).payload`);
        startedRuns.push({ workflow: def.name, key: opts.key, payload: structuredClone(payload) });
        return { runId: `started:${opts.key}` };
      });
    },
    pullRequests: {
      wait: pullRequestsWait,
      read() {
        throw new HarnessError("pullRequests.read is not scripted in this harness");
      },
      list() {
        throw new HarnessError("pullRequests.list is not scripted in this harness");
      },
      comment() {
        throw new HarnessError("pullRequests.comment is not scripted in this harness");
      },
      act() {
        throw new HarnessError("pullRequests.act is not scripted in this harness");
      },
    },
    issues: {
      list() {
        throw new HarnessError("issues.list is not scripted in this harness");
      },
    },
    Tick: Schema.Struct({ scheduledAt: Schema.String }),
    WebhookRequest: Schema.Struct({
      method: Schema.String,
      headers: Schema.Record(Schema.String, Schema.String),
      query: Schema.String,
      body: Schema.String,
    }),
    Issue: Schema.Struct({ key: Schema.String, title: Schema.String, url: Schema.String }),
    IssueDetail: Schema.Struct({ key: Schema.String, title: Schema.String, url: Schema.String }),
    PullRequest: Schema.Struct({ url: Schema.String }),
    PullRequestStanding: Schema.Struct({
      state: Schema.String,
      checks: Schema.String,
      mergeability: Schema.String,
      url: Schema.String,
    }),
  };

  globalThis.T3 = T3;
  globalThis.Effect = Effect;
  globalThis.Schema = Schema;
  globalThis.Option = Option;
  globalThis.Duration = Duration;
  globalThis.Schedule = Schedule;

  const emit = (result, exitCode = 0) => {
    const out = {
      ...result,
      journal,
      events,
      questions: recordedQuestions,
      agents: recordedAgents,
      prWaits: recordedPrWaits,
      titles: recordedTitles,
      subjects: recordedSubjects,
      tags: recordedTags,
      started: startedRuns,
      unusedScripted: {
        agents: scriptedAgents.filter((a) => !a._used).length,
        questions: scriptedQuestions.filter((q) => !q._used).length,
        prWaits: scriptedPrWaits.filter((w) => !w._used).length,
      },
    };
    // Not process.stdout.write: process.exit would cut a long result off in the pipe.
    writeFileSync(1, JSON.stringify(out, null, 2) + "\n");
    process.exit(exitCode);
  };

  try {
    await import(pathToFileURL(workflowFile).href);
  } catch (err) {
    emit({ outcome: "load_error", error: err instanceof Error ? err.stack || err.message : String(err) }, 1);
  }

  const targetName = config.workflowName;
  const matching = [...registeredWorkflows.values()]
    .filter((d) => !targetName || d.name === targetName)
    .sort((a, b) => b.opts.version - a.opts.version);
  if (matching.length === 0) {
    emit({ outcome: "harness_error", error: `Workflow "${targetName}" was not registered by ${workflowFile}` }, 1);
  }
  const def = matching[0];

  try {
    validateSchema(def.opts.payload, config.payload, "payload");
  } catch (err) {
    emit({ outcome: "harness_error", error: `Payload validation failed: ${err.message}` }, 1);
  }

  try {
    const value = await runEffect(def.body(config.payload, { id: runId }));
    if (def.opts.returns !== undefined) {
      validateSchema(def.opts.returns, value, "workflow.returns");
    }
    emit({ outcome: "completed", value: value === undefined ? null : value }, 0);
  } catch (err) {
    if (err instanceof StopSignal) {
      emit({ outcome: "stopped", reason: err.reason }, 0);
    } else if (err instanceof SkipSignal) {
      emit({ outcome: "skipped", reason: err.reason }, 0);
    } else if (err instanceof CutOffSignal) {
      emit({ outcome: "cut_off", reason: err.message, stepName: err.stepName }, 0);
    } else if (err instanceof HarnessError) {
      emit({ outcome: "harness_error", error: err.message }, 1);
    } else if (err instanceof StepFailure) {
      emit({ outcome: "failed", error: err.message }, 0);
    } else {
      emit({ outcome: "failed", error: err instanceof Error ? err.stack || err.message : String(err) }, 0);
    }
  }
}

main();
