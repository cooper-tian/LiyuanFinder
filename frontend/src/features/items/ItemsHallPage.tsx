import { useEffect, useMemo, useState, type FormEvent } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  Search,
  ChevronLeft,
  ChevronRight,
  SlidersHorizontal,
  ChevronDown,
  ChevronUp,
  RotateCcw,
} from "lucide-react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { m } from "motion/react";
import { fetchBootstrap, fetchItemsList, itemsKeys } from "@/shared/api/queries";
import type { PublicItem } from "@/shared/api/types";
import { ItemCard } from "@/shared/components/ItemCard";
import { ItemDetailDrawer } from "@/shared/components/ItemDetailDrawer";
import {
  SmoothCollapse,
  StaggerCard,
  SPRING_INDICATOR,
} from "@/shared/components/MotionPrimitives";
import { useI18n } from "@/shared/i18n";
import { cn } from "@/shared/lib/format";

const PAGE_SIZE = 12;

export function ItemsHallPage() {
  const { t, campusLabel, categoryLabel } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();

  // 全部已应用筛选条件统一由 URL searchParams 保存，浏览器后退可完整恢复列表状态
  const itemType = (searchParams.get("type") as "all" | "lost" | "found") || "all";
  const category = searchParams.get("category") || "全部";
  const campus = searchParams.get("campus") || "全部";
  const status =
    (searchParams.get("status") as "open" | "all" | "returned" | "revoked") || "open";
  const sortBy =
    (searchParams.get("sortBy") as "created_at" | "event_time" | "relevance") || "created_at";
  const dateFrom = searchParams.get("dateFrom") || "";
  const dateTo = searchParams.get("dateTo") || "";
  const appliedKeyword = searchParams.get("query") || "";
  const page = Math.max(1, Number(searchParams.get("page") || "1") || 1);

  const [keywordInput, setKeywordInput] = useState(appliedKeyword);
  const [draftCategory, setDraftCategory] = useState(category);
  const [draftStatus, setDraftStatus] = useState(status);
  const [draftDateFrom, setDraftDateFrom] = useState(dateFrom);
  const [draftDateTo, setDraftDateTo] = useState(dateTo);
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const [drawerItem, setDrawerItem] = useState<PublicItem | null>(null);

  // URL 变化（如从首页跳入或按浏览器后退）时同步草稿输入值
  useEffect(() => {
    setKeywordInput(appliedKeyword);
    setDraftCategory(category);
    setDraftStatus(status);
    setDraftDateFrom(dateFrom);
    setDraftDateTo(dateTo);
  }, [appliedKeyword, category, status, dateFrom, dateTo]);

  const dateInvalid = Boolean(draftDateFrom && draftDateTo && draftDateFrom > draftDateTo);

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
    staleTime: 60_000,
  });

  const queryParams = useMemo(
    () => ({
      itemType,
      category,
      campus,
      status,
      sortBy,
      dateFrom,
      dateTo,
      query: appliedKeyword,
      page,
      pageSize: PAGE_SIZE,
    }),
    [itemType, category, campus, status, sortBy, dateFrom, dateTo, appliedKeyword, page],
  );

  const { data, isLoading, isFetching, isPlaceholderData, isError, error, refetch } = useQuery({
    queryKey: itemsKeys.list(queryParams),
    queryFn: ({ signal }) => fetchItemsList(queryParams, signal),
    placeholderData: keepPreviousData,
  });

  function updateUrlParams(patch: Record<string, string | null>, resetPage = true) {
    const next = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(patch)) {
      if (!v || v === "全部" || (k === "type" && v === "all") || (k === "status" && v === "open") || (k === "sortBy" && v === "created_at") || (k === "page" && v === "1")) {
        next.delete(k);
      } else {
        next.set(k, v);
      }
    }
    if (resetPage) next.delete("page");
    setSearchParams(next, { replace: true });
  }

  function handleSearch(e: FormEvent) {
    e.preventDefault();
    if (dateInvalid) return;
    updateUrlParams({
      query: keywordInput.trim() || null,
      category: draftCategory,
      status: draftStatus,
      dateFrom: draftDateFrom || null,
      dateTo: draftDateTo || null,
    });
  }

  function handleApplyMoreFilters() {
    if (dateInvalid) return;
    updateUrlParams({
      query: keywordInput.trim() || null,
      category: draftCategory,
      status: draftStatus,
      dateFrom: draftDateFrom || null,
      dateTo: draftDateTo || null,
    });
    setShowMoreFilters(false);
  }

  function handleReset() {
    setKeywordInput("");
    setDraftCategory("全部");
    setDraftStatus("open");
    setDraftDateFrom("");
    setDraftDateTo("");
    setShowMoreFilters(false);
    setSearchParams({}, { replace: true });
  }

  const advancedCount =
    (category !== "全部" ? 1 : 0) +
    (status !== "open" ? 1 : 0) +
    (dateFrom ? 1 : 0) +
    (dateTo ? 1 : 0);

  const hasAnyFilter = Boolean(
    itemType !== "all" || campus !== "全部" || appliedKeyword.trim() || advancedCount > 0,
  );

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const campuses = ["全部", ...(bootstrap?.campuses ?? ["粤海校区", "丽湖校区"])];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] md:text-[24px]">
            {t("历史物品档案", "Item archive")}
          </h1>
          <p className="mt-1 text-[13.5px] text-[#52525B]">
            {t(
              "按类型、校区、类别与关键词检索公开失物和拾物线索",
              "Browse and filter public lost and found reports across both campuses",
            )}
          </p>
        </div>
      </div>

      {/* 分层筛选栏：类型分段 + 搜索 + 校区常显；次级条件收进「更多筛选」 */}
      <form
        onSubmit={handleSearch}
        className="space-y-3 rounded-xl border border-[#E6E6E4] bg-white p-4"
      >
        <div className="flex flex-col gap-3 md:flex-row md:items-center">
          {/* 类型分段优先 */}
          <div className="inline-flex shrink-0 rounded-lg border border-[#E6E6E4] bg-[#F4F4F5] p-0.5">
            {(
              [
                { key: "all", label: t("全部", "All") },
                { key: "found", label: t("拾到的", "Found") },
                { key: "lost", label: t("丢失的", "Lost") },
              ] as const
            ).map((tab) => {
              const active = itemType === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => updateUrlParams({ type: tab.key })}
                  className={cn(
                    "relative min-h-[36px] flex-1 rounded-md px-3.5 text-xs transition-colors md:flex-none",
                    active ? "font-semibold text-[#18181B]" : "text-[#52525B] hover:text-[#18181B]",
                  )}
                >
                  {active && (
                    <m.span
                      layoutId="hall-type-pill"
                      transition={SPRING_INDICATOR}
                      className="surface-elevated absolute inset-0 rounded-md bg-white"
                    />
                  )}
                  <span className="relative z-10">{tab.label}</span>
                </button>
              );
            })}
          </div>

          {/* 关键词搜索框 */}
          <div className="flex flex-1 gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#A1A1AA]" />
              <input
                type="text"
                value={keywordInput}
                onChange={(e) => setKeywordInput(e.target.value)}
                placeholder={t(
                  "输入物品、地点或完整编号（如：耳机 / 汇典楼 / F000001）",
                  "Search item, building, or ID (e.g. earbuds / F000001)",
                )}
                className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white pl-9 pr-3 text-sm text-[#18181B] outline-none transition-colors focus:border-[#7A1B33]"
              />
            </div>
            <button
              type="submit"
              disabled={dateInvalid}
              className="btn-obsidian min-h-[40px] shrink-0 rounded-md px-4 text-sm font-medium disabled:opacity-50"
            >
              {t("查询", "Search")}
            </button>
          </div>
        </div>

        {/* 第二行：校区常显 + 更多筛选开关 + 重置 */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-[#EFEFEF] pt-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-0.5 text-xs text-[#71717A]">{t("校区：", "Campus:")}</span>
            {campuses.map((c) => {
              const active = campus === c;
              return (
                <button
                  key={c}
                  type="button"
                  onClick={() => updateUrlParams({ campus: c })}
                  className={cn(
                    "min-h-[32px] rounded-full border px-3 text-xs transition-colors",
                    active
                      ? "border-[#7A1B33] bg-[#7A1B33] font-medium text-white"
                      : "border-[#E4E4E7] bg-white text-[#52525B] hover:border-[#C4C4CC] hover:text-[#18181B]",
                  )}
                >
                  {campusLabel(c)}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              aria-expanded={showMoreFilters}
              onClick={() => setShowMoreFilters((v) => !v)}
              className={cn(
                "btn-secondary inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-3 text-xs font-medium",
                advancedCount > 0 && "border-[#E6C7CF] bg-[#FBF4F6] text-[#7A1B33]",
              )}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              <span>
                {advancedCount > 0
                  ? t(`更多筛选（已选 ${advancedCount} 项）`, `More Filters (${advancedCount})`)
                  : t("更多筛选", "More Filters")}
              </span>
              {showMoreFilters ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>

            {hasAnyFilter && (
              <button
                type="button"
                onClick={handleReset}
                className="inline-flex min-h-[34px] items-center gap-1 rounded-md px-2.5 text-xs text-[#71717A] hover:bg-[#F4F4F5] hover:text-[#18181B]"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>{t("清除筛选", "Clear")}</span>
              </button>
            )}
          </div>
        </div>

        {/* 折叠区：类别、状态与起止日期（统一应用，避免手机首屏被 6 个筛选占满） */}
        <SmoothCollapse open={showMoreFilters}>
          <div className="space-y-3 rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="space-y-1 text-xs text-[#52525B]">
                <span>{t("物品类别", "Category")}</span>
                <select
                  value={draftCategory}
                  onChange={(e) => setDraftCategory(e.target.value)}
                  className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                >
                  <option value="全部">{t("全部类别", "All Categories")}</option>
                  {(bootstrap?.categories ?? []).map((c) => (
                    <option key={c} value={c}>
                      {categoryLabel(c)}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1 text-xs text-[#52525B]">
                <span>{t("记录状态", "Status")}</span>
                <select
                  value={draftStatus}
                  onChange={(e) =>
                    setDraftStatus(e.target.value as "open" | "all" | "returned" | "revoked")
                  }
                  className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                >
                  <option value="open">{t("开放中（待认领 / 寻找中）", "Open only")}</option>
                  <option value="all">{t("全部状态", "All Statuses")}</option>
                  <option value="returned">{t("已归还", "Returned")}</option>
                  <option value="revoked">{t("已撤销", "Revoked")}</option>
                </select>
              </label>

              <label className="space-y-1 text-xs text-[#52525B]">
                <span>{t("起始日期", "From Date")}</span>
                <input
                  type="date"
                  value={draftDateFrom}
                  onChange={(e) => setDraftDateFrom(e.target.value)}
                  aria-invalid={dateInvalid}
                  className={cn(
                    "h-10 w-full rounded-md border bg-white px-2.5 text-sm text-[#18181B]",
                    dateInvalid ? "border-[#B42318]" : "border-[#E6E6E4]",
                  )}
                />
              </label>

              <label className="space-y-1 text-xs text-[#52525B]">
                <span>{t("结束日期", "To Date")}</span>
                <input
                  type="date"
                  value={draftDateTo}
                  onChange={(e) => setDraftDateTo(e.target.value)}
                  aria-invalid={dateInvalid}
                  className={cn(
                    "h-10 w-full rounded-md border bg-white px-2.5 text-sm text-[#18181B]",
                    dateInvalid ? "border-[#B42318]" : "border-[#E6E6E4]",
                  )}
                />
              </label>
            </div>

            {dateInvalid && (
              <p className="text-xs font-medium text-[#B42318]">
                {t("起始日期不能晚于结束日期，请调整后再应用。", "Start date cannot be after end date.")}
              </p>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowMoreFilters(false)}
                className="btn-secondary min-h-[36px] rounded-md px-3.5 text-xs font-medium"
              >
                {t("收起", "Close")}
              </button>
              <button
                type="button"
                disabled={dateInvalid}
                onClick={handleApplyMoreFilters}
                className="btn-primary min-h-[36px] rounded-md px-4 text-xs font-medium disabled:opacity-50"
              >
                {t("应用筛选", "Apply Filters")}
              </button>
            </div>
          </div>
        </SmoothCollapse>
      </form>

      {/* 结果计数 + 翻页载入提示 + 排序 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <span className="text-sm font-medium text-[#18181B] tabular-nums">
            {isLoading && !data
              ? t("正在载入...", "Loading...")
              : t(`共 ${total} 条记录`, `${total} items`)}
          </span>
          {isFetching && isPlaceholderData && (
            <span className="rounded bg-[#F4F4F5] px-2 py-0.5 text-xs text-[#71717A]">
              {t("正在载入下一页...", "Loading next page...")}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-xs text-[#71717A]">
          <label htmlFor="hall-sort">{t("排序", "Sort")}</label>
          <select
            id="hall-sort"
            value={sortBy}
            onChange={(e) =>
              updateUrlParams({
                sortBy: e.target.value as "created_at" | "event_time" | "relevance",
              })
            }
            className="min-h-[36px] rounded-md border border-[#E6E6E4] bg-white px-2.5 py-1.5 text-xs leading-snug text-[#18181B]"
          >
            <option value="created_at">{t("最新发布", "Newest")}</option>
            <option value="event_time">{t("发生时间", "Event Time")}</option>
            {appliedKeyword.trim() && (
              <option value="relevance">{t("关键词匹配度", "Keyword Relevance")}</option>
            )}
          </select>
        </div>
      </div>

      {/* 列表三态：断网/错误、初次加载骨架、结果网格、无命中/无记录分开显示 */}
      {isError ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#F2C6C2] bg-[#FEF3F2] px-4 py-4 text-sm text-[#B42318]">
          <div>
            <div className="font-medium">{t("查询列表失败", "Failed to load directory")}</div>
            <div className="mt-0.5 text-xs">
              {(error as Error)?.message || t("请检查网络后重试，当前筛选条件已保留。", "Please retry; your filters are preserved.")}
            </div>
          </div>
          <button
            type="button"
            onClick={() => void refetch()}
            className="min-h-[38px] rounded-md border border-[#F2C6C2] bg-white px-4 text-xs font-medium text-[#B42318]"
          >
            {t("重试", "Retry")}
          </button>
        </div>
      ) : isLoading && !data ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div
              key={idx}
              className="skeleton-shimmer h-[196px] rounded-lg border border-[#E6E6E4]"
            />
          ))}
        </div>
      ) : data && data.results.length > 0 ? (
        <>
          <div
            className={cn(
              "grid grid-cols-1 gap-4 transition-opacity md:grid-cols-2 lg:grid-cols-3",
              isPlaceholderData && "opacity-70",
            )}
          >
            {data.results.map((entry, idx) => (
              <StaggerCard key={entry.item.id} index={idx}>
                <ItemCard
                  item={entry.item}
                  relevance={entry.relevance}
                  showRelevance={Boolean(appliedKeyword.trim())}
                  onSelect={setDrawerItem}
                />
              </StaggerCard>
            ))}
          </div>

          {totalPages > 1 && (
            <div className="flex items-center justify-center gap-3 pt-2">
              <button
                type="button"
                disabled={page <= 1 || isFetching}
                onClick={() => updateUrlParams({ page: String(Math.max(1, page - 1)) }, false)}
                className="btn-secondary flex min-h-[40px] items-center gap-1 rounded-md px-3.5 text-xs disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                {t("上一页", "Prev")}
              </button>
              <span className="font-mono text-xs text-[#71717A] tabular-nums">
                {page} / {totalPages}
              </span>
              <button
                type="button"
                disabled={page >= totalPages || isFetching}
                onClick={() =>
                  updateUrlParams({ page: String(Math.min(totalPages, page + 1)) }, false)
                }
                className="btn-secondary flex min-h-[40px] items-center gap-1 rounded-md px-3.5 text-xs disabled:opacity-40"
              >
                {t("下一页", "Next")}
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </>
      ) : hasAnyFilter ? (
        <div className="flex flex-col items-center rounded-xl border border-[#E6E6E4] bg-white px-6 py-12 text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-lg bg-[#F4F4F5]">
            <MagnifyingGlass size={24} weight="duotone" className="text-[#7A1B33]" />
          </div>
          <p className="text-sm font-medium text-[#18181B]">
            {t("当前筛选条件下没有命中记录", "No items matched your current filters")}
          </p>
          <p className="mt-1 text-xs text-[#71717A]">
            {t("可以放宽关键词或日期范围，也可以直接发布失物登记。", "Try clearing filters or report a new item.")}
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2.5">
            <button
              type="button"
              onClick={handleReset}
              className="btn-secondary min-h-[40px] rounded-md px-4 text-xs font-medium"
            >
              {t("清除全部筛选", "Clear Filters")}
            </button>
            <Link
              to="/register/lost"
              className="btn-primary inline-flex min-h-[40px] items-center rounded-md px-4 text-xs font-medium"
            >
              {t("登记一件失物", "Report a Lost Item")}
            </Link>
          </div>
        </div>
      ) : (
        <div className="flex flex-col items-center rounded-xl border border-[#E6E6E4] bg-white px-6 py-12 text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-lg bg-[#F4F4F5]">
            <MagnifyingGlass size={24} weight="duotone" className="text-[#7A1B33]" />
          </div>
          <p className="text-sm font-medium text-[#18181B]">
            {t("系统当前暂无公开记录", "No public records yet")}
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2.5">
            <Link
              to="/register/lost"
              className="btn-primary inline-flex min-h-[40px] items-center rounded-md px-4 text-xs font-medium"
            >
              {t("登记失物", "Report Lost")}
            </Link>
            <Link
              to="/register/found"
              className="btn-secondary inline-flex min-h-[40px] items-center rounded-md px-4 text-xs font-medium"
            >
              {t("登记拾物", "Report Found")}
            </Link>
          </div>
        </div>
      )}

      <ItemDetailDrawer item={drawerItem} onClose={() => setDrawerItem(null)} />
    </div>
  );
}
