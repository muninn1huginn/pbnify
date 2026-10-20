import { ActionIcon, AppShell, Burger, Group, NavLink, Text, Tooltip, useMantineColorScheme } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconActivity,
  IconGauge,
  IconLogout,
  IconMoon,
  IconPlugConnected,
  IconServer,
  IconSettings,
  IconSun,
  IconWorld,
  IconWorldWww,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { api, post, type Me } from "./api";
import { Loading } from "./components/common";
import DashboardPage from "./pages/Dashboard";
import DomainsPage from "./pages/Domains";
import JobDetailPage from "./pages/JobDetail";
import JobsPage from "./pages/Jobs";
import LoginPage from "./pages/Login";
import ProvidersPage from "./pages/Providers";
import ServersPage from "./pages/Servers";
import SiteDetailPage from "./pages/SiteDetail";
import SitesPage from "./pages/Sites";

const NAV = [
  { to: "/", label: "Dashboard", icon: IconGauge },
  { to: "/domains", label: "Domains", icon: IconWorld },
  { to: "/sites", label: "Sites", icon: IconWorldWww },
  { to: "/jobs", label: "Jobs", icon: IconActivity },
  { to: "/servers", label: "Servers", icon: IconServer },
  { to: "/providers", label: "Providers", icon: IconPlugConnected },
];

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/auth/me/").catch(() => ({ authenticated: false }) as Me),
    staleTime: 60_000,
  });
}

function Shell() {
  const [opened, { toggle, close }] = useDisclosure();
  const { pathname } = useLocation();
  const me = useMe();
  const qc = useQueryClient();
  const { colorScheme, toggleColorScheme } = useMantineColorScheme();
  const logout = useMutation({
    mutationFn: () => post("/auth/logout/"),
    onSuccess: () => {
      qc.clear();
      location.assign("/login");
    },
  });

  return (
    <AppShell header={{ height: 52 }} navbar={{ width: 210, breakpoint: "sm", collapsed: { mobile: !opened } }} padding="md">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Group gap="xs">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" />
            <Text fw={700} size="lg" c="var(--mantine-primary-color-filled)">
              Pbonica
            </Text>
          </Group>
          <Group gap="xs">
            <Text size="sm" c="dimmed">
              {me.data?.username}
            </Text>
            <Tooltip label="Django admin">
              <ActionIcon variant="subtle" component="a" href="/admin/" target="_blank" aria-label="Django admin">
                <IconSettings size={18} />
              </ActionIcon>
            </Tooltip>
            <ActionIcon variant="subtle" onClick={toggleColorScheme} aria-label="Toggle colour scheme">
              {colorScheme === "dark" ? <IconSun size={18} /> : <IconMoon size={18} />}
            </ActionIcon>
            <ActionIcon variant="subtle" onClick={() => logout.mutate()} aria-label="Log out">
              <IconLogout size={18} />
            </ActionIcon>
          </Group>
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="xs">
        {NAV.map((n) => (
          <NavLink
            key={n.to}
            component={Link}
            to={n.to}
            label={n.label}
            leftSection={<n.icon size={18} />}
            active={n.to === "/" ? pathname === "/" : pathname.startsWith(n.to)}
            onClick={close}
          />
        ))}
      </AppShell.Navbar>
      <AppShell.Main>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/domains" element={<DomainsPage />} />
          <Route path="/sites" element={<SitesPage />} />
          <Route path="/sites/:id" element={<SiteDetailPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="/servers" element={<ServersPage />} />
          <Route path="/providers" element={<ProvidersPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AppShell.Main>
    </AppShell>
  );
}

export default function App() {
  const me = useMe();
  const { pathname, search } = useLocation();
  if (pathname === "/login") return <LoginPage />;
  if (me.isLoading) return <Loading />;
  if (!me.data?.authenticated) return <Navigate to={`/login?next=${encodeURIComponent(pathname + search)}`} replace />;
  return <Shell />;
}
