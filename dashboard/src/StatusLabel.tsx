import { STATUS_LABELS, type Status } from "./api";

export function StatusLabel({ status }: Readonly<{ status: Status }>) {
  return (
    <span className={`status status-${status}`}>{STATUS_LABELS[status]}</span>
  );
}
