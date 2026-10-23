import {
  ActionIcon,
  AppShell,
  Avatar,
  Box,
  Burger,
  Button,
  Center,
  Group,
  Indicator,
  Menu,
  NavLink,
  Paper,
  Text,
  Title,
  Tooltip,
  UnstyledButton,
  useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure, useLocalStorage } from "@mantine/hooks";
import {
  IconActivity,
  IconAdjustments,
  IconBell,
  IconMessageCode,
  IconCoin,
  IconGauge,
  IconHeartbeat,
  IconLink,
  IconLogout,
  IconMoon,
  IconPlugConnected,
  IconServer,
  IconRobot,
  IconSettings,
  IconShieldLock,
  IconSun,
  IconWorldWww,
} from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { post } from "./api";
import { BrandMark, Wordmark } from "./components/Brand";
import { Loading, useMe } from "./components/common";
import { NotificationBell } from "./components/NotificationBell";
import { ProjectProvider, ProjectSwitcher } from "./components/project";
import { TwoFactorModal, TwoFactorSetup } from "./components/TwoFactor";
import CostsPage from "./pages/costs";
import DashboardPage from "./pages/Dashboard";
import JobDetailPage from "./pages/JobDetail";
import InvitePage from "./pages/Invite";
import JobsPage from "./pages/Jobs";
import LoginPage from "./pages/Login";
import MonitoringPage from "./pages/Monitoring";
import ProjectsPage from "./pages/Projects";
import ProvidersPage from "./pages/Providers";
import ServersPage from "./pages/Servers";
import SettingsPage from "./pages/Settings";
import CrawlerAccessPage from "./pages/CrawlerAccess";
import ServerFilesPage from "./pages/ServerFiles";
import SiteDetailPage from "./pages/SiteDetail";
import SitesPage from "./pages/Sites";
import PromptsPage from "./pages/aigen/Prompts";
import LinkPlacementPage from "./pages/linkplacement";
import NotificationsPage from "./pages/notifications";

// admin: only admins see the item (the API refuses the rest anyway); section: a heading over a group of items
const NAV: { to: string; label: string; icon: typeof IconGauge; admin?: boolean; section?: string }[] = [
  { to: "/", label: "Dashboard", icon: IconGauge },
  { to: "/sites", label: "Sites", icon: IconWorldWww, section: "Network" },
  { to: "/monitoring", label: "Monitoring", icon: IconHeartbeat, section: "Network" },
  { to: "/crawler-access", label: "Crawler Access", icon: IconRobot, admin: true, section: "Network" },
  { to: "/link-placement", label: "Link Placement", icon: IconLink, section: "Network" },
  { to: "/servers", label: "Servers", icon: IconServer, admin: true, section: "Infrastructure" },
  { to: "/providers", label: "Providers", icon: IconPlugConnected, admin: true, section: "Infrastructure" },
  { to: "/jobs", label: "Jobs & Logs", icon: IconActivity, section: "Activity" },
  { to: "/notifications", label: "Notifications", icon: IconBell, section: "Activity" },
  { to: "/costs", label: "Costs", icon: IconCoin, admin: true, section: "Platform" },
  { to: "/ai-prompts", label: "AI prompts", icon: IconMessageCode, admin: true, section: "Platform" },
  { to: "/settings", label: "Settings", icon: IconAdjustments, admin: true, section: "Platform" },
];

function Shell() {
  const [opened, { toggle, close }] = useDisclosure();
  // On a wide screen the menu can be hidden for more room; the choice is remembered in this browser.
  const [desktopOpened, setDesktopOpened] = useLocalStorage({ key: "pb-navbar-open", defaultValue: true, getInitialValueInEffect: false });
  const { pathname } = useLocation();
  const me = useMe();
  const qc = useQueryClient();
  const { colorScheme, toggleColorScheme } = useMantineColorScheme();
  const [twoFactorOpen, setTwoFactorOpen] = useState(false);
  const isAdmin = me.data?.role === "admin";
  const role = isAdmin ? "admin" : "operator";
  const otpOn = Boolean(me.data?.otp_enabled);
  const logout = useMutation({
    mutationFn: () => post("/auth/logout/"),
    onSuccess: () => {
      qc.clear();
      location.assign("/login");
    },
  });

  return (
    <AppShell header={{ height: 52 }} navbar={{ width: 210, breakpoint: "sm", collapsed: { mobile: !opened, desktop: !desktopOpened } }} padding="md">
      <AppShell.Header>
        <Group h="100%" px={{ base: "sm", sm: "md" }} justify="space-between" wrap="nowrap" gap="xs">
          <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Menu" />
            <Tooltip label={desktopOpened ? "Hide the menu" : "Show the menu"} openDelay={400}>
              <Burger opened={desktopOpened} onClick={() => setDesktopOpened((o) => !o)} visibleFrom="sm" size="sm" aria-label={desktopOpened ? "Hide the menu" : "Show the menu"} />
            </Tooltip>
            <Link to="/" className="pb-header-brand" style={{ textDecoration: "none", display: "flex", alignItems: "center", gap: 8, flexShrink: 0 }}>
              <span className="pb-header-mark" style={{ display: "inline-flex" }}>
                <BrandMark size={30} animated={false} />
              </span>
              <Wordmark size={22} />
            </Link>
            <span className="pb-header-divider" />
            <ProjectSwitcher onPick={close} />
          </Group>
          <Group gap="xs" wrap="nowrap" style={{ flexShrink: 0 }}>
            <NotificationBell />
            {/* Desktop: every action in sight. Phone: the same ones behind one account button. */}
            <Group gap="xs" wrap="nowrap" visibleFrom="sm">
              <Text size="sm" c="dimmed" visibleFrom="md">
                {me.data?.username} · {role}
              </Text>
              {isAdmin && (
                <Tooltip label="Django admin">
                  <ActionIcon variant="subtle" component="a" href="/admin/" target="_blank" aria-label="Django admin">
                    <IconSettings size={18} />
                  </ActionIcon>
                </Tooltip>
              )}
              <Tooltip label={otpOn ? "Two-factor authentication: on" : "Set up two-factor authentication"}>
                <ActionIcon variant="subtle" color={otpOn ? undefined : "orange"} onClick={() => setTwoFactorOpen(true)} aria-label="Two-factor authentication">
                  <IconShieldLock size={18} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label={colorScheme === "dark" ? "Light theme" : "Dark theme"}>
                <ActionIcon variant="subtle" onClick={toggleColorScheme} aria-label="Toggle colour scheme">
                  {colorScheme === "dark" ? <IconSun size={18} /> : <IconMoon size={18} />}
                </ActionIcon>
              </Tooltip>
              <Tooltip label="Log out">
                <ActionIcon variant="subtle" onClick={() => logout.mutate()} aria-label="Log out">
                  <IconLogout size={18} />
                </ActionIcon>
              </Tooltip>
            </Group>
            <Box hiddenFrom="sm" style={{ flexShrink: 0 }}>
              <Menu position="bottom-end" width={240} shadow="md">
                <Menu.Target>
                  <UnstyledButton aria-label="Account" style={{ flexShrink: 0 }}>
                    <Indicator color="orange" size={9} offset={3} disabled={otpOn} withBorder>
                      <Avatar size={32} radius="xl" color="forest" variant="light">
                        {(me.data?.username ?? "?").slice(0, 1).toUpperCase()}
                      </Avatar>
                    </Indicator>
                  </UnstyledButton>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Label>
                    {me.data?.username} · {role}
                  </Menu.Label>
                  <Menu.Item leftSection={<IconShieldLock size={16} />} color={otpOn ? undefined : "orange"} onClick={() => setTwoFactorOpen(true)}>
                    {otpOn ? "Two-factor: on" : "Set up two-factor"}
                  </Menu.Item>
                  <Menu.Item leftSection={colorScheme === "dark" ? <IconSun size={16} /> : <IconMoon size={16} />} onClick={toggleColorScheme}>
                    {colorScheme === "dark" ? "Light theme" : "Dark theme"}
                  </Menu.Item>
                  {isAdmin && (
                    <Menu.Item leftSection={<IconSettings size={16} />} component="a" href="/admin/" target="_blank">
                      Django admin
                    </Menu.Item>
                  )}
                  <Menu.Divider />
                  <Menu.Item leftSection={<IconLogout size={16} />} color="red" onClick={() => logout.mutate()}>
                    Log out
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            </Box>
          </Group>
          <TwoFactorModal opened={twoFactorOpen} onClose={() => setTwoFactorOpen(false)} enabled={otpOn} />
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="xs">
        {NAV.filter((n) => isAdmin || !n.admin).map((n, i, shown) => (
          <Fragment key={n.to}>
            {n.section && n.section !== shown[i - 1]?.section && (
              <Text size="xs" fw={600} c="dimmed" tt="uppercase" px="sm" pt="md" pb={4}>
                {n.section}
              </Text>
            )}
            <NavLink
              component={Link}
              to={n.to}
              label={n.label}
              leftSection={<n.icon size={18} />}
              active={n.to === "/" ? pathname === "/" : pathname.startsWith(n.to)}
              onClick={close}
            />
          </Fragment>
        ))}
      </AppShell.Navbar>
      <AppShell.Main>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/domains" element={<Navigate to="/sites" replace />} />
          <Route path="/sites" element={<SitesPage />} />
          <Route path="/sites/:id" element={<SiteDetailPage />} />
          <Route path="/ai-generator" element={<Navigate to="/sites" replace />} />
          <Route path="/monitoring" element={<MonitoringPage />} />
          <Route path="/link-placement" element={<LinkPlacementPage />} />
          {isAdmin && <Route path="/costs" element={<CostsPage />} />}
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="/notifications" element={<NotificationsPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          {isAdmin && <Route path="/servers" element={<ServersPage />} />}
          {isAdmin && <Route path="/servers/:id/files" element={<ServerFilesPage />} />}
          {isAdmin && <Route path="/providers" element={<ProvidersPage />} />}
          {isAdmin && <Route path="/settings" element={<SettingsPage />} />}
          {isAdmin && <Route path="/ai-prompts" element={<PromptsPage />} />}
          {isAdmin && <Route path="/crawler-access" element={<CrawlerAccessPage />} />}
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
