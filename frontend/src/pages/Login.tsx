import { Button, Center, Paper, PasswordInput, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, post, type Me } from "../api";

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const qc = useQueryClient();

  // Ensures the csrftoken cookie is set before the login POST.
  useEffect(() => {
    api("/auth/me/").catch(() => undefined);
  }, []);

  const login = useMutation({
    mutationFn: () => post<Me>("/auth/login/", { username, password }),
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
              <Title order={3} c="grape">
                Pbonica
              </Title>
              <Text size="sm" c="dimmed">
                Beauty network operations
              </Text>
            </div>
            <TextInput label="Username" value={username} onChange={(e) => setUsername(e.currentTarget.value)} autoFocus required />
            <PasswordInput label="Password" value={password} onChange={(e) => setPassword(e.currentTarget.value)} required />
            <Button type="submit" loading={login.isPending}>
              Sign in
            </Button>
          </Stack>
        </form>
      </Paper>
    </Center>
  );
}
