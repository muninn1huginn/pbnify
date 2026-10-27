import { Button, Center, Group, Paper, PasswordInput, PinInput, SimpleGrid, Stack, Text, TextInput, ThemeIcon, Title } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { IconArrowRight, IconLock, IconRestore, IconRoute, IconServer, IconUser, IconWorldWww } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, api, post, type Me } from "../api";
import { BrandMark, Orbits, Stars, Wordmark } from "../components/Brand";

const FEATURES = [
  { icon: IconWorldWww, label: "Domains & DNS" },
  { icon: IconServer, label: "Secured servers" },
  { icon: IconRestore, label: "Archive restores" },
  { icon: IconRoute, label: "Brand sites" },
];

/** Where to go after signing in: a page of this console only. Resolved the way the browser will resolve it, so
 * "//evil.example", "/\\evil.example" (browsers read a backslash as a slash) and "https://…" all fall back to "/". */
export function safeNext(next: string | null): string {
  if (!next) return "/";
  try {
    const url = new URL(next, location.origin);
    return url.origin === location.origin && next.startsWith("/") ? url.pathname + url.search + url.hash : "/";
  } catch {
    return "/";
  }
}

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const wide = useMediaQuery("(min-width: 62em)");
  const qc = useQueryClient();

  // Ensures the csrftoken cookie is set before the login POST.
  useEffect(() => {
    api("/auth/me/").catch(() => undefined);
  }, []);

  const login = useMutation({
    mutationFn: () => post<Me>("/auth/login/", { username, password, ...(needCode ? { code } : {}) }),
    // 401 is "now the code": the field for it appears, nothing to notify (a wrong code is a 400 and is shown)
    meta: { handles: [401] },
    onError: (err) => {
      if (err instanceof ApiError && (err.body as { otp_required?: boolean })?.otp_required) {
        setNeedCode(true);
        setCode("");
      }
    },
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      location.assign(safeNext(new URLSearchParams(location.search).get("next")));
    },
  });

  return (
    <div
      className="pb-space"
      data-mantine-color-scheme="dark"
      style={
        {
          minHeight: "100vh",
          "--mantine-color-text": "#eef2f0",
          "--mantine-color-body": "#141b18",
          "--mantine-color-dimmed": "#a9b3ae",
        } as React.CSSProperties
      }
    >
      <Stars count={90} />
      <Orbits />
      <SimpleGrid cols={{ base: 1, md: 2 }} spacing={0} mih="100vh" style={{ alignItems: "center" }}>
        <Stack align="center" gap="lg" p="xl" pt={wide ? "xl" : 48} className="pb-rise pb-on-dark">
          <div className="pb-halo">
            <BrandMark size={wide ? 280 : 150} />
          </div>
          <Stack align="center" gap={10}>
            <Wordmark size={wide ? 68 : 44} />
            <Text className="pb-tagline" size="sm">
              Website automation
            </Text>
          </Stack>
          {wide && (
            <>
              <Text maw={440} ta="center" c="#b8c2bd" size="md" lh={1.6}>
                Domains, DNS, servers, restored archives and brand sites — launched, secured and watched from one place.
              </Text>
              <Group gap="xs" justify="center" maw={480}>
                {FEATURES.map((f) => (
                  <Group key={f.label} gap={8} className="pb-chip" wrap="nowrap">
                    <f.icon size={16} stroke={1.8} />
                    <Text size="sm">{f.label}</Text>
                  </Group>
                ))}
              </Group>
            </>
          )}
        </Stack>
        <Center p="xl" pt={wide ? "xl" : 0}>
          <Paper className="pb-glass pb-rise" p={wide ? 36 : "xl"} w="100%" maw={420} radius="xl" style={{ animationDelay: ".15s", color: "#eef2f0" }}>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                login.mutate();
              }}
            >
              <Stack gap="md">
                <Group gap="sm" wrap="nowrap">
                  <ThemeIcon size={40} radius="md" variant="light" color="forest">
                    <IconLock size={20} />
                  </ThemeIcon>
                  <Title order={3}>Sign in</Title>
                </Group>
                <TextInput
                  label="Username"
                  size="md"
                  leftSection={<IconUser size={18} />}
                  value={username}
                  onChange={(e) => setUsername(e.currentTarget.value)}
                  autoComplete="username"
                  autoFocus
                  required
                />
                <PasswordInput
                  label="Password"
                  size="md"
                  leftSection={<IconLock size={18} />}
                  value={password}
                  onChange={(e) => setPassword(e.currentTarget.value)}
                  autoComplete="current-password"
                  required
                />
                {needCode && (
                  <div className="pb-rise">
                    <Text size="sm" fw={500} mb={6}>
                      Code from your authenticator app
                    </Text>
                    <PinInput length={6} type="number" size="md" oneTimeCode autoFocus value={code} onChange={setCode} onComplete={() => login.mutate()} />
                  </div>
                )}
                <Button
                  type="submit"
                  loading={login.isPending}
                  size="md"
                  mt={4}
                  fullWidth
                  rightSection={<IconArrowRight size={18} />}
                  variant="gradient"
                  gradient={{ from: "forest.7", to: "forest.4", deg: 120 }}
                >
                  Sign in
                </Button>
              </Stack>
            </form>
          </Paper>
        </Center>
      </SimpleGrid>
    </div>
  );
}
