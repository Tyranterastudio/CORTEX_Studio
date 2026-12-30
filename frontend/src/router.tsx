import { createBrowserRouter, Link, useRouteError } from "react-router";
import { EmptyState, ErrorState, Loading } from "./components/feedback";
import { AuthPage } from "./features/auth/AuthPage";
import { HarnessLayout } from "./features/harness/HarnessLayout";
import { HarnessListPage } from "./features/harness/list/HarnessListPage";
import { RevisionsPage } from "./features/harness/revisions/RevisionsPage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { ReviewsPage } from "./features/reviews/ReviewsPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { HomeRedirect, RequireUser, WorkspaceRoute } from "./features/shell/AppShell";

function RouteError() {
  const error = useRouteError();
  return <ErrorState error={error} onRetry={() => window.location.reload()} />;
}

function NotFound() {
  return (
    <main className="page" id="main">
      <title>Page not found · Cortex Studio</title>
      <EmptyState page title="Page not found" action={<Link className="button" to="/">Go to your workspace</Link>}>
        Check the address, or start from your workspace.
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
              { index: true, element: <OverviewPage /> },
              { path: "harnesses", element: <HarnessListPage /> },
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
                  {
                    path: "playground",
                    lazy: async () => ({
                      Component: (await import("./features/harness/playground/PlaygroundPage")).PlaygroundPage,
                    }),
                  },
                  {
                    path: "evaluations/:evaluationId?",
                    lazy: async () => ({
                      Component: (await import("./features/harness/evaluations/EvaluationsPage")).EvaluationsPage,
                    }),
                  },
                  {
                    path: "traces/:runId?",
                    lazy: async () => ({
                      Component: (await import("./features/harness/traces/TracesPage")).TracesPage,
                    }),
                  },
                  {
                    path: "releases",
                    lazy: async () => ({
                      Component: (await import("./features/harness/releases/ReleasesPage")).ReleasesPage,
                    }),
                  },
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
