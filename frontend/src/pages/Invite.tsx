import { Alert, Button, Center, Paper, PasswordInput, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";

import { ApiError, api, post, type Me } from "../api";
import { Wordmark } from "../components/Brand";
import { Loading } from "../components/common";

/** Someone opens the link an admin sent: they pick a username and password and are signed in. */
export default function InvitePage() {
  const { token = "" } = useParams();
  const qc = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const invite = useQuery({
    queryKey: ["invite", token],
    queryFn: () => api<{ role: string; email: string }>(`/auth/invite/${token}/`),
    retry: false,
  });
  const accept = useMutation({
    mutationFn: () => post<Me>(`/auth/invite/${token}/`, { username, password }),
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      location.assign("/");
    },
  });
  const fieldError = (name: string) => {
    const body = accept.error instanceof ApiError ? (accept.error.body as Record<string, string[]>) : null;
    return body?.[name]?.join(" ");
  };
  return (
    <Center mih="100vh" p="md">
      <Paper withBorder shadow="sm" p="xl" maw={420} w="100%">
        <Stack>
          <Wordmark size={32} />
          {invite.isLoading ? (
            <Loading />
          ) : invite.isError ? (
            <Alert color="red" variant="light">
              {invite.error.message}
            </Alert>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                accept.mutate();
              }}
            >
              <Stack>
                <div>
                  <Title order={3}>Create your account</Title>
                  <Text size="sm" c="dimmed">
                    You are invited as {invite.data?.role === "admin" ? "an admin" : "an operator"}
                    {invite.data?.email ? ` (${invite.data.email})` : ""}.
                  </Text>
                </div>
                <TextInput label="Username" value={username} onChange={(e) => setUsername(e.currentTarget.value)} error={fieldError("username")} required autoFocus />
                <PasswordInput
                  label="Password"
                  description="At least 8 characters, not only digits, not a common password"
                  value={password}
                  onChange={(e) => setPassword(e.currentTarget.value)}
                  error={fieldError("password")}
                  required
                />
                {accept.error && !fieldError("username") && !fieldError("password") && (
                  <Alert color="red" variant="light">
                    {accept.error.message}
                  </Alert>
                )}
                <Button type="submit" loading={accept.isPending}>
                  Create account
                </Button>
              </Stack>
            </form>
          )}
        </Stack>
      </Paper>
    </Center>
  );
}
