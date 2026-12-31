import type { EnvironmentId } from "@t3tools/contracts/baseSchemas";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { msg, T, useGT, useMessages } from "gt-react";
import { MessageSquareIcon, WorkflowIcon, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { isElectron } from "../../env";
import { isEditableFocused } from "../../lib/editableFocus";
import { cn } from "../../lib/utils";
import { workspaceAreaProps } from "../../lib/workspaceFocus";
import { registerCommands } from "../../shortcuts/dispatcher";
import { textDirection } from "../../textDirection";
import { TYPE_TO_FOCUS_FLOATING_LAYER_SELECTOR } from "../chat/composerFocusRedirect";
import { PullRequestSearchInput } from "../pullRequest/PullRequestListFilters";
import { PullRequestGlyph } from "../pullRequest/pullRequestIcons";
import { RelativeTime } from "../RelativeTime";
import { Button } from "../ui/button";
import { Separator } from "../ui/separator";
import { SidebarInset } from "../ui/sidebar";
import { Spinner } from "../ui/spinner";
import { ToggleGroup, ToggleGroupItem } from "../ui/toggle-group";
import { WorkspaceBreadcrumb, WorkspaceBreadcrumbItem } from "../WorkspaceBreadcrumb";
import { WorkspacePageHeader } from "../WorkspacePageHeader";
import {
  COOKING_SOURCES,
  cookingView,
  type CookingGroup,
  type CookingRow,
  type CookingSource,
  type CookingSourceReport,
  type CookingStatus,
  type CookingView,
} from "./cooking.logic";
import { useCooking } from "./useCooking";

export interface CookingSearch {
  readonly q?: string | undefined;
  readonly source?: CookingSource | undefined;
  readonly dependabot?: true | undefined;
}

const SOURCE_ICON: Record<CookingSource, LucideIcon> = {
  workflow: WorkflowIcon,
  thread: MessageSquareIcon,
  pullRequest: PullRequestGlyph.pullRequest,
};

const SOURCE_NAME = {
  workflow: msg({ context: "what a row is" })`Workflow`,
  thread: msg({ context: "what a row is" })`Thread`,
  pullRequest: msg({ context: "what a row is" })`Pull request`,
} as const satisfies Record<CookingSource, unknown>;

const SOURCE_FILTER = {
  workflow: msg({ context: "filter by source" })`Workflows`,
  thread: msg({ context: "filter by source" })`Threads`,
  pullRequest: msg({ context: "filter by source" })`Pull requests`,
} as const satisfies Record<CookingSource, unknown>;

const GROUP_NAME = {
  needsYou: msg({ context: "group of work that waits on the user" })`Needs you`,
  running: msg({ context: "group of work in progress" })`Running`,
  recent: msg({ context: "group of work that ended lately" })`Recent`,
} as const satisfies Record<CookingGroup, unknown>;

const NOTHING = {
  needsYou: msg("Nothing needs you."),
  running: msg("Nothing is running."),
  recent: msg("Nothing ended in the last 24 hours."),
} as const satisfies Record<CookingGroup, unknown>;

const ASKS = "text-warning-foreground";
const FAILED = "text-destructive-foreground";
const WORKS = "text-foreground";
const QUIET = "text-muted-foreground";

const STATUS = {
  question: { word: msg("Has a question"), tone: ASKS },
  paused: { word: msg({ context: "workflow run status" })`Paused`, tone: FAILED },
  resuming: { word: msg("Paused, resumes by itself"), tone: QUIET },
  working: { word: msg("Working"), tone: WORKS },
  queued: { word: msg("Queued"), tone: QUIET },
  waiting: { word: msg("Waiting"), tone: QUIET },
  approval: { word: msg("Needs approval"), tone: ASKS },
  input: { word: msg("Needs your input"), tone: ASKS },
  action: { word: msg("Waits for your action"), tone: ASKS },
  guest: { word: msg("Guest Request"), tone: ASKS },
  failed: { word: msg("Failed"), tone: FAILED },
  limited: { word: msg("Usage limit reached"), tone: FAILED },
  done: { word: msg("Done"), tone: QUIET },
  stopped: { word: msg("Stopped"), tone: QUIET },
  skipped: { word: msg({ context: "workflow run status" })`Skipped`, tone: QUIET },
  cancelled: { word: msg({ context: "workflow run status" })`Cancelled`, tone: QUIET },
  checksFailing: { word: msg("Checks failing"), tone: FAILED },
  checksPending: { word: msg("Checks running"), tone: WORKS },
  checksPassing: { word: msg("Checks passed"), tone: QUIET },
  open: { word: msg({ context: "pull request state" })`Open`, tone: QUIET },
  merged: { word: msg({ context: "pull request state" })`Merged`, tone: QUIET },
  closed: { word: msg({ context: "pull request state" })`Closed`, tone: QUIET },
} as const satisfies Record<CookingStatus, { word: unknown; tone: string }>;

/** Lets "/" move the focus to the filter for as long as the filter is on the page. */
function focusFilterOnSlash(container: HTMLDivElement) {
  return registerCommands(
    {},
    {
      onKeyDown: (event) => {
        if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return false;
        if (event.isComposing || isEditableFocused(event.target)) return false;
        if (document.querySelector(TYPE_TO_FOCUS_FLOATING_LAYER_SELECTOR) !== null) return false;
        const input = container.querySelector("input");
        if (!input) return false;
        event.preventDefault();
        input.focus();
        input.select();
        return true;
      },
    },
  );
}

export function CookingPage() {
  const gt = useGT();
  const m = useMessages();
  const search = useSearch({ from: "/_chat/cooking" });
  const navigate = useNavigate({ from: "/cooking" });
  const { rows, reports, environmentLabels, retry } = useCooking();
  const source = search.source ?? null;
  const { groups, notices, dependabotCount } = cookingView(rows, reports, {
    text: search.q ?? "",
    source,
    dependabot: search.dependabot === true,
  });
  const update = (patch: CookingSearch) =>
    void navigate({ search: (previous) => ({ ...previous, ...patch }), replace: true });

  return (
    <SidebarInset
      {...workspaceAreaProps("cooking", 1)}
      className="h-dvh min-h-0 overflow-hidden overscroll-y-none"
    >
      <WorkspacePageHeader electron={isElectron} className="border-b">
        <WorkspaceBreadcrumb ariaLabel={gt`Cooking breadcrumb`} className="flex-1">
          <WorkspaceBreadcrumbItem current>
            <h1 className="truncate">
              <T context="page title, all work in progress">Cooking</T>
            </h1>
          </WorkspaceBreadcrumbItem>
        </WorkspaceBreadcrumb>
      </WorkspacePageHeader>
      <div className="scrollbar-gutter-both min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-4xl space-y-5 px-3 py-4 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <div ref={focusFilterOnSlash} className="flex min-w-0 grow basis-64">
              <PullRequestSearchInput
                value={search.q ?? ""}
                label={gt`Filter by title or project`}
                placeholder={gt`Filter by title or project ( / )`}
                onChange={(q) => update({ q: q || undefined })}
                onSubmit={() => undefined}
              />
            </div>
            <ToggleGroup
              aria-label={gt`Which source to show`}
              value={[source ?? "all"]}
              onValueChange={([next]) => {
                // A press on the pressed one gives no value, and one is always on.
                if (next === undefined) return;
                update({ source: COOKING_SOURCES.find((candidate) => candidate === next) });
              }}
            >
              <ToggleGroupItem value="all">
                <T context="filter by source">All</T>
              </ToggleGroupItem>
              {COOKING_SOURCES.map((candidate) => (
                <ToggleGroupItem key={candidate} value={candidate}>
                  {m(SOURCE_FILTER[candidate])}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
            {dependabotCount === 0 && !search.dependabot ? null : (
              <ToggleGroup
                aria-label={gt`Hidden pull requests`}
                value={search.dependabot ? ["dependabot"] : []}
                onValueChange={([next]) => update({ dependabot: next ? true : undefined })}
              >
                <ToggleGroupItem value="dependabot">
                  {gt`Show Dependabot (${{ count: dependabotCount }})`}
                </ToggleGroupItem>
              </ToggleGroup>
            )}
          </div>
          <SourceNotices notices={notices} environmentLabels={environmentLabels} onRetry={retry} />
          {groups.map((group) => (
            <CookingGroupSection
              key={group.group}
              {...group}
              environmentLabels={environmentLabels}
            />
          ))}
        </div>
      </div>
    </SidebarInset>
  );
}

function CookingGroupSection({
  group,
  rows,
  empty,
  environmentLabels,
}: CookingView["groups"][number] & {
  readonly environmentLabels: ReadonlyMap<EnvironmentId, string>;
}) {
  const gt = useGT();
  const m = useMessages();
  const headingId = `cooking-${group}`;
  return (
    <section aria-labelledby={headingId}>
      <div className="flex items-center gap-2 px-3 pb-1 text-xs font-medium text-muted-foreground">
        <h2 id={headingId} className="shrink-0">
          {m(GROUP_NAME[group])}
        </h2>
        {rows.length === 0 ? null : <span className="shrink-0 tabular-nums">{rows.length}</span>}
        <Separator className="min-w-2 flex-1" />
      </div>
      {empty === null ? (
        <ul>
          {rows.map((row) => (
            <li key={row.key}>
              <CookingRowLink
                row={row}
                environmentLabel={environmentLabels.get(row.environmentId) ?? null}
              />
            </li>
          ))}
        </ul>
      ) : (
        <p className="px-3 py-2 text-sm text-muted-foreground">
          {empty === "filtered"
            ? gt`Nothing here matches the filters.`
            : empty === "unknown"
              ? gt`Nothing here so far. Not every source has answered in full.`
              : m(NOTHING[group])}
        </p>
      )}
    </section>
  );
}

const ROW_CLASS =
  "flex min-w-0 items-start gap-2.5 rounded-md px-3 py-2 hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-inset focus-visible:outline-none";

function CookingRowLink({
  row,
  environmentLabel,
}: {
  readonly row: CookingRow;
  readonly environmentLabel: string | null;
}) {
  const { environmentId, target } = row;
  const content = <CookingRowContent row={row} environmentLabel={environmentLabel} />;
  switch (target.kind) {
    case "workflow":
      return (
        <Link
          to="/workflows"
          search={{ env: environmentId, run: target.runId }}
          className={ROW_CLASS}
        >
          {content}
        </Link>
      );
    case "thread":
      return (
        <Link
          to="/$environmentId/$threadId"
          params={{ environmentId, threadId: target.threadId }}
          className={ROW_CLASS}
        >
          {content}
        </Link>
      );
    case "pullRequest":
      return (
        <Link
          to="/pull-requests"
          search={{
            involvement: "all",
            state: target.open ? "open" : "all",
            repository: target.repository,
            number: target.number,
            selectedProjectId: target.projectId,
            selectedHost: target.host,
            selectedEnvironmentId: environmentId,
          }}
          className={ROW_CLASS}
        >
          {content}
        </Link>
      );
  }
}

function CookingRowContent({
  row,
  environmentLabel,
}: {
  readonly row: CookingRow;
  readonly environmentLabel: string | null;
}) {
  const m = useMessages();
  const Icon = SOURCE_ICON[row.source];
  const { word, tone } = STATUS[row.status];
  return (
    <>
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 items-baseline gap-3">
          <span dir={textDirection(row.title)} className="min-w-0 flex-1 truncate text-sm">
            {row.title}
          </span>
          <span className={cn("shrink-0 text-xs", tone)}>{m(word)}</span>
        </span>
        <span className="mt-0.5 flex min-w-0 items-baseline gap-3 text-xs text-muted-foreground">
          <span className="min-w-0 flex-1 truncate">
            {m(SOURCE_NAME[row.source])}
            {row.place === "" ? null : (
              <>
                {" · "}
                <bdi>{row.place}</bdi>
              </>
            )}
            {environmentLabel === null ? null : (
              <>
                {" · "}
                <bdi>{environmentLabel}</bdi>
              </>
            )}
          </span>
          <span className="shrink-0 whitespace-nowrap tabular-nums">
            <RelativeTime timestamp={row.since} />
          </span>
        </span>
      </span>
    </>
  );
}

function SourceNotices({
  notices,
  environmentLabels,
  onRetry,
}: {
  readonly notices: ReadonlyArray<CookingSourceReport>;
  readonly environmentLabels: ReadonlyMap<EnvironmentId, string>;
  readonly onRetry: () => void;
}) {
  if (notices.length === 0) return null;
  const canRetry = notices.some(
    (notice) =>
      notice.state === "error" && (notice.source === "workflow" || notice.source === "pullRequest"),
  );
  return (
    <div className="flex items-center gap-3 rounded-lg border px-3 py-2 text-xs">
      <ul role="status" className="min-w-0 flex-1 space-y-1">
        {notices.map((notice) => {
          const label =
            notice.environmentId === null ? undefined : environmentLabels.get(notice.environmentId);
          return (
            <li
              key={`${notice.source}:${notice.environmentId ?? ""}:${notice.state}:${notice.message ?? ""}`}
              className={cn(
                "flex min-w-0 items-start gap-1.5",
                notice.state === "error" ? FAILED : QUIET,
              )}
            >
              {notice.state === "loading" ? (
                <Spinner aria-hidden className="mt-0.5 size-3 shrink-0" />
              ) : null}
              <span className="min-w-0 wrap-anywhere">
                {label === undefined ? null : (
                  <>
                    <bdi>{label}</bdi>
                    {": "}
                  </>
                )}
                <NoticeText notice={notice} />
                {notice.message === undefined ? null : ` ${notice.message}`}
              </span>
            </li>
          );
        })}
      </ul>
      {canRetry ? (
        <Button size="xs" variant="outline" onClick={onRetry}>
          <T>Retry</T>
        </Button>
      ) : null}
    </div>
  );
}

function NoticeText({ notice }: { readonly notice: CookingSourceReport }): ReactNode {
  const { source, state } = notice;
  switch (source) {
    case "environment":
      return state === "loading" ? (
        <T>Connecting…</T>
      ) : (
        <T>This computer is not connected, so its work is not shown.</T>
      );
    case "workflow":
      switch (state) {
        case "loading":
          return <T>Loading workflow runs…</T>;
        case "off":
          return (
            <T>
              Workflows are off. Turn them on in{" "}
              <Link to="/settings/labs" className="underline underline-offset-2">
                Settings → Labs
              </Link>
              .
            </T>
          );
        case "partial":
          return <T>More runs wait for you than this list holds. See Workflows.</T>;
        default:
          return <T>Could not load workflow runs.</T>;
      }
    case "thread":
      return state === "loading" ? <T>Loading threads…</T> : <T>Could not load threads.</T>;
    case "pullRequest":
      switch (state) {
        case "loading":
          return <T>Loading pull requests…</T>;
        case "off":
          return <T>Pull requests are off, because T3 Code has no access to this host.</T>;
        case "partial":
          return <T>There are more pull requests than this list holds. See Pull requests.</T>;
        default:
          return <T>Could not load pull requests.</T>;
      }
  }
}
