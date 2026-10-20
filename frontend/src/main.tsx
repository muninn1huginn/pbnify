import "@mantine/core/styles.css";
import "@mantine/notifications/styles.css";

import { MantineProvider, createTheme, type MantineColorsTuple } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { ApiError } from "./api";
import App from "./App";
import { notifyError } from "./components/notify";

// Dark blue (navy) brand palette, lightest -> darkest.
const navy: MantineColorsTuple = [
  "#e8eef8",
  "#cdd8ec",
  "#a9bcdc",
  "#839ecb",
  "#6385bd",
  "#4c72b3",
  "#3c62a3",
  "#2d4f88",
  "#1f3c6c",
  "#122a51",
];

const theme = createTheme({
  colors: { navy },
  primaryColor: "navy",
  primaryShade: { light: 8, dark: 5 },
  fontFamily: "Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif",
  defaultRadius: "md",
});

function onAuthError(error: unknown) {
  if (error instanceof ApiError && (error.status === 401 || error.status === 403) && location.pathname !== "/login") {
    location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
  }
}

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onAuthError }),
  mutationCache: new MutationCache({
    onError: (error) => {
      onAuthError(error);
      notifyError(error);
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
