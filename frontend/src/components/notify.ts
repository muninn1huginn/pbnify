import { notifications } from "@mantine/notifications";

export function notifyError(error: unknown) {
  notifications.show({ color: "red", title: "Error", message: error instanceof Error ? error.message : String(error) });
}

export function notifyOk(message: string) {
  notifications.show({ color: "teal", message });
}
