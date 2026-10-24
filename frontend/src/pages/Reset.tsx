import {
  Alert,
  Button,
  Center,
  Paper,
  PasswordInput,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";

import { api, post } from "../api";
import { Wordmark } from "../components/Brand";
import { Loading } from "../components/common";
import { PASSWORD_RULES, fieldErrors } from "../components/Password";

/** Someone opens the reset link an admin made: a new password, then the usual sign-in. */
export default function ResetPage() {
  const { token = "" } = useParams();
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const reset = useQuery({
    queryKey: ["reset", token],
    queryFn: () =>
      api<{ username: string; reset_2fa: boolean }>(`/auth/reset/${token}/`),
    retry: false,
    staleTime: Infinity,
  });
  const save = useMutation({
    mutationFn: () => post(`/auth/reset/${token}/`, { password }),
  });
  const err = fieldErrors(save.error);
  const mismatch = again.length > 0 && again !== password;
  return (
    <Center mih="100vh" p="md">
      <Paper withBorder shadow="sm" p="xl" maw={420} w="100%">
        <Stack>
          <Wordmark size={32} />
          {reset.isLoading ? (
            <Loading />
          ) : save.isSuccess ? (
            <>
              <Alert color="teal" variant="light" title="Password set">
                {reset.data?.reset_2fa
                  ? "Sign in with it: you will set up your authenticator app again right after."
                  : "Sign in with it and your authenticator code."}
              </Alert>
              <Button component="a" href="/login">
                Sign in
              </Button>
            </>
          ) : reset.isError ? (
            <Alert color="red" variant="light">
              {reset.error.message}
            </Alert>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!mismatch) save.mutate();
              }}
            >
              <Stack>
                <div>
                  <Title order={3}>Set a new password</Title>
                  <Text size="sm" c="dimmed">
                    For {reset.data?.username}. The link works once.
                    {reset.data?.reset_2fa &&
                      " Your authenticator app is reset too: you set it up again after signing in."}
                  </Text>
                </div>
                <PasswordInput
                  label="New password"
                  description={PASSWORD_RULES}
                  value={password}
                  onChange={(e) => setPassword(e.currentTarget.value)}
                  error={err("password")}
                  required
                  autoFocus
                  autoComplete="new-password"
                />
                <PasswordInput
                  label="Again"
                  value={again}
                  onChange={(e) => setAgain(e.currentTarget.value)}
                  error={mismatch ? "Not the same" : undefined}
                  required
                  autoComplete="new-password"
                />
                {save.error && !err("password") && (
                  <Alert color="red" variant="light">
                    {save.error.message}
                  </Alert>
                )}
                <Button
                  type="submit"
                  loading={save.isPending}
                  disabled={!password || mismatch}
                >
                  Set password
                </Button>
              </Stack>
            </form>
          )}
        </Stack>
      </Paper>
    </Center>
  );
}
