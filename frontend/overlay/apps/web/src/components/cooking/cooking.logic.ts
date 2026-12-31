// Every decision of the Cooking page. Type-only imports: tests load this file without T3.
import type { EnvironmentPullRequestEntry } from "@t3tools/client-runtime/pull-request-list-merge";
import type { EnvironmentThreadShell } from "@t3tools/client-runtime/state/shell";
import type { ThreadListStatus } from "@t3tools/client-runtime/state/thread-status";
import type { EnvironmentId } from "@t3tools/contracts/baseSchemas";
import type { PullRequestListResult } from "@t3tools/contracts/pullRequest";
import type { WorkflowQuestion, WorkflowRun } from "@t3tools/contracts/workflow";

const DAY_MS = 24 * 60 * 60 * 1000;

export const COOKING_GROUPS = ["needsYou", "running", "recent"] as const;
export type CookingGroup = (typeof COOKING_GROUPS)[number];

export const COOKING_SOURCES = ["workflow", "thread", "pullRequest"] as const;
export type CookingSource = (typeof COOKING_SOURCES)[number];

export type CookingStatus =
  | "question"
  | "paused"
  | "resuming"
  | "working"
  | "queued"
  | "waiting"
  | "approval"
  | "input"
  | "action"
  | "guest"
  | "failed"
  | "limited"
  | "done"
  | "stopped"
  | "skipped"
  | "cancelled"
  | "checksFailing"
  | "checksPending"
  | "checksPassing"
  | "open"
  | "merged"
  | "closed";

export type CookingTarget =
  | { readonly kind: "workflow"; readonly runId: string }
  | { readonly kind: "thread"; readonly threadId: EnvironmentThreadShell["id"] }
  | {
      readonly kind: "pullRequest";
      readonly projectId: EnvironmentPullRequestEntry["projectId"];
      readonly host: string;
      readonly repository: string;
      readonly number: number;
      readonly open: boolean;
    };

export interface CookingRow {
  readonly key: string;
  readonly source: CookingSource;
  readonly group: CookingGroup;
  readonly environmentId: EnvironmentId;
  readonly title: string;
  /** The project, repository or workflow it belongs to. Empty when it is not known. */
  readonly place: string;
  readonly status: CookingStatus;
  /** What the age counts from and the order goes by. */
  readonly since: string;
  readonly dependabot: boolean;
  readonly target: CookingTarget;
}

export interface CookingWorkflows {
  readonly environmentId: EnvironmentId;
  readonly runs: ReadonlyArray<
    {
      /** The project, repository or thread it is about. Empty when the workflow did not say. */
      readonly about: string;
    } & Pick<
      WorkflowRun,
      | "runId"
      | "workflow"
      | "title"
      | "status"
      | "resumesAt"
      | "parentRunId"
      | "startedAt"
      | "updatedAt"
      | "endedAt"
    >
  >;
  readonly questions: ReadonlyArray<
    Pick<WorkflowQuestion, "runId" | "name" | "request" | "askedAt">
  >;
}

export interface CookingThread {
  readonly shell: Pick<
    EnvironmentThreadShell,
    | "environmentId"
    | "id"
    | "title"
    | "updatedAt"
    | "archivedAt"
    | "deletedAt"
    | "settledOverride"
    | "latestRun"
    | "runtime"
  >;
  readonly project: string;
  /** What T3's own thread list says about it. */
  readonly status: ThreadListStatus;
  /** When the open request was made, if there is one. */
  readonly requestedAt: string | null;
  readonly snoozed: boolean;
  /** A subagent, a side chat or a workflow's step: T3 shows it under its parent. */
  readonly underParent: boolean;
}

export type CookingPullRequest = Pick<
  EnvironmentPullRequestEntry,
  | "projectId"
  | "host"
  | "repository"
  | "number"
  | "title"
  | "url"
  | "author"
  | "state"
  | "checksState"
  | "updatedAt"
  | "observedAt"
>;

/** One answer of one computer. Merged answers no longer tell whose they are, or how old. */
export interface CookingPullRequestRead {
  readonly environmentId: EnvironmentId;
  readonly state: "open" | "all";
  /** When the answer came, in milliseconds. */
  readonly observedAt: number;
  readonly result: Pick<PullRequestListResult, "truncated" | "nextCursors"> & {
    readonly entries: ReadonlyArray<CookingPullRequest>;
    readonly errors: ReadonlyArray<
      Pick<PullRequestListResult["errors"][number], "projectId" | "projectTitle" | "message">
    >;
    readonly providers: ReadonlyArray<
      Pick<PullRequestListResult["providers"][number], "host" | "configured" | "detail">
    >;
  };
}

export interface CookingInput {
  readonly now: number;
  readonly workflows: ReadonlyArray<CookingWorkflows>;
  readonly threads: ReadonlyArray<CookingThread>;
  readonly pullRequests: ReadonlyArray<CookingPullRequestRead>;
}

type Placement = Pick<CookingRow, "group" | "status" | "since">;

const isRecent = (at: string, now: number) => Date.parse(at) >= now - DAY_MS;

function placeRun(
  run: CookingWorkflows["runs"][number],
  askedAt: string | undefined,
  now: number,
): Placement | null {
  if (askedAt !== undefined) return { group: "needsYou", status: "question", since: askedAt };
  if (run.status === "paused" && run.resumesAt === null) {
    return { group: "needsYou", status: "paused", since: run.updatedAt };
  }
  // A run that another one started is a part of that one, unless it needs the owner itself.
  if (run.parentRunId !== null) return null;
  switch (run.status) {
    case "running":
      return { group: "running", status: "working", since: run.startedAt };
    case "waiting":
      return { group: "running", status: "waiting", since: run.startedAt };
    case "paused":
      return { group: "running", status: "resuming", since: run.startedAt };
    case "completed":
    case "stopped":
    case "skipped":
    case "cancelled": {
      const endedAt = run.endedAt ?? run.updatedAt;
      if (!isRecent(endedAt, now)) return null;
      const status = run.status === "completed" ? "done" : run.status;
      return { group: "recent", status, since: endedAt };
    }
  }
}

function questionTitle(question: CookingWorkflows["questions"][number]): string {
  const { request } = question;
  if (typeof request === "object" && request !== null && "title" in request) {
    if (typeof request.title === "string" && request.title.trim()) return request.title;
  }
  return question.name;
}

function workflowRows(
  { environmentId, runs, questions }: CookingWorkflows,
  now: number,
): CookingRow[] {
  const firstAsked = new Map<string, CookingWorkflows["questions"][number]>();
  for (const question of questions) {
    const held = firstAsked.get(question.runId);
    if (held === undefined || Date.parse(question.askedAt) < Date.parse(held.askedAt)) {
      firstAsked.set(question.runId, question);
    }
  }
  const row = (runId: string, title: string, place: string, placement: Placement): CookingRow => ({
    ...placement,
    key: `workflow:${environmentId}:${runId}`,
    source: "workflow",
    environmentId,
    title,
    place,
    dependabot: false,
    target: { kind: "workflow", runId },
  });
  const listed = new Set(runs.map((run) => run.runId));
  return [
    ...runs.flatMap((run) => {
      const placement = placeRun(run, firstAsked.get(run.runId)?.askedAt, now);
      return placement === null
        ? []
        : [
            row(
              run.runId,
              run.title || run.workflow,
              run.about === "" ? run.workflow : `${run.workflow} · ${run.about}`,
              placement,
            ),
          ];
    }),
    // The list can leave a run out and still name its question.
    ...[...firstAsked.values()]
      .filter((question) => !listed.has(question.runId))
      .map((question) =>
        row(question.runId, questionTitle(question), "", {
          group: "needsYou",
          status: "question",
          since: question.askedAt,
        }),
      ),
  ];
}

function placeThread({ shell, status, requestedAt }: CookingThread, now: number): Placement | null {
  const { latestRun, runtime, updatedAt } = shell;
  const endedAt = latestRun?.completedAt ?? updatedAt;
  const needsYou = (word: CookingStatus): Placement => ({
    group: "needsYou",
    status: word,
    since: requestedAt ?? endedAt,
  });
  const running = (word: CookingStatus): Placement => ({
    group: "running",
    status: word,
    since:
      runtime?.activityStartedAt ?? latestRun?.startedAt ?? latestRun?.requestedAt ?? updatedAt,
  });
  switch (status) {
    case "approval":
    case "input":
    case "action":
      return needsYou(status);
    case "request":
      return needsYou("guest");
    case "failed":
    case "limited":
      return { group: "needsYou", status, since: endedAt };
    case "preparing":
    case "working":
      return running(runtime?.status === "queued" ? "queued" : "working");
    case "waiting":
      return running("waiting");
    // Its computer is away, so what it does now is not known. The page says that for the computer.
    case "connecting":
    case "reconnecting":
    case "offline":
      return null;
    case "ready":
      if (latestRun === null) return null;
      // T3 calls a failure that was looked at ready. It still waits for the owner here.
      if (latestRun.status === "failed") {
        return { group: "needsYou", status: "failed", since: endedAt };
      }
      if (latestRun.completedAt === null || !isRecent(latestRun.completedAt, now)) return null;
      return {
        group: "recent",
        status: latestRun.status === "completed" ? "done" : "stopped",
        since: latestRun.completedAt,
      };
  }
}

function threadRow(thread: CookingThread, now: number): CookingRow[] {
  const { shell } = thread;
  if (
    thread.snoozed ||
    thread.underParent ||
    shell.archivedAt !== null ||
    shell.deletedAt !== null ||
    shell.settledOverride === "settled"
  ) {
    return [];
  }
  const placement = placeThread(thread, now);
  if (placement === null) return [];
  return [
    {
      ...placement,
      key: `thread:${shell.environmentId}:${shell.id}`,
      source: "thread",
      environmentId: shell.environmentId,
      title: shell.title,
      place: thread.project,
      dependabot: false,
      target: { kind: "thread", threadId: shell.id },
    },
  ];
}

function placePullRequest(entry: CookingPullRequest, now: number): Placement | null {
  const since = entry.updatedAt;
  if (entry.state === "open" && entry.checksState === "failing") {
    return { group: "needsYou", status: "checksFailing", since };
  }
  if (entry.state === "open" && entry.checksState === "pending") {
    return { group: "running", status: "checksPending", since };
  }
  if (!isRecent(since, now)) return null;
  if (entry.state !== "open") return { group: "recent", status: entry.state, since };
  return {
    group: "recent",
    status: entry.checksState === "passing" ? "checksPassing" : "open",
    since,
  };
}

const isDependabot = (login: string | undefined) =>
  login !== undefined && /^(app\/)?dependabot(\[bot\])?$/i.test(login);

interface ReadPullRequest {
  readonly read: CookingPullRequestRead;
  readonly entry: CookingPullRequest;
}

function isNewer(next: ReadPullRequest, held: ReadPullRequest): boolean {
  const age = Date.parse(next.entry.updatedAt) - Date.parse(held.entry.updatedAt);
  if (age !== 0) return age > 0;
  // A check that ends does not change `updatedAt`. One server's own stamps are right even when
  // an answer came late. Clocks of two servers can differ, and older servers have no stamps.
  const [nextAt, heldAt] = [next.entry.observedAt, held.entry.observedAt];
  const sameClock = next.read.environmentId === held.read.environmentId;
  return sameClock && nextAt !== undefined && heldAt !== undefined
    ? nextAt > heldAt
    : next.read.observedAt > held.read.observedAt;
}

function pullRequestRows(reads: ReadonlyArray<CookingPullRequestRead>, now: number): CookingRow[] {
  // The open and the latest pull requests are two reads, so one can be in both.
  const newest = new Map<string, ReadPullRequest>();
  for (const read of reads) {
    for (const entry of read.result.entries) {
      const held = newest.get(entry.url);
      if (held === undefined || isNewer({ read, entry }, held)) {
        newest.set(entry.url, { read, entry });
      }
    }
  }
  return [...newest.values()].flatMap(({ read: { environmentId }, entry }) => {
    const placement = placePullRequest(entry, now);
    if (placement === null) return [];
    const { projectId, host, repository, number } = entry;
    return [
      {
        ...placement,
        key: `pullRequest:${entry.url}`,
        source: "pullRequest" as const,
        environmentId,
        title: entry.title,
        place: `${repository} #${number}`,
        dependabot: isDependabot(entry.author?.login),
        target: {
          kind: "pullRequest" as const,
          projectId,
          host,
          repository,
          number,
          open: entry.state === "open",
        },
      },
    ];
  });
}

/** One row for each item that belongs on the page, in the order of its group. */
export function cookingRows(input: CookingInput): ReadonlyArray<CookingRow> {
  const rows = [
    ...input.workflows.flatMap((workflows) => workflowRows(workflows, input.now)),
    ...input.threads.flatMap((thread) => threadRow(thread, input.now)),
    ...pullRequestRows(input.pullRequests, input.now),
  ];
  return rows.sort((left, right) => {
    if (left.group !== right.group) {
      return COOKING_GROUPS.indexOf(left.group) - COOKING_GROUPS.indexOf(right.group);
    }
    // What has waited longest for the owner is first. The rest is newest first.
    const age = Date.parse(left.since) - Date.parse(right.since);
    const order = left.group === "needsYou" ? age : -age;
    return order || (left.key < right.key ? -1 : 1);
  });
}

/** "partial": it answered, but not with everything that could belong on the page. */
export type CookingSourceState = "ready" | "loading" | "off" | "partial" | "error";

/** Where one source of one computer stands. A computer that is not connected has no source. */
export interface CookingSourceReport {
  readonly source: CookingSource | "environment";
  /** Null for a report about every computer. */
  readonly environmentId: EnvironmentId | null;
  readonly state: CookingSourceState;
  readonly message?: string | undefined;
}

/** Whether every repository with more pull requests has already shown one from before the last day. */
function reachesPastRecent(
  { entries, nextCursors }: CookingPullRequestRead["result"],
  now: number,
): boolean {
  const past = new Set(
    entries
      .filter((entry) => !isRecent(entry.updatedAt, now))
      .map((entry) => `${entry.host} ${entry.repository}`.toLowerCase()),
  );
  const cut = Object.keys(nextCursors);
  // Without a cursor the answer does not say which repository was cut.
  return cut.length > 0 && cut.every((repository) => past.has(repository.toLowerCase()));
}

/** What the answers about pull requests leave out, for each computer. */
export function pullRequestGaps(
  reads: ReadonlyArray<CookingPullRequestRead>,
  now: number,
): ReadonlyArray<CookingSourceReport> {
  const source = "pullRequest";
  const gaps = new Map<string, CookingSourceReport>();
  for (const { environmentId, state, result } of reads) {
    for (const { projectId, projectTitle, message } of result.errors) {
      gaps.set(JSON.stringify(["error", environmentId, projectId]), {
        source,
        environmentId,
        state: "error",
        message: `${projectTitle}: ${message}`,
      });
    }
    for (const { configured, host, detail } of result.providers) {
      if (configured) continue;
      gaps.set(JSON.stringify(["off", environmentId, host]), {
        source,
        environmentId,
        state: "off",
        message: detail === null ? host : `${host}: ${detail}`,
      });
    }
    if (result.truncated && !(state === "all" && reachesPastRecent(result, now))) {
      gaps.set(JSON.stringify(["partial", environmentId]), {
        source,
        environmentId,
        state: "partial",
      });
    }
  }
  return [...gaps.values()];
}

export interface CookingFilter {
  readonly text: string;
  /** Null for all sources. */
  readonly source: CookingSource | null;
  readonly dependabot: boolean;
}

export interface CookingView {
  readonly groups: ReadonlyArray<{
    readonly group: CookingGroup;
    readonly rows: ReadonlyArray<CookingRow>;
    /**
     * Why there is no row: the filters hide them, a source has not told everything, or there
     * really is nothing. Null when there are rows.
     */
    readonly empty: "filtered" | "unknown" | "nothing" | null;
  }>;
  /** The sources that have something to say. Those that are ready do not. */
  readonly notices: ReadonlyArray<CookingSourceReport>;
  readonly dependabotCount: number;
}

export function cookingView(
  rows: ReadonlyArray<CookingRow>,
  reports: ReadonlyArray<CookingSourceReport>,
  filter: CookingFilter,
): CookingView {
  const words = filter.text.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = rows.filter((row) => {
    if (row.dependabot && !filter.dependabot) return false;
    if (filter.source !== null && row.source !== filter.source) return false;
    const text = `${row.title} ${row.place}`.toLowerCase();
    return words.every((word) => text.includes(word));
  });
  const complete = reports.length > 0 && reports.every((report) => report.state === "ready");
  return {
    groups: COOKING_GROUPS.map((group) => {
      const inGroup = shown.filter((row) => row.group === group);
      const empty =
        inGroup.length > 0
          ? null
          : rows.some((row) => row.group === group)
            ? "filtered"
            : complete
              ? "nothing"
              : "unknown";
      return { group, rows: inGroup, empty };
    }),
    notices: reports.filter((report) => report.state !== "ready"),
    dependabotCount: rows.filter((row) => row.dependabot).length,
  };
}
