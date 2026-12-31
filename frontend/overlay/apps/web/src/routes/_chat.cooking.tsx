import { createFileRoute } from "@tanstack/react-router";

import { COOKING_SOURCES } from "../components/cooking/cooking.logic";
import { CookingPage, type CookingSearch } from "../components/cooking/CookingPage";

const TEXT_MAX = 200;

export const Route = createFileRoute("/_chat/cooking")({
  // Always set, so an invalid value in the URL cannot fall through from the unvalidated search.
  validateSearch: (raw: Record<string, unknown>): CookingSearch => ({
    q: typeof raw.q === "string" && raw.q ? raw.q.slice(0, TEXT_MAX) : undefined,
    source: COOKING_SOURCES.find((source) => source === raw.source),
    dependabot: raw.dependabot === true ? true : undefined,
  }),
  component: CookingPage,
});
