import type { QueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/shared/api/client";
import type {
  BootstrapResponse,
  ItemDetailResponse,
  ItemsListResponse,
  ItemsSummaryResponse,
} from "@/shared/api/types";

export interface ItemsListParams {
  itemType?: "all" | "lost" | "found";
  status?: "open" | "all" | "returned" | "revoked";
  category?: string;
  campus?: string;
  query?: string;
  dateFrom?: string;
  dateTo?: string;
  sortBy?: "created_at" | "event_time" | "relevance";
  page?: number;
  pageSize?: number;
}

export const itemsKeys = {
  all: ["items"] as const,
  summary: () => [...itemsKeys.all, "summary"] as const,
  lists: () => [...itemsKeys.all, "list"] as const,
  list: (params: ItemsListParams) => [...itemsKeys.lists(), params] as const,
  details: () => [...itemsKeys.all, "detail"] as const,
  detail: (itemType: "lost" | "found", itemId: string) =>
    [...itemsKeys.details(), itemType, itemId] as const,
  translation: (itemType: string, itemId: string, lang: "en" | "zh") =>
    [...itemsKeys.all, "translation", itemType, itemId, lang] as const,
};

export function fetchBootstrap(signal?: AbortSignal) {
  return apiRequest<BootstrapResponse>("/api/meta/bootstrap", { signal });
}

export function fetchItemsSummary(signal?: AbortSignal) {
  return apiRequest<ItemsSummaryResponse>("/api/items/summary", { signal });
}

export function fetchItemsList(params: ItemsListParams, signal?: AbortSignal) {
  const sp = new URLSearchParams({
    item_type: params.itemType ?? "all",
    status: params.status ?? "open",
    sort_by: params.sortBy ?? "created_at",
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 12),
  });
  if (params.category && params.category !== "全部") sp.set("category", params.category);
  if (params.campus && params.campus !== "全部") sp.set("campus", params.campus);
  if (params.dateFrom) sp.set("date_from", `${params.dateFrom}T00:00:00+08:00`);
  if (params.dateTo) sp.set("date_to", `${params.dateTo}T23:59:59+08:00`);
  if (params.query?.trim()) sp.set("query", params.query.trim());
  return apiRequest<ItemsListResponse>(`/api/items?${sp.toString()}`, { signal });
}

export function fetchItemDetail(
  itemType: "lost" | "found",
  itemId: string,
  signal?: AbortSignal,
) {
  return apiRequest<ItemDetailResponse>(
    `/api/items/${encodeURIComponent(itemType)}/${encodeURIComponent(itemId)}`,
    { signal },
  );
}

/** 登记或补充信息写回后，精准失效全部物品列表、汇总与详情缓存（含首页、大厅、匹配和认领选择器） */
export function invalidateAllItemQueries(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: itemsKeys.all });
}
