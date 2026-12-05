import { CircleExclamationPoint } from "lucide-react";
import { isRouteErrorResponse, Link, useRouteError } from "react-router";

/** Shown when a page throws while rendering, or its chunk fails to load (e.g. after a deploy). */
export function RouteError() {
  const error = useRouteError();
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : error instanceof Error
      ? error.message
      : "Unknown error";
  const chunk = error instanceof Error && /dynamically imported module|Importing a module script/i.test(error.message);
  return (
    <div className="grid min-h-[50vh] place-items-center p-6">
      <div className="max-w-md rounded-xl border border-line bg-surface p-6 text-center">
        <CircleExclamationPoint className="mx-auto size-8 text-critical-ink" aria-hidden />
        <h1 className="mt-3 text-base font-semibold text-ink">
          {chunk ? "The dashboard was updated" : "This page failed to render"}
        </h1>
        <p className="mt-1 text-[13px] break-words text-ink-2">
          {chunk ? "Reload to get the new version." : message}
        </p>
        <div className="mt-4 flex justify-center gap-2">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="h-9 rounded-md bg-accent-strong px-3.5 text-[13px] font-medium text-white hover:bg-accent-hover"
          >
            Reload
          </button>
          <Link
            to="/"
            className="grid h-9 place-items-center rounded-md border border-line-strong bg-raised px-3.5 text-[13px] font-medium text-ink hover:bg-hover"
          >
            Go to Overview
          </Link>
        </div>
      </div>
    </div>
  );
}
