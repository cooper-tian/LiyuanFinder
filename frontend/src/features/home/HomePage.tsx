import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, ArrowUpRight, Search } from "lucide-react";
import {
  ChatCircleText,
  HandHeart,
  Package,
  Tray,
} from "@phosphor-icons/react";
import { m } from "motion/react";
import {
  fetchBootstrap,
  fetchItemsList,
  fetchItemsSummary,
  itemsKeys,
} from "@/shared/api/queries";
import type { PublicItem } from "@/shared/api/types";
import { ItemCard } from "@/shared/components/ItemCard";
import { ItemDetailDrawer } from "@/shared/components/ItemDetailDrawer";
import {
  SpotlightLink,
  StaggerCard,
  SPRING_INDICATOR,
} from "@/shared/components/MotionPrimitives";
import { useI18n } from "@/shared/i18n";
import { cn } from "@/shared/lib/format";

const HOT_CATEGORIES = ["全部", "电子产品", "证件卡类", "生活用品", "箱包钥匙", "学习用品"];

export function HomePage() {
  const navigate = useNavigate();
  const { t, campusLabel, categoryLabel } = useI18n();
  const [searchInput, setSearchInput] = useState("");
  const [selectedCampus, setSelectedCampus] = useState("全部");
  const [drawerItem, setDrawerItem] = useState<PublicItem | null>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // 快捷键 `/` 聚焦首页搜索框
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      const isEditable =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (!isEditable && e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        window.requestAnimationFrame(() => searchInputRef.current?.focus());
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
    staleTime: 60_000,
  });

  const { data: summary, isLoading: loadingSummary } = useQuery({
    queryKey: itemsKeys.summary(),
    queryFn: ({ signal }) => fetchItemsSummary(signal),
  });

  const feedParams = useMemo(
    () => ({
      itemType: "found" as const,
      status: "open" as const,
      campus: selectedCampus,
      sortBy: "created_at" as const,
      page: 1,
      pageSize: 6,
    }),
    [selectedCampus],
  );

  const {
    data: feed,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: itemsKeys.list(feedParams),
    queryFn: ({ signal }) => fetchItemsList(feedParams, signal),
  });

  /** 首页搜索与类目筛选直接带条件跳入物品大厅，统一计数、排序与分页 */
  function navigateToHall(opts: { query?: string; category?: string }) {
    const sp = new URLSearchParams();
    if (opts.query?.trim()) sp.set("query", opts.query.trim());
    if (opts.category && opts.category !== "全部") sp.set("category", opts.category);
    if (selectedCampus !== "全部") sp.set("campus", selectedCampus);
    const qs = sp.toString();
    navigate(qs ? `/items?${qs}` : "/items");
  }

  function handleSearch(e: FormEvent) {
    e.preventDefault();
    navigateToHall({ query: searchInput });
  }

  const campuses = ["全部", ...(bootstrap?.campuses ?? ["粤海校区", "丽湖校区"])];
  const categoryChips =
    bootstrap?.categories && bootstrap.categories.length > 0
      ? ["全部", ...bootstrap.categories.slice(0, 5)]
      : HOT_CATEGORIES;
  const llmConfigured = Boolean(bootstrap?.capabilities?.llm?.configured);

  const serviceSteps = [
    {
      num: "01",
      title: t("先查线索或登记", "Search or Report"),
      desc: t(
        "按关键词、校区、类别快速排查公开招领记录；未找到时用一句话登记失物，系统自动协助比对。",
        "Search public listings by item, building, or ID first. If not found, report in plain text to match against new items.",
      ),
    },
    {
      num: "02",
      title: t("隐蔽特征防冒领", "Private Verification"),
      desc: t(
        "拾物可设置不公开的开放式验证问题；答案仅在服务端受限库比对，绝不回显或发给模型。",
        "Finders may set private verification questions checked strictly server-side—never shown publicly.",
      ),
    },
    {
      num: "03",
      title: t("双校区线下核验交接", "In-Person Handover"),
      desc: t(
        "粤海校区（汇典楼 / 各楼宇服务台）与丽湖校区（启明楼 / 物业前台）经工作人员核验后归还。",
        "Staff at Yuehai (Huidian Bldg) and Lihu (Qiming Bldg) desks confirm ownership before handover.",
      ),
    },
  ];

  return (
    <div>
      {/* BAND 1：清透瓷白点阵顶区 · 12 栏非对称编辑式首屏 */}
      <section className="bg-architectural-grid border-b border-[#E6E6E4]">
        <div className="mx-auto max-w-[1180px] px-4 py-10 md:px-6 md:py-13">
          <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-12 lg:gap-10">
            {/* 左侧 7 栏 */}
            <div className="space-y-6 lg:col-span-7">
              <div>
                <div className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.14em] text-[#7A1B33]">
                  <span>SZU CAMPUS SERVICE</span>
                  <span className="h-px w-5 bg-[#D4D4D8]" />
                  <span>{t("粤海 · 丽湖", "Yuehai · Lihu")}</span>
                </div>
                <h1 className="mt-2.5 text-[30px] font-semibold leading-[1.14] tracking-[-0.03em] text-[#18181B] md:text-[40px]">
                  {t("荔园失物招领", "SZU Lost & Found")}
                </h1>
                <p className="mt-2.5 max-w-xl text-sm leading-6 text-[#52525B]">
                  {t(
                    "面向深圳大学两校区师生的公开招领检索、多维特征排查与线下核验服务。",
                    "Campus-wide lost & found registry, smart matching, and staff-verified handover for Shenzhen University.",
                  )}
                </p>
              </div>

              <form
                onSubmit={handleSearch}
                className="surface-elevated search-halo flex h-[54px] items-center gap-2 rounded-lg border border-[#DCDCD9] bg-white px-2"
              >
                <Search className="ml-2.5 h-[18px] w-[18px] shrink-0 text-[#71717A]" />
                <input
                  ref={searchInputRef}
                  type="text"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder={t(
                    "输入物品、地点或完整编号（如：耳机 / 汇典楼 / F000001）",
                    "Search item, building, or full ID (e.g. earbuds / F000001)",
                  )}
                  className="h-full min-w-0 flex-1 bg-transparent px-1.5 text-[14px] text-[#18181B] outline-none placeholder:text-[#A1A1AA]"
                />
                {!searchInput && (
                  <kbd className="hidden rounded border border-[#E6E6E4] bg-[#F9F9F8] px-1.5 py-0.5 text-[11px] font-medium text-[#71717A] sm:inline-block">
                    /
                  </kbd>
                )}

                {llmConfigured && (
                  <Link
                    to="/agent"
                    title={t("用自然语言向智能助手提问", "Ask the AI assistant")}
                    className="btn-secondary hidden h-9 shrink-0 items-center gap-1.5 rounded-md px-3 text-xs font-medium sm:inline-flex"
                  >
                    <ChatCircleText size={15} weight="duotone" className="text-[#7A1B33]" />
                    <span>{t("问助手", "Ask AI")}</span>
                  </Link>
                )}

                <button
                  type="submit"
                  className="btn-obsidian h-9 shrink-0 rounded-md px-5 text-sm font-medium"
                >
                  {t("搜索", "Search")}
                </button>
              </form>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-0.5 text-xs text-[#71717A]">
                  {t("按类目逛大厅：", "Browse:")}
                </span>
                {categoryChips.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => navigateToHall({ category: cat })}
                    className="whitespace-nowrap rounded-full border border-[#E4E4E7] bg-white px-2.5 py-1 text-xs text-[#52525B] transition-colors hover:border-[#18181B] hover:text-[#18181B]"
                  >
                    {categoryLabel(cat)}
                  </button>
                ))}
              </div>
            </div>

            {/* 右侧 5 栏：堆叠双主卡 + 实时台账 */}
            <div className="space-y-3 lg:col-span-5">
              <SpotlightLink
                to="/register/lost"
                className="spotlight-primary group flex min-h-[76px] items-center justify-between rounded-lg bg-[#7A1B33] px-5 py-4 text-white hover:bg-[#611327]"
              >
                <div className="relative z-10 flex items-center gap-3.5">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-white/12 transition-colors group-hover:bg-white/18">
                    <Package size={22} weight="duotone" className="text-white" />
                  </div>
                  <div>
                    <div className="text-[16px] font-semibold tracking-[-0.01em]">
                      {t("我丢了东西", "I Lost Something")}
                    </div>
                    <div className="mt-0.5 text-xs text-white/75">
                      {t("发布失物登记，自动排查相似拾物", "Post a lost item and find matches")}
                    </div>
                  </div>
                </div>
                <span className="relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/15 transition-colors group-hover:bg-white/25">
                  <ArrowUpRight className="h-4 w-4 text-white transition-transform duration-150 group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
                </span>
              </SpotlightLink>

              <SpotlightLink
                to="/register/found"
                className="surface-elevated spotlight-light group flex min-h-[76px] items-center justify-between rounded-lg border border-[#E6E6E4] bg-white px-5 py-4 text-[#18181B]"
              >
                <div className="relative z-10 flex items-center gap-3.5">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-[#F9F0F2] transition-colors group-hover:bg-[#F2DFE4]">
                    <HandHeart size={22} weight="duotone" className="text-[#7A1B33]" />
                  </div>
                  <div>
                    <div className="text-[16px] font-semibold tracking-[-0.01em] text-[#18181B]">
                      {t("我捡到东西", "I Found Something")}
                    </div>
                    <div className="mt-0.5 text-xs text-[#71717A]">
                      {t("录入公开特征与保管线索，可选设验证题", "Log found item, handover clue & quiz")}
                    </div>
                  </div>
                </div>
                <span className="relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[#E6E6E4] bg-[#F9F9F8] text-[#52525B] transition-colors group-hover:border-[#7A1B33] group-hover:text-[#7A1B33]">
                  <ArrowUpRight className="h-4 w-4 transition-transform duration-150 group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
                </span>
              </SpotlightLink>

              {/* 实时台账（全部来自后端实时接口，未返回时显示骨架占位而非 0） */}
              <div className="grid grid-cols-3 divide-x divide-[#E6E6E4] rounded-lg border border-[#E6E6E4] bg-white py-3 text-center tabular-nums">
                <div>
                  <div className="font-mono text-base font-semibold text-[#18181B]">
                    {loadingSummary ? (
                      <span className="skeleton-shimmer inline-block h-5 w-8 rounded align-middle" />
                    ) : (
                      summary?.open_found_count ?? "—"
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[#71717A]">
                    {t("在招领物品", "Open Found")}
                  </div>
                </div>
                <div>
                  <div className="font-mono text-base font-semibold text-[#18181B]">
                    {loadingSummary ? (
                      <span className="skeleton-shimmer inline-block h-5 w-8 rounded align-middle" />
                    ) : (
                      summary?.lost_count ?? "—"
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[#71717A]">
                    {t("失物登记数", "Lost Reports")}
                  </div>
                </div>
                <div>
                  <div className="font-mono text-base font-semibold text-[#266A4A]">
                    {loadingSummary ? (
                      <span className="skeleton-shimmer inline-block h-5 w-8 rounded align-middle" />
                    ) : (
                      summary?.returned_count ?? "—"
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[#71717A]">
                    {t("已成功归还", "Returned")}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* BAND 2：纯白全宽画廊带（固定展示最近 6 条开放招领） */}
      <section className="border-b border-[#E6E6E4] bg-white">
        <div className="mx-auto max-w-[1180px] space-y-5 px-4 py-10 md:px-6 md:py-11">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#71717A]">
                PUBLIC REGISTRY
              </div>
              <div className="mt-1 flex items-baseline gap-3">
                <h2 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums md:text-[22px]">
                  {t("最新招领", "Latest Found Items")}
                </h2>
                <Link
                  to={
                    selectedCampus !== "全部"
                      ? `/items?type=found&campus=${encodeURIComponent(selectedCampus)}`
                      : "/items?type=found"
                  }
                  className="text-xs font-medium text-[#7A1B33] transition-colors hover:underline"
                >
                  {t("查看全部记录", "View all")}
                </Link>
              </div>
            </div>

            <div className="inline-flex rounded-md border border-[#E6E6E4] bg-[#F9F9F8] p-0.5">
              {campuses.map((campus) => {
                const active = selectedCampus === campus;
                return (
                  <button
                    key={campus}
                    type="button"
                    onClick={() => setSelectedCampus(campus)}
                    className={cn(
                      "relative min-h-[34px] rounded px-3.5 py-1.5 text-xs transition-colors",
                      active ? "font-medium text-white" : "text-[#52525B] hover:text-[#18181B]",
                    )}
                  >
                    {active && (
                      <m.span
                        layoutId="home-campus-pill"
                        transition={SPRING_INDICATOR}
                        className="absolute inset-0 rounded bg-[#7A1B33]"
                      />
                    )}
                    <span className="relative z-10">{campusLabel(campus)}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {isError ? (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#F2C6C2] bg-[#FEF3F2] px-4 py-3 text-sm text-[#B42318]">
              <span>
                {t("加载最新招领失败：", "Failed to load listings: ")}
                {(error as Error)?.message || t("请稍后重试", "Please retry")}
              </span>
              <button
                type="button"
                onClick={() => void refetch()}
                className="rounded border border-[#F2C6C2] bg-white px-3 py-1 text-xs font-medium"
              >
                {t("重试", "Retry")}
              </button>
            </div>
          ) : isLoading ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
              {Array.from({ length: 6 }).map((_, idx) => (
                <div
                  key={idx}
                  className="skeleton-shimmer h-[196px] rounded-lg border border-[#E6E6E4]"
                />
              ))}
            </div>
          ) : feed && feed.results.length > 0 ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
              {feed.results.map((entry, idx) => (
                <StaggerCard key={entry.item.id} index={idx}>
                  <ItemCard
                    item={entry.item}
                    showRelevance={false}
                    onSelect={setDrawerItem}
                  />
                </StaggerCard>
              ))}
            </div>
          ) : (
            <div className="flex flex-col items-center rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] px-6 py-12 text-center">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-lg border border-[#E6E6E4] bg-white">
                <Tray size={24} weight="duotone" className="text-[#7A1B33]" />
              </div>
              <p className="text-sm font-medium text-[#18181B]">
                {selectedCampus !== "全部"
                  ? t(
                      `${campusLabel(selectedCampus)}暂无在招领记录`,
                      `No open found items in ${campusLabel(selectedCampus)}`,
                    )
                  : t("暂无公开招领记录", "No open found items yet")}
              </p>
              <div className="mt-4 flex flex-wrap justify-center gap-2.5">
                {selectedCampus !== "全部" && (
                  <button
                    type="button"
                    onClick={() => setSelectedCampus("全部")}
                    className="btn-secondary min-h-[38px] rounded-md px-4 py-1.5 text-xs font-medium"
                  >
                    {t("查看全部校区", "Show all campuses")}
                  </button>
                )}
                <Link
                  to="/register/lost"
                  className="btn-primary inline-flex min-h-[38px] items-center rounded-md px-4 py-1.5 text-xs font-medium"
                >
                  {t("登记我的失物", "Report a Lost Item")}
                </Link>
              </div>
            </div>
          )}
        </div>
      </section>

      {/* BAND 3：淡浅灰全宽带 · 三步认领与核验流程 */}
      <section className="bg-[#F2F2F1]">
        <div className="mx-auto max-w-[1180px] px-4 py-11 md:px-6 md:py-12">
          <div className="mb-7 flex flex-wrap items-end justify-between gap-3">
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#71717A]">
                HOW IT WORKS
              </div>
              <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-[#18181B]">
                {t("认领与核验流程", "How Claiming & Handover Works")}
              </h2>
            </div>
            <Link
              to="/claim"
              className="inline-flex items-center gap-1 text-xs font-medium text-[#7A1B33] hover:underline"
            >
              {t("前往认领中心", "Go to Claim Center")}
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {serviceSteps.map((step) => (
              <div
                key={step.num}
                className="rounded-lg border border-[#E4E4E2] bg-white p-5 transition-colors hover:border-[#D1D1CE]"
              >
                <div className="font-mono text-xs font-semibold tracking-[0.06em] text-[#7A1B33]">
                  STEP {step.num}
                </div>
                <h3 className="mt-2 text-[15px] font-semibold text-[#18181B]">{step.title}</h3>
                <p className="mt-1.5 text-[13px] leading-5 text-[#52525B]">{step.desc}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <ItemDetailDrawer item={drawerItem} onClose={() => setDrawerItem(null)} />
    </div>
  );
}
