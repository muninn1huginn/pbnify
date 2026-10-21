import "@mantine/core/styles.css";
import "@mantine/notifications/styles.css";
import "./brand.css";

import { MantineProvider, createTheme, type MantineColorsTuple } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { ApiError } from "./api";
import App from "./App";
import { notifyError } from "./components/notify";

// Dark green brand palette, lightest -> darkest.
const forest: MantineColorsTuple = [
  "#e7f5ee",
  "#c9e8d7",
  "#a3d6bb",
  "#78c29b",
  "#52ae7e",
  "#379b68",
  "#2a8457",
  "#1f6b46",
  "#165536",
  "#0d3f27",
];

const theme = createTheme({
  colors: { forest },
  primaryColor: "forest",
  primaryShade: { light: 8, dark: 5 },
  fontFamily: "Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif",
  defaultRadius: "md",
});

/** Signed out (401, or DRF's 403 "credentials were not provided"): to the sign-in page. A 403 for a missing
 * role (an operator on an admin action) is shown as an error instead. */
function onAuthError(error: unknown) {
  const signedOut =
    error instanceof ApiError && (error.status === 401 || (error.status === 403 && /credentials were not provided/i.test(error.message)));
  if (signedOut && location.pathname !== "/login" && !location.pathname.startsWith("/invite/")) {
    location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
  }
}

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onAuthError }),
  mutationCache: new MutationCache({
    onError: (error, _variables, _context, mutation) => {
      onAuthError(error);
      // A mutation that shows its own UI for some statuses lists them: meta: { handles: [409] }
      const handled = (mutation.meta?.handles as number[] | undefined) ?? [];
      if (!(error instanceof ApiError && handled.includes(error.status))) notifyError(error);
    },
  }),
  defaultOptions: {
    queries: { retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2 },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <MantineProvider theme={theme} defaultColorScheme="auto">
      <Notifications position="top-right" />
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </QueryClientProvider>
    </MantineProvider>
  </React.StrictMode>,
);
