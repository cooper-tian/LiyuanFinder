import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatEventTime(raw?: string | null): string {
  if (!raw) return "时间未注明";
  const trimmed = raw.trim();
  if (!trimmed) return "时间未注明";
  if (!trimmed.includes("T") && !trimmed.includes(" ")) {
    const parts = trimmed.split("-");
    if (parts.length === 3) return `${parts[0]}-${parts[1]}-${parts[2]}`;
    return trimmed;
  }
  const date = new Date(trimmed);
  if (Number.isNaN(date.getTime())) return trimmed;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
    .format(date)
    .replace(/\//g, "-");
}

export function itemStatusMeta(status?: string): { label: string; className: string } {
  switch (status) {
    case "returned":
      return {
        label: "已归还",
        className: "border border-[#CBE4D6] bg-[#EDF5F0] text-[#176942]",
      };
    case "revoked":
      return {
        label: "已撤销",
        className: "border border-[#E4E4DF] bg-[#F6F6F4] text-[#71717A]",
      };
    case "merged":
      return {
        label: "已合并",
        className: "border border-[#E4E4DF] bg-[#F6F6F4] text-[#71717A]",
      };
    default:
      return {
        label: "待认领",
        className: "border border-[#E4E4DF] bg-[#FAFAFA] text-[#52525B]",
      };
  }
}
