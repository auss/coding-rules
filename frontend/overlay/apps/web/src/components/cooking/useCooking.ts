import { useAtomValue } from "@effect/atom-react";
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
import type { WorkflowRunSubject } from "@t3tools/contracts/workflow";
import * as DateTime from "effect/DateTime";
import * as Option from "effect/Option";
import * as AsyncResult from "effect/reactivity/AsyncResult";
import * as Atom from "effect/reactivity/Atom";
import { useMessages } from "gt-react";

import { useNowMinute } from "../../hooks/useNowMinute";
import { appAtomRegistry } from "../../rpc/atomRegistry";
import { useDelegatedUnderParent, useProjects, useQuietThreadShells } from "../../state/entities";
import { useEnvironments } from "../../state/environments";
import { formatEnvironmentQueryError } from "../../state/query";
import { serverEnvironment } from "../../state/server";
import { environmentShell } from "../../state/shell";
import {
  cookingRows,
  type CookingRow,
  type CookingSourceReport,
} from "./cooking.logic";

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

export interface Cooking {
  readonly rows: ReadonlyArray<CookingRow>;
  readonly reports: ReadonlyArray<CookingSourceReport>;
  /** Labels to tell computers apart. Empty when there is only one. */
  readonly environmentLabels: ReadonlyMap<EnvironmentId, string>;
  /** Reads workflow sources again that failed. */
  readonly retry: () => void;
}

/** What T3 already keeps about runs and threads, of every connected computer. */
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

  return {
    rows,
    reports,
    environmentLabels: new Map(
      environments.length > 1
        ? environments.map((environment) => [environment.environmentId, environment.label])
        : [],
    ),
    retry: () => {
      for (const { environmentId, result } of live) {
        if (result._tag !== "Failure") continue;
        appAtomRegistry.refresh(serverEnvironment.workflowsLive({ environmentId, input: {} }));
      }
    },
  };
}