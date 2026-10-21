import { Button, Tooltip } from "@mantine/core";
import { IconFileSpreadsheet } from "@tabler/icons-react";

import { downloadCsv, type CsvColumn } from "../lib/csv";

/** Exports rows the page holds (filtered and sorted as shown) to CSV. */
export function CsvButton<T>({ name, columns, rows, label = "CSV" }: { name: string; columns: CsvColumn<T>[]; rows: T[]; label?: string }) {
  return (
    <Tooltip label={`Download ${rows.length} row${rows.length === 1 ? "" : "s"} as CSV`}>
      <Button size="xs" variant="default" leftSection={<IconFileSpreadsheet size={14} />} disabled={!rows.length} onClick={() => downloadCsv(name, columns, rows)}>
        {label}
      </Button>
    </Tooltip>
  );
}

/** A list the server exports itself (paginated on screen): every row the current filters match. */
export function CsvLink({ href, label = "CSV" }: { href: string; label?: string }) {
  return (
    <Tooltip label="Download every matching row as CSV, not only this page">
      <Button size="xs" variant="default" leftSection={<IconFileSpreadsheet size={14} />} component="a" href={href}>
        {label}
      </Button>
    </Tooltip>
  );
}
