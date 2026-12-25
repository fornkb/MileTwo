/* The addresses of the app. Each area loads its own code, so the start page stays small. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useEffect } from "react";
import { Redirect, Route, Router, Switch, useLocation } from "wouter";
import { ApiFailure } from "../api/client";
import { InkFilter } from "../shared/bill/Bill";
import { Toasts } from "../shared/ui";
import { StartPage } from "../start/StartPage";
import { Guard } from "./Guard";
import { keepFocus } from "./keepFocus";
import { withMotion } from "./motion";

const CustomerSide = lazy(() => import("../chat/CustomerSide"));
const ChatPage = lazy(() => import("../chat/ChatPage"));
const DeskPage = lazy(() => import("../desk/DeskPage"));
const ResultsPage = lazy(() => import("../results/ResultsPage"));
const TestsPage = lazy(() => import("../tests/TestsPage"));
const SettingsPage = lazy(() => import("../settings/SettingsPage"));

const client = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 1_000,
      retry: (count, error) => count < 2 && !(error instanceof ApiFailure && !error.passing),
      retryDelay: (count) => Math.min(8_000, 1_000 * 2 ** count),
    },
  },
});

function Pages() {
  const [path] = useLocation();
  const area = path.split("/")[1] ?? "";
  useEffect(keepFocus, []);
  useEffect(() => {
    // Without the braces its answer, a promise in newer browsers, would count as a clean-up.
    scrollTo(0, 0);
  }, [area]);
  return (
    <Guard key={area}>
      <Suspense fallback={null}>
        <Switch>
          <Route path="/" component={StartPage} />
          <Route path="/try/:caseId?">{({ caseId }) => <CustomerSide caseId={caseId ?? null} />}</Route>
          <Route path="/chat/:token">{({ token }) => <ChatPage token={token} />}</Route>
          <Route path="/desk/:caseId?">{({ caseId }) => <DeskPage caseId={caseId ?? null} />}</Route>
          <Route path="/results" component={ResultsPage} />
          <Route path="/tests" component={TestsPage} />
          <Route path="/settings" component={SettingsPage} />
          <Route>
            <Redirect to="/" replace />
          </Route>
        </Switch>
      </Suspense>
    </Guard>
  );
}

export const App = () => (
  <QueryClientProvider client={client}>
    <Router aroundNav={withMotion}>
      <Pages />
    </Router>
    <Toasts />
    <InkFilter />
  </QueryClientProvider>
);
