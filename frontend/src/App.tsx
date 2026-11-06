import {
  AppShell,
  Avatar,
  Burger,
  Button,
  Center,
  Divider,
  em,
  getBreakpointValue,
  Group,
  Indicator,
  Menu,
  NavLink,
  Paper,
  ScrollArea,
  Text,
  Title,
  Tooltip,
  UnstyledButton,
  useMantineColorScheme,
  useMantineTheme,
} from "@mantine/core";
import { useDisclosure, useLocalStorage, useMediaQuery } from "@mantine/hooks";
import {
  IconActivity,
  IconAdjustments,
  IconBell,
  IconChevronDown,
  IconChevronsLeft,
  IconChevronsRight,
  IconMessageCode,
  IconCoin,
  IconGauge,
  IconHeartbeat,
  IconZoomCheck,
  IconLink,
  IconLogout,
  IconMoon,
  IconNews,
  IconArrowsSplit2,
  IconAffiliate,
  IconPlugConnected,
  IconServer,
  IconRobot,
  IconSettings,
  IconShieldLock,
  IconChartBar,
  IconKey,
  IconSun,
  IconWorldWww,
} from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Fragment, Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { post } from "./api";
import { BrandMark, Wordmark } from "./components/Brand";
import { Loading, useMe } from "./components/common";
import { NotificationBell } from "./components/NotificationBell";
import { ProjectProvider, ProjectSwitcher } from "./components/project";
import { PasswordModal } from "./components/Password";
import { TwoFactorModal, TwoFactorSetup } from "./components/TwoFactor";
import CostsPage from "./pages/costs";
import DashboardPage from "./pages/Dashboard";
import JobDetailPage from "./pages/JobDetail";
import InvitePage from "./pages/Invite";
import ResetPage from "./pages/Reset";
import JobsPage from "./pages/Jobs";
import LoginPage from "./pages/Login";
import MonitoringPage from "./pages/Monitoring";
import TrafficPage from "./pages/traffic";
import IndexingPage from "./pages/Indexing";
import PublishingPage from "./pages/Publishing";
import InterlinkingPage from "./pages/interlinking";
import RedirectsPage from "./pages/redirects";
import ProjectsPage from "./pages/Projects";
import ProvidersPage from "./pages/Providers";
import ServersPage from "./pages/Servers";
import SettingsPage from "./pages/Settings";
import CrawlerAccessPage from "./pages/CrawlerAccess";
import ServerFilesPage from "./pages/ServerFiles";
import SiteDetailPage from "./pages/SiteDetail";

// The Content editor carries TipTap and CodeMirror: loaded when it is opened, not with every page.
const ContentPage = lazy(() => import("./pages/content"));
// The Visual Editor: a full-screen workspace of its own, loaded when it is opened.
const VisualEditorPage = lazy(() => import("./pages/visual"));
// The landing (Retro 90s), for visitors who are not signed in, on / only: loaded on its own, never with the console.
// false: / sends them straight to the sign-in page, as before the landing.
const SHOW_LANDING = true;
const LandingPage = lazy(() => import("./landing"));
import SitesPage from "./pages/Sites";
import PromptsPage from "./pages/aigen/Prompts";
import LinkPlacementPage from "./pages/linkplacement";
import NotificationsPage from "./pages/notifications";

// admin: only admins see the item (the API refuses the rest anyway); section: a heading over a group of items
const NAV: { to: string; label: string; icon: typeof IconGauge; admin?: boolean; section?: string }[] = [
  { to: "/", label: "Dashboard", icon: IconGauge },
  // making sites
  { to: "/sites", label: "Sites", icon: IconWorldWww, section: "Sites" },
  { to: "/publishing", label: "Publishing", icon: IconNews, section: "Sites" },
  // getting them found
  { to: "/link-placement", label: "Link Placement", icon: IconLink, section: "SEO" },
  { to: "/redirects", label: "Redirects", icon: IconArrowsSplit2, section: "SEO" },
  { to: "/internal-linking", label: "Internal Linking", icon: IconAffiliate, section: "SEO" },
  { to: "/crawler-access", label: "Crawler Access", icon: IconRobot, admin: true, section: "SEO" },
  // how they are doing
  { to: "/traffic", label: "Traffic", icon: IconChartBar, section: "Insights" },
  { to: "/indexing", label: "Indexing", icon: IconZoomCheck, section: "Insights" },
  { to: "/monitoring", label: "Monitoring", icon: IconHeartbeat, section: "Insights" },
  // what is happening
  { to: "/jobs", label: "Jobs & Logs", icon: IconActivity, section: "Activity" },
  { to: "/notifications", label: "Notifications", icon: IconBell, section: "Activity" },
  // the machines and the money: admins only
  { to: "/servers", label: "Servers", icon: IconServer, admin: true, section: "Infrastructure" },
  { to: "/providers", label: "Providers", icon: IconPlugConnected, admin: true, section: "Infrastructure" },
  { to: "/costs", label: "Costs", icon: IconCoin, admin: true, section: "Infrastructure" },
  // the platform's own settings: admins only
  { to: "/ai-prompts", label: "AI prompts", icon: IconMessageCode, admin: true, section: "Platform" },
  { to: "/settings", label: "Settings", icon: IconAdjustments, admin: true, section: "Platform" },
];

const NAV_WIDTH = 210;
const RAIL_WIDTH = 60;
// A menu item folded to its icon: the icon centred, no label
const RAIL_LINK = { root: { justifyContent: "center" }, section: { marginInlineEnd: 0 }, body: { display: "none" } };

function Shell() {
  const [opened, { toggle, close }] = useDisclosure();
  // On a wide screen the menu folds to its icons for more room (the button at its foot); remembered in this browser.
  // A phone keeps the whole menu behind the header's burger.
  const [desktopOpened, setDesktopOpened] = useLocalStorage({ key: "pb-navbar-open", defaultValue: true, getInitialValueInEffect: false });
  const theme = useMantineTheme();
  const wide = useMediaQuery(`(min-width: ${em(getBreakpointValue("sm", theme.breakpoints))})`, true, { getInitialValueInEffect: false });
  const rail = wide && !desktopOpened;
  const { pathname } = useLocation();
  const me = useMe();
  const qc = useQueryClient();
  const { colorScheme, toggleColorScheme } = useMantineColorScheme();
  const [twoFactorOpen, setTwoFactorOpen] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const isAdmin = me.data?.role === "admin";
  const role = isAdmin ? "admin" : "operator";
  const otpOn = Boolean(me.data?.otp_enabled);
  // The menu is denser on short screens (brand.css); where it still does not fit, a fade above its foot says it scrolls.
  const menu = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  const measure = useCallback(() => {
    const v = menu.current;
    setMore(Boolean(v) && v!.scrollTop + v!.clientHeight < v!.scrollHeight - 2);
  }, []);
  useEffect(() => {
    const v = menu.current;
    if (!v) return;
    const seen = new ResizeObserver(measure);
    seen.observe(v);
    if (v.firstElementChild) seen.observe(v.firstElementChild);
    return () => seen.disconnect();
  }, [measure, isAdmin, rail]);
  const logout = useMutation({
    mutationFn: () => post("/auth/logout/"),
    onSuccess: () => {
      qc.clear();
      location.assign("/login");
    },
  });

  return (
    <AppShell header={{ height: 52 }} navbar={{ width: rail ? RAIL_WIDTH : NAV_WIDTH, breakpoint: "sm", collapsed: { mobile: !opened } }} padding="md">
      <AppShell.Header>
        <Group h="100%" px={{ base: "sm", sm: "md" }} justify="space-between" wrap="nowrap" gap="xs">
          <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Menu" />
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
            {/* Everything else behind one account button, on every screen size. */}
            <Menu position="bottom-end" width={240} shadow="md">
              <Menu.Target>
                <UnstyledButton aria-label="Account menu" className="pb-account-button" style={{ flexShrink: 0, borderRadius: 999, padding: "2px 8px 2px 2px" }}>
                  <Group gap={8} wrap="nowrap">
                    <Indicator color="orange" size={9} offset={3} disabled={otpOn} withBorder>
                      <Avatar size={32} radius="xl" color="forest" variant="light">
                        {(me.data?.username ?? "?").slice(0, 1).toUpperCase()}
                      </Avatar>
                    </Indicator>
                    <Text size="sm" fw={500} visibleFrom="md">
                      {me.data?.username}
                    </Text>
                    <IconChevronDown size={14} color="var(--mantine-color-dimmed)" />
                  </Group>
                </UnstyledButton>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>
                  {me.data?.username} · {role}
                </Menu.Label>
                <Menu.Item leftSection={<IconBell size={16} />} component={Link} to="/notifications?tab=preferences">
                  Notification settings
                </Menu.Item>
                <Menu.Item leftSection={<IconKey size={16} />} onClick={() => setPasswordOpen(true)}>
                  Change password
                </Menu.Item>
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
          </Group>
          <TwoFactorModal opened={twoFactorOpen} onClose={() => setTwoFactorOpen(false)} enabled={otpOn} />
          <PasswordModal opened={passwordOpen} onClose={() => setPasswordOpen(false)} />
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="xs" className={more ? "pb-nav pb-nav-more" : "pb-nav"}>
        <AppShell.Section grow component={ScrollArea} scrollbars="y" viewportRef={menu} onScrollPositionChange={measure}>
          {NAV.filter((n) => isAdmin || !n.admin).map((n, i, shown) => (
            <Fragment key={n.to}>
              {n.section &&
                n.section !== shown[i - 1]?.section &&
                (rail ? (
                  <Divider my="xs" />
                ) : (
                  <Text size="xs" fw={600} c="dimmed" tt="uppercase" px="sm" className="pb-nav-section">
                    {n.section}
                  </Text>
                ))}
              <Tooltip label={n.label} position="right" withArrow disabled={!rail}>
                <NavLink
                  component={Link}
                  to={n.to}
                  label={rail ? undefined : n.label}
                  aria-label={n.label}
                  leftSection={<n.icon size={18} />}
                  active={n.to === "/" ? pathname === "/" : pathname.startsWith(n.to)}
                  onClick={close}
                  styles={rail ? RAIL_LINK : undefined}
                  className="pb-nav-link"
                />
              </Tooltip>
            </Fragment>
          ))}
        </AppShell.Section>
        <AppShell.Section visibleFrom="sm" pt="xs" className="pb-nav-foot" style={{ borderTop: "1px solid var(--app-shell-border-color)" }}>
          <Tooltip label="Expand the menu" position="right" withArrow disabled={!rail}>
            <NavLink
              component="button"
              label={rail ? undefined : "Collapse"}
              aria-label={rail ? "Expand the menu" : "Collapse the menu"}
              leftSection={rail ? <IconChevronsRight size={18} /> : <IconChevronsLeft size={18} />}
              onClick={() => setDesktopOpened((o) => !o)}
              c="dimmed"
              styles={rail ? RAIL_LINK : undefined}
            />
          </Tooltip>
        </AppShell.Section>
      </AppShell.Navbar>
      <AppShell.Main>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/domains" element={<Navigate to="/sites" replace />} />
          <Route path="/sites" element={<SitesPage />} />
          <Route path="/sites/:id" element={<SiteDetailPage />} />
          <Route
            path="/sites/:id/content"
            element={
              <Suspense fallback={<Loading />}>
                <ContentPage />
              </Suspense>
            }
          />
          <Route
            path="/sites/:id/visual"
            element={
              <Suspense fallback={<Loading />}>
                <VisualEditorPage />
              </Suspense>
            }
          />
          <Route path="/ai-generator" element={<Navigate to="/sites" replace />} />
          <Route path="/monitoring" element={<MonitoringPage />} />
          <Route path="/traffic" element={<TrafficPage />} />
          <Route path="/indexing" element={<IndexingPage />} />
          <Route path="/publishing" element={<PublishingPage />} />
          <Route path="/redirects" element={<RedirectsPage />} />
          <Route path="/internal-linking" element={<InterlinkingPage />} />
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
  if (pathname.startsWith("/invite/") || pathname.startsWith("/reset/"))
    return (
      <Routes>
        <Route path="/invite/:token" element={<InvitePage />} />
        <Route path="/reset/:token" element={<ResetPage />} />
      </Routes>
    );
  if (me.isLoading) return <Loading />;
  if (!me.data?.authenticated && pathname === "/" && SHOW_LANDING)
    return (
      <Suspense fallback={<Loading />}>
        <LandingPage />
      </Suspense>
    );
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
