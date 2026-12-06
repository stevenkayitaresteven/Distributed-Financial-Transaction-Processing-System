import "@fontsource-variable/inter";
import "./index.css";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";

import { ApiError } from "@/lib/api";
import { AuthGate, handleUnauthorized } from "@/lib/auth";
import { LiveEventsProvider } from "@/lib/live";

import { router } from "./router";

const queryClient: QueryClient = new QueryClient({
  // A 401 anywhere means the owner's session ended: back to the sign-in form.
  queryCache: new QueryCache({ onError: (error) => handleUnauthorized(queryClient, error) }),
  mutationCache: new MutationCache({ onError: (error) => handleUnauthorized(queryClient, error) }),
  defaultOptions: {
    queries: {
      // A 4xx will not fix itself; a dropped connection might.
      retry: (failures, error) =>
        failures < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      refetchOnWindowFocus: false,
      staleTime: 2_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthGate>
        <LiveEventsProvider>
          <RouterProvider router={router} />
        </LiveEventsProvider>
      </AuthGate>
    </QueryClientProvider>
  </StrictMode>,
);
