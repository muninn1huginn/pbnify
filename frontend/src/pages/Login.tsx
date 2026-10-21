import { Button, Center, Paper, PasswordInput, PinInput, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, api, post, type Me } from "../api";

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
    <Center h="100vh" p="md">
      <Paper withBorder shadow="sm" p="xl" w="100%" maw={380}>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            login.mutate();
          }}
        >
          <Stack>
            <div>
              <Title order={3} c="var(--mantine-primary-color-filled)">
                Pbonica
              </Title>
            </div>
            <TextInput label="Username" value={username} onChange={(e) => setUsername(e.currentTarget.value)} autoFocus required />
            <PasswordInput label="Password" value={password} onChange={(e) => setPassword(e.currentTarget.value)} required />
            {needCode && (
              <div>
                <Text size="sm" fw={500} mb={4}>
                  Code from your authenticator app
                </Text>
                <PinInput length={6} type="number" oneTimeCode autoFocus value={code} onChange={setCode} onComplete={() => login.mutate()} />
              </div>
            )}
            <Button type="submit" loading={login.isPending}>
              Sign in
            </Button>
          </Stack>
        </form>
      </Paper>
    </Center>
  );
}
