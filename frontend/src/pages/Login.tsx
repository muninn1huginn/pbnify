import { Button, Center, Paper, PasswordInput, PinInput, SimpleGrid, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, api, post, type Me } from "../api";
import { BrandMark, Orbits, Stars, Wordmark } from "../components/Brand";

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const qc = useQueryClient();

  // Ensures the csrftoken cookie is set before the login POST.
  useEffect(() => {
    api("/auth/me/").catch(() => undefined);
  }, []);

  const login = useMutation({
    mutationFn: () => post<Me>("/auth/login/", { username, password, ...(needCode ? { code } : {}) }),
    onError: (err) => {
      if (err instanceof ApiError && (err.body as { otp_required?: boolean })?.otp_required) {
        setNeedCode(true);
        setCode("");
      }
    },
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      const next = new URLSearchParams(location.search).get("next");
      location.assign(next && next.startsWith("/") && !next.startsWith("//") ? next : "/");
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
        <Stack align="center" gap="md" p="xl" className="pb-rise pb-on-dark">
          <BrandMark size={260} />
          <Wordmark size={64} />
          <Text className="pb-tagline" size="sm">
            Website automation
          </Text>
          <Text maw={420} ta="center" c="#a9b3ae" size="sm">
            Domains, DNS, servers, restored archives and brand sites — launched, secured and watched from one place.
          </Text>
        </Stack>
        <Center p="xl">
          <Paper className="pb-glass pb-rise" p="xl" w="100%" maw={400} radius="lg" style={{ animationDelay: ".15s", color: "#eef2f0" }}>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                login.mutate();
              }}
            >
              <Stack>
                <div>
                  <Title order={3}>Sign in</Title>
                  <Text size="sm" c="#a9b3ae">
                    Operators only. Every action is logged.
                  </Text>
                </div>
                <TextInput label="Username" value={username} onChange={(e) => setUsername(e.currentTarget.value)} autoFocus required />
                <PasswordInput label="Password" value={password} onChange={(e) => setPassword(e.currentTarget.value)} required />
                {needCode && (
                  <div className="pb-rise">
                    <Text size="sm" fw={500} mb={4}>
                      Code from your authenticator app
                    </Text>
                    <PinInput length={6} type="number" oneTimeCode autoFocus value={code} onChange={setCode} onComplete={() => login.mutate()} />
                  </div>
                )}
                <Button type="submit" loading={login.isPending} size="md" variant="gradient" gradient={{ from: "forest.7", to: "forest.4", deg: 120 }}>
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
