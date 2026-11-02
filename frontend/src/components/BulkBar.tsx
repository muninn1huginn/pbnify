/** What is chosen in a list and what can be done to all of it at once: shown while something is chosen. */
import { Button, Card, Group, Text } from "@mantine/core";
import type { ReactNode } from "react";

export default function BulkBar({ count, onClear, note, children }: { count: number; onClear: () => void; note?: ReactNode; children: ReactNode }) {
  if (!count) return null;
  return (
    <Card withBorder padding="xs" bg="var(--mantine-primary-color-light)">
      <Group gap="xs" align="center">
        <Text size="sm" fw={600}>
          {count} selected
        </Text>
        {children}
        <Button size="xs" variant="subtle" onClick={onClear}>
          Clear
        </Button>
      </Group>
      {note && (
        <Text size="xs" c="dimmed" mt={4}>
          {note}
        </Text>
      )}
    </Card>
  );
}
