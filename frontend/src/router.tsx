import { createBrowserRouter, Link, useRouteError } from "react-router";
import { EmptyState, ErrorState, Loading } from "./components/feedback";
import { AuthPage } from "./features/auth/AuthPage";
import { HarnessLayout } from "./features/harness/HarnessLayout";
import { ReleasesPage } from "./features/harness/releases/ReleasesPage";
import { EvaluationsPage } from "./features/harness/evaluations/EvaluationsPage";
import { HarnessListPage } from "./features/harness/list/HarnessListPage";
import { PlaygroundPage } from "./features/harness/playground/PlaygroundPage";
import { RevisionsPage } from "./features/harness/revisions/RevisionsPage";
import { ReviewsPage } from "./features/reviews/ReviewsPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { TracesPage } from "./features/harness/traces/TracesPage";
import { HomeRedirect, RequireUser, WorkspaceRoute } from "./features/shell/AppShell";

function RouteError() {
  const error = useRouteError();
  return <ErrorState error={error} onRetry={() => window.location.reload()} />;
}

function NotFound() {
  return (
    <main className="page" id="main">
      <title>Page not found · Tyrantera</title>
      <EmptyState page title="Page not found" action={<Link className="button" to="/">Go to your workspace</Link>}>
        Check the address, or start from your harness list.
      </EmptyState>
    </main>
  );
}

export const router = createBrowserRouter([
  {
    errorElement: <RouteError />,
    hydrateFallbackElement: <Loading />,
    children: [
      { path: "/sign-in", element: <AuthPage mode="sign-in" /> },
      { path: "/sign-up", element: <AuthPage mode="sign-up" /> },
      {
        element: <RequireUser />,
        children: [
          { path: "/", element: <HomeRedirect /> },
          {
            path: "/w/:workspaceId",
            element: <WorkspaceRoute />,
            children: [
              { index: true, element: <HarnessListPage /> },
              { path: "reviews", element: <ReviewsPage /> },
              { path: "settings", element: <SettingsPage /> },
              {
                path: "fragments/:name?",
                // Its own chunk, because it brings in the code editor.
                lazy: async () => ({
                  Component: (await import("./features/fragments/FragmentsPage")).FragmentsPage,
                }),
              },
              {
                path: "h/:harnessId",
                element: <HarnessLayout />,
                children: [
                  {
                    path: "build/:module?",
                    // Its own chunk, because it brings in the code editor.
                    lazy: async () => ({
                      Component: (await import("./features/harness/builder/BuilderPage")).BuilderPage,
                    }),
                  },
                  { path: "playground", element: <PlaygroundPage /> },
                  { path: "evaluations/:evaluationId?", element: <EvaluationsPage /> },
                  { path: "traces/:runId?", element: <TracesPage /> },
                  { path: "releases", element: <ReleasesPage /> },
                  { path: "revisions", element: <RevisionsPage /> },
                ],
              },
            ],
          },
        ],
      },
      { path: "*", element: <NotFound /> },
    ],
  },
]);
