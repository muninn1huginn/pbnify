import {
  Alert,
  Button,
  Group,
  Modal,
  PasswordInput,
  Stack,
} from "@mantine/core";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, post } from "../api";
import { notifyOk } from "./notify";

export const PASSWORD_RULES =
  "At least 8 characters, not only digits, not a common password";

/** The field errors of a failed form (DRF: {"field": ["message"]}). */
export function fieldErrors(
  error: unknown,
): (name: string) => string | undefined {
  const body =
    error instanceof ApiError
      ? (error.body as Record<string, string[] | undefined>)
      : null;
  return (name) => body?.[name]?.join(" ");
}

/** Header menu: a new password, with the current one. Other sessions of the account end; this one stays. */
export function PasswordModal({
  opened,
  onClose,
}: {
  opened: boolean;
  onClose: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const close = () => {
    setCurrent("");
    setNext("");
    setAgain("");
    change.reset();
    onClose();
  };
  const change = useMutation({
    mutationFn: () => post("/auth/password/", { current, new: next }),
    onSuccess: () => {
      notifyOk("Password changed: your other sessions are signed out");
      close();
    },
  });
  const err = fieldErrors(change.error);
  const mismatch = again.length > 0 && again !== next;
  return (
    <Modal opened={opened} onClose={close} title="Change password">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!mismatch) change.mutate();
        }}
      >
        <Stack>
          <PasswordInput
            label="Current password"
            value={current}
            onChange={(e) => setCurrent(e.currentTarget.value)}
            error={err("current")}
            required
            autoFocus
            autoComplete="current-password"
          />
          <PasswordInput
            label="New password"
            description={PASSWORD_RULES}
            value={next}
            onChange={(e) => setNext(e.currentTarget.value)}
            error={err("new")}
            required
            autoComplete="new-password"
          />
          <PasswordInput
            label="New password again"
            value={again}
            onChange={(e) => setAgain(e.currentTarget.value)}
            error={mismatch ? "Not the same" : undefined}
            required
            autoComplete="new-password"
          />
          {change.error && !err("current") && !err("new") && (
            <Alert color="red" variant="light">
              {change.error.message}
            </Alert>
          )}
          <Group justify="end">
            <Button
              type="submit"
              loading={change.isPending}
              disabled={!current || !next || mismatch}
            >
              Change password
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
