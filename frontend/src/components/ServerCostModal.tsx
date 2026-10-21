import { Button, Group, Modal, NumberInput, Stack } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { post, type Server } from "../api";
import { notifyOk } from "./notify";

/** The monthly cost of a server, set by hand (Servers and the Costs tab both open it). */
export default function ServerCostModal({
  server,
  onClose,
}: {
  server: Pick<Server, "id" | "name" | "monthly_cost" | "provider_type">;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [value, setValue] = useState<number | string>(Number(server.monthly_cost || 0));
  const save = useMutation({
    mutationFn: () => post<Server>(`/servers/${server.id}/cost/`, { monthly_cost: value }),
    onSuccess: (s) => {
      notifyOk(`${server.name}: $${s.monthly_cost} a month`);
      qc.invalidateQueries({ queryKey: ["servers"] });
      qc.invalidateQueries({ queryKey: ["costs"] });
      onClose();
    },
  });
  const fromApi = server.provider_type !== "manual" && server.provider_type !== "fake";
  return (
    <Modal opened onClose={onClose} title={`Monthly cost of ${server.name}`}>
      <Stack>
        <NumberInput
          label="USD per month"
          description={
            fromApi
              ? "The provider's daily sync replaces this with the plan price from its API."
              : "Own servers have no billing API: what the machine costs you (hosting, power, a share of the host)."
          }
          min={0}
          decimalScale={2}
          prefix="$"
          value={value}
          onChange={setValue}
          data-autofocus
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={value === ""}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
