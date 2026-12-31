import { useAtomValue } from "@effect/atom-react";
import {
  rememberPullRequestHosts,
  type PullRequestHostRead,
} from "@t3tools/client-runtime/pull-request-list-merge";
import { pullRequestHostAnswer } from "@t3tools/client-runtime/state/pull-requests";
import { effectiveSnoozed } from "@t3tools/client-runtime/state/thread-settled";
import { resolveThreadListRowStatus } from "@t3tools/client-runtime/state/thread-status";
import { isShownUnderParent } from "@t3tools/client-runtime/state/threads";
import {
  workflowReferenceIssue,
  workflowReferenceLabel,
  workflowReferencePullRequest,
  workflowReferenceThreadId,
} from "@t3tools/client-runtime/workflows";
import type { EnvironmentId } from "@t3tools/contracts/baseSchemas";
import type { PullRequestListInput } from "@t3tools/contracts/pullRequest";
import type { WorkflowRunSubject } from "@t3tools/contracts/workflow";
import * as DateTime from "effect/DateTime";
import * as Option from "effect/Option";
import * as AsyncResult from "effect/reactivity/AsyncResult";
import * as Atom from "effect/reactivity/Atom";
import { useMessages } from "gt-react";
import { useState } from "react";

import { useLiveRefresh } from "../../hooks/useLiveRefresh";
import { useNowMinute } from "../../hooks/useNowMinute";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { useDelegatedUnderParent, useProjects, useQuietThreadShells } from "../../state/entities";
import { useEnvironments } from "../../state/environments";
import {
  type EnvironmentQueryTarget,
  type MergedPullRequestListView,
  observeFailedPullRequestList,
  pullRequestEnvironment,
  usePullRequestHostList,
} from "../../state/pullRequests";
import { formatEnvironmentQueryError } from "../../state/query";
import { serverEnvironment } from "../../state/server";
import { environmentShell } from "../../state/shell";
import { usePullRequestScope } from "../pullRequest/usePullRequestListView";
import {
  cookingRows,
  pullRequestGaps,
  type CookingPullRequestRead,
  type CookingRow,
  type CookingSourceReport,
} from "./cooking.logic";

/** As many as T3's own pull requests page asks for, so both pages share one read. */
const PULL_REQUEST_LIMIT = 99;

const shellsAtom = Atom.family((environmentIdsKey: string) =>
  Atom.make((get) =>
    (JSON.parse(environmentIdsKey) as EnvironmentId[]).map((environmentId) => {
      const { status, error, snapshot } = get(environmentShell.stateValueAtom(environmentId));
      return {
        environmentId,
        failed: Option.isSome(error),
        live: status === "live" && Option.isSome(snapshot),
      };
    }),
  ),
);

/** The answers behind T3's merged list, which `usePullRequestHostList` loads and refreshes. */
const pullRequestReadsAtom = Atom.family((targetsKey: string) =>
  Atom.make((get) =>
    (JSON.parse(targetsKey) as EnvironmentQueryTarget<PullRequestListInput>[]).flatMap(
      (target): CookingPullRequestRead[] => {
        const answer = get(pullRequestHostAnswer(pullRequestEnvironment.list(target)));
        // After a failure T3 still shows the answer before it. The failure can say why.
        const success = AsyncResult.isFailure(answer)
          ? Option.getOrNull(answer.previousSuccess)
          : AsyncResult.isSuccess(answer)
            ? answer
            : null;
        const failed = AsyncResult.isFailure(answer)
          ? observeFailedPullRequestList(answer)
          : undefined;
        const result = success?.value ?? failed?.value;
        if (result === undefined) return [];
        return [
          {
            environmentId: target.environmentId,
            state: target.input.state === "open" ? "open" : "all",
            observedAt: success?.timestamp ?? failed?.observedAt ?? 0,
            result:
              failed === undefined
                ? result
                : { ...result, providers: failed.value.providers, errors: failed.value.errors },
          },
        ];
      },
    ),
  ),
);

function subjectPlace(
  subject: WorkflowRunSubject | undefined,
  threadProject: (threadId: string) => string | undefined,
): string {
  if (subject === undefined) return "";
  const pullRequest = workflowReferencePullRequest(subject);
  if (pullRequest !== null) return `${pullRequest.repository} #${pullRequest.number}`;
  const issue = workflowReferenceIssue(subject);
  if (issue !== null) return `${issue.scope} ${workflowReferenceLabel(subject)}`;
  const threadId = workflowReferenceThreadId(subject);
  // A thread's project says more here than the thread's own title.
  if (threadId !== null) return threadProject(threadId) || subject.title;
  return workflowReferenceLabel(subject);
}

function pullRequestReports(
  open: MergedPullRequestListView,
  latest: MergedPullRequestListView,
  reads: ReadonlyArray<CookingPullRequestRead>,
  starting: boolean,
  now: number,
): CookingSourceReport[] {
  const source = "pullRequest";
  const reports: CookingSourceReport[] = [];
  const failed = new Set(
    [...open.failed, ...latest.failed].map(({ environmentId }) => environmentId),
  );
  for (const environmentId of failed) {
    const error = [open.error, latest.error].find(
      (candidate) => candidate?.environmentId === environmentId,
    );
    reports.push({ source, environmentId, state: "error", message: error?.message });
  }
  if (starting || open.awaitingFirstAnswer || latest.awaitingFirstAnswer) {
    reports.push({ source, environmentId: null, state: "loading" });
  }
  reports.push(...pullRequestGaps(reads, now));
  return reports.length === 0 ? [{ source, environmentId: null, state: "ready" }] : reports;
}

export interface Cooking {
  readonly rows: ReadonlyArray<CookingRow>;
  readonly reports: ReadonlyArray<CookingSourceReport>;
  /** Labels to tell computers apart. Empty when there is only one. */
  readonly environmentLabels: ReadonlyMap<EnvironmentId, string>;
  /** Reads the sources again that failed. */
  readonly retry: () => void;
}

/** What T3 already keeps about runs, threads and pull requests, of every connected computer. */
export function useCooking(): Cooking {
  const m = useMessages();
  const now = Date.parse(`${useNowMinute()}:00.000Z`);
  const { isReady, environments: known } = useEnvironments();
  const environments = known.filter((environment) => environment.entry.enabled);
  const connected = environments.filter(
    (environment) => environment.connection.phase === "connected",
  );
  const connectedIds = new Set(connected.map((environment) => environment.environmentId));

  const workflowIds = connected
    .filter((environment) => environment.serverConfig?.settings.workflowsEnabled === true)
    .map((environment) => environment.environmentId);
  const live = useAtomValue(serverEnvironment.workflowsLiveAcross(JSON.stringify(workflowIds)));

  const shells = useQuietThreadShells();
  const shellStates = useAtomValue(shellsAtom(JSON.stringify([...connectedIds])));
  const underParent = useDelegatedUnderParent();
  const projectTitles = new Map(
    useProjects().map((project) => [`${project.environmentId}:${project.id}`, project.title]),
  );

  const [hostReads, setHostReads] = useState<ReadonlyMap<EnvironmentId, PullRequestHostRead>>(
    () => new Map(),
  );
  const { environmentQueries, projectsKnown } = usePullRequestScope(
    { involvement: "all", state: "open" },
    hostReads,
  );
  const targetsFor = (state: PullRequestListInput["state"]) =>
    environmentQueries
      .filter(({ environmentId }) => connectedIds.has(environmentId))
      .map(({ environmentId, projectIds }) => ({
        environmentId,
        input: {
          state,
          involvement: "all",
          limit: PULL_REQUEST_LIMIT,
          ...(projectIds ? { projectIds } : {}),
        } satisfies PullRequestListInput,
      }));
  const openTargets = targetsFor("open");
  const latestTargets = targetsFor("all");
  const openPullRequests = usePullRequestHostList(openTargets);
  const latestPullRequests = usePullRequestHostList(latestTargets);
  const pullRequestReads = useAtomValue(
    pullRequestReadsAtom(JSON.stringify([...openTargets, ...latestTargets])),
  );
  const observedHosts = rememberPullRequestHosts(
    rememberPullRequestHosts(hostReads, openPullRequests.observations),
    latestPullRequests.observations,
  );
  if (observedHosts !== hostReads) setHostReads(observedHosts);
  useLiveRefresh(
    () => {
      openPullRequests.refresh();
      latestPullRequests.refresh();
    },
    { enabled: connected.length > 0, key: "cooking" },
  );

  const threadProjects = new Map(
    shells.map((shell) => [
      `${shell.environmentId}:${shell.id}`,
      projectTitles.get(`${shell.environmentId}:${shell.projectId}`),
    ]),
  );
  const nowIso = new Date(now).toISOString();
  const rows = cookingRows({
    now,
    workflows: live.flatMap(({ environmentId, result }) => {
      const snapshot = Option.getOrNull(AsyncResult.value(result));
      return snapshot === null
        ? []
        : [
            {
              environmentId,
              runs: snapshot.runs.map((run) => ({
                ...run,
                about: subjectPlace(run.subject, (threadId) =>
                  threadProjects.get(`${environmentId}:${threadId}`),
                ),
              })),
              questions: snapshot.questions,
            },
          ];
    }),
    threads: shells
      .filter((shell) => connectedIds.has(shell.environmentId))
      .map((shell) => {
        const request = shell.source.pendingRuntimeRequest;
        return {
          shell,
          project: projectTitles.get(`${shell.environmentId}:${shell.projectId}`) ?? "",
          status: resolveThreadListRowStatus(shell),
          requestedAt:
            shell.pendingUserInputAt ??
            (request === null ? null : DateTime.formatIso(request.createdAt)),
          snoozed: effectiveSnoozed(shell, { now: nowIso }),
          underParent: isShownUnderParent(
            { environmentId: shell.environmentId, threadId: shell.id },
            shell.lineage,
            underParent,
          ),
        };
      }),
    pullRequests: pullRequestReads,
  });

  const reports: CookingSourceReport[] = isReady
    ? []
    : [{ source: "environment", environmentId: null, state: "loading" }];
  for (const { environmentId, connection } of environments) {
    if (connection.phase === "connected") continue;
    const starting = connection.phase === "connecting" || connection.phase === "available";
    reports.push({
      source: "environment",
      environmentId,
      state: starting ? "loading" : "error",
    });
  }
  for (const { environmentId, serverConfig } of connected) {
    const source = "workflow";
    const result = live.find((entry) => entry.environmentId === environmentId)?.result;
    if (serverConfig === null) reports.push({ source, environmentId, state: "loading" });
    else if (result === undefined) reports.push({ source, environmentId, state: "off" });
    else if (result._tag === "Failure") {
      const message = formatEnvironmentQueryError(result.cause, m);
      reports.push({ source, environmentId, state: "error", message });
    } else if (result._tag === "Initial") {
      reports.push({ source, environmentId, state: "loading" });
    } else {
      const state = result.value.unlisted === undefined ? "ready" : "partial";
      reports.push({ source, environmentId, state });
    }
  }
  for (const { environmentId, failed, live: isLive } of shellStates) {
    const state = failed ? "error" : isLive ? "ready" : "loading";
    reports.push({ source: "thread", environmentId, state });
  }
  if (connected.length > 0) {
    // What to ask for is known only once every computer has sent its settings and projects.
    const starting =
      !projectsKnown || connected.some((environment) => environment.serverConfig === null);
    reports.push(
      ...pullRequestReports(openPullRequests, latestPullRequests, pullRequestReads, starting, now),
    );
  }

  return {
    rows,
    reports,
    environmentLabels: new Map(
      environments.length > 1
        ? environments.map((environment) => [environment.environmentId, environment.label])
        : [],
    ),
    retry: () => {
      openPullRequests.retry();
      latestPullRequests.retry();
      for (const { environmentId, result } of live) {
        if (result._tag !== "Failure") continue;
        appAtomRegistry.refresh(serverEnvironment.workflowsLive({ environmentId, input: {} }));
      }
    },
  };
}
