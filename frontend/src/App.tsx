import { ActionIcon, AppShell, Burger, Button, Center, Group, NavLink, Paper, Text, Title, Tooltip, useMantineColorScheme } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconActivity,
  IconAdjustments,
  IconFolders,
  IconGauge,
  IconLogout,
  IconMoon,
  IconPlugConnected,
  IconServer,
  IconSettings,
  IconShieldLock,
  IconSun,
  IconWorldWww,
} from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { post } from "./api";
import { BrandMark, Wordmark } from "./components/Brand";
import { Loading, useMe } from "./components/common";
import { ProjectProvider, ProjectSwitcher } from "./components/project";
import { TwoFactorModal, TwoFactorSetup } from "./components/TwoFactor";
import DashboardPage from "./pages/Dashboard";
import JobDetailPage from "./pages/JobDetail";
import InvitePage from "./pages/Invite";
import JobsPage from "./pages/Jobs";
import LoginPage from "./pages/Login";
import ProjectsPage from "./pages/Projects";
import ProvidersPage from "./pages/Providers";
import ServersPage from "./pages/Servers";
import SettingsPage from "./pages/Settings";
import SiteDetailPage from "./pages/SiteDetail";
import SitesPage from "./pages/Sites";

// admin: only admins see the item (the API refuses the rest anyway)
const NAV = [
  { to: "/", label: "Dashboard", icon: IconGauge },
  { to: "/projects", label: "Projects", icon: IconFolders },
  { to: "/sites", label: "Sites", icon: IconWorldWww },
  { to: "/jobs", label: "Jobs", icon: IconActivity },
  { to: "/servers", label: "Servers", icon: IconServer, admin: true },
  { to: "/providers", label: "Providers", icon: IconPlugConnected, admin: true },
  { to: "/settings", label: "Settings", icon: IconAdjustments, admin: true },
];

function Shell() {
  const [opened, { toggle, close }] = useDisclosure();
  const { pathname } = useLocation();
  const me = useMe();
  const qc = useQueryClient();
  const { colorScheme, toggleColorScheme } = useMantineColorScheme();
  const [twoFactorOpen, setTwoFactorOpen] = useState(false);
  const isAdmin = me.data?.role === "admin";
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
            <Link to="/" className="pb-header-brand" style={{ textDecoration: "none", display: "flex", alignItems: "center", gap: 8 }}>
              <span className="pb-header-mark" style={{ display: "inline-flex" }}>
                <BrandMark size={32} animated={false} />
              </span>
              <Wordmark size={22} />
            </Link>
            <span className="pb-header-divider" />
            <ProjectSwitcher onPick={close} />
          </Group>
          <Group gap="xs" wrap="nowrap">
            <Text size="sm" c="dimmed" visibleFrom="md">
              {me.data?.username} · {isAdmin ? "admin" : "operator"}
            </Text>
            {isAdmin && (
              <Tooltip label="Django admin">
                <ActionIcon variant="subtle" component="a" href="/admin/" target="_blank" aria-label="Django admin">
                  <IconSettings size={18} />
                </ActionIcon>
              </Tooltip>
            )}
            <Tooltip label={me.data?.otp_enabled ? "Two-factor authentication: on" : "Set up two-factor authentication"}>
              <ActionIcon variant="subtle" color={me.data?.otp_enabled ? undefined : "orange"} onClick={() => setTwoFactorOpen(true)} aria-label="Two-factor authentication">
                <IconShieldLock size={18} />
              </ActionIcon>
            </Tooltip>
            <TwoFactorModal opened={twoFactorOpen} onClose={() => setTwoFactorOpen(false)} enabled={Boolean(me.data?.otp_enabled)} />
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
        {NAV.filter((n) => isAdmin || !n.admin).map((n) => (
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
          <Route path="/domains" element={<Navigate to="/sites" replace />} />
          <Route path="/sites" element={<SitesPage />} />
          <Route path="/sites/:id" element={<SiteDetailPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          {isAdmin && <Route path="/servers" element={<ServersPage />} />}
          {isAdmin && <Route path="/providers" element={<ProvidersPage />} />}
          {isAdmin && <Route path="/settings" element={<SettingsPage />} />}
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
  if (pathname.startsWith("/invite/"))
    return (
      <Routes>
        <Route path="/invite/:token" element={<InvitePage />} />
      </Routes>
    );
  if (me.isLoading) return <Loading />;
  if (!me.data?.authenticated) return <Navigate to={`/login?next=${encodeURIComponent(pathname + search)}`} replace />;
  if (me.data.needs_2fa_setup)
    return (
      <Center mih="100vh" p="md">
        <Paper withBorder shadow="sm" p="xl" maw={460} w="100%">
          <Title order={3} mb="xs">
            Set up two-factor authentication
          </Title>
          <Text size="sm" c="dimmed" mb="md">
            This platform holds the keys to every server, domain and DNS zone, so signing in needs a code from your phone as well.
          </Text>
          <TwoFactorSetup />
          <Button variant="subtle" mt="md" onClick={() => post("/auth/logout/").then(() => location.assign("/login"))}>
            Log out
          </Button>
        </Paper>
      </Center>
    );
  return (
    <ProjectProvider>
      <Shell />
    </ProjectProvider>
  );
}
