import type { GanttItem } from "./GanttChart";

const terminalStatuses = new Set(["closed", "resolved", "cancelled", "rejected"]);
const dayMs = 24 * 60 * 60 * 1000;

function dateValue(value?: string | null): number | null {
  if (!value) return null;
  const date = value.slice(0, 10);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match) return null;
  const parsed = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (
    parsed.getFullYear() !== Number(match[1]) ||
    parsed.getMonth() !== Number(match[2]) - 1 ||
    parsed.getDate() !== Number(match[3])
  ) {
    return null;
  }
  return parsed.getTime();
}

function asDay(value: string | Date): number {
  if (value instanceof Date) return new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
  return dateValue(value) ?? dateValue(new Date().toISOString().slice(0, 10))!;
}

export function getScheduleRisk(
  item: GanttItem,
  today: string | Date = new Date(),
): { overdueDays: number; overEstimateMs: number } {
  if (terminalStatuses.has(item.status)) return { overdueDays: 0, overEstimateMs: 0 };
  const due = dateValue(item.due_date);
  const todayValue = asDay(today);
  return {
    overdueDays: due !== null && due < todayValue ? Math.floor((todayValue - due) / dayMs) : 0,
    overEstimateMs:
      (item.time_estimate_ms ?? 0) > 0
        ? Math.max(0, (item.actual_time_ms ?? 0) - (item.time_estimate_ms ?? 0))
        : 0,
  };
}
