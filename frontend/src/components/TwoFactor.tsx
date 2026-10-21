import { Alert, Button, Code, Group, Modal, PasswordInput, PinInput, Stack, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, type Me } from "../api";
import { notifyOk } from "./notify";

/** Scan the QR code (or type the key) in an authenticator app, then confirm with its current code. */
export function TwoFactorSetup({ onDone }: { onDone?: () => void }) {
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const setup = useQuery({
    queryKey: ["2fa-setup"],
    queryFn: () => api<{ secret: string; uri: string; qr_svg: string }>("/auth/2fa/setup/"),
    staleTime: Infinity,
    gcTime: 0,
  });
  const confirm = useMutation({
    mutationFn: () => post<Me>("/auth/2fa/confirm/", { code }),
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      notifyOk("Two-factor authentication is on");
      onDone?.();
    },
    onError: () => setCode(""),
  });
  return (
    <Stack>
      <Text size="sm">
        1. In an authenticator app (Google Authenticator, 1Password, Authy…) add an account by scanning this code.
      </Text>
      {setup.data && (
        <>
          <div
            style={{ width: 200, height: 200, background: "white", padding: 8, borderRadius: 8 }}
            // generated server-side from the otpauth URI by the qrcode library: plain SVG paths
            dangerouslySetInnerHTML={{ __html: setup.data.qr_svg }}
          />
          <Text size="xs" c="dimmed">
            Or type the key: <Code>{setup.data.secret}</Code>
          </Text>
        </>
      )}
      <Text size="sm">2. Enter the 6-digit code the app shows.</Text>
      <PinInput length={6} type="number" oneTimeCode value={code} onChange={setCode} onComplete={() => confirm.mutate()} />
      <Button onClick={() => confirm.mutate()} disabled={code.length !== 6} loading={confirm.isPending} w="fit-content">
        Turn on
      </Button>
    </Stack>
  );
}

/** Header button: set up, or turn off with password and a current code. */
export function TwoFactorModal({ opened, onClose, enabled }: { opened: boolean; onClose: () => void; enabled: boolean }) {
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const disable = useMutation({
    mutationFn: () => post<Me>("/auth/2fa/disable/", { password, code }),
    onSuccess: (me) => {
      qc.setQueryData(["me"], me);
      notifyOk("Two-factor authentication is off");
      setPassword("");
      setCode("");
      onClose();
    },
  });
  return (
    <Modal opened={opened} onClose={onClose} title="Two-factor authentication">
      {enabled ? (
        <Stack>
          <Alert color="teal" variant="light">
            On: signing in needs your password and a code from your authenticator app.
          </Alert>
          <Text size="sm">To turn it off (for example, to move to a new phone), confirm with both:</Text>
          <PasswordInput label="Password" value={password} onChange={(e) => setPassword(e.currentTarget.value)} />
          <PinInput length={6} type="number" oneTimeCode value={code} onChange={setCode} />
          <Group justify="end">
            <Button color="red" variant="light" onClick={() => disable.mutate()} disabled={!password || code.length !== 6} loading={disable.isPending}>
              Turn off
            </Button>
          </Group>
        </Stack>
      ) : (
        opened && <TwoFactorSetup onDone={onClose} />
      )}
    </Modal>
  );
}
