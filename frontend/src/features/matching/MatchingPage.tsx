import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams, Link } from "react-router-dom";
import {
  ChevronDown,
  ChevronUp,
  SlidersHorizontal,
  AlertTriangle,
  CheckCircle2,
  CameraOff,
  Eye,
  ArrowRight,
  HelpCircle,
} from "lucide-react";
import { m } from "motion/react";
import { apiRequest, ApiError } from "@/shared/api/client";
import {
  fetchBootstrap,
  fetchItemDetail,
  fetchItemsList,
  invalidateAllItemQueries,
  itemsKeys,
} from "@/shared/api/queries";
import type {
  BreakdownDim,
  MatchCandidate,
  MatchRunResponse,
  PublicItem,
} from "@/shared/api/types";
import { CategoryPlaceholder } from "@/shared/components/CategoryPlaceholder";
import { ItemDetailDrawer } from "@/shared/components/ItemDetailDrawer";
import { SmoothCollapse, SPRING_INDICATOR } from "@/shared/components/MotionPrimitives";
import { useI18n } from "@/shared/i18n";
import { formatEventTime } from "@/shared/lib/format";

interface SmartQuestioningResponse {
  status: string;
  session_id?: string;
  question?: { text?: string; options?: string[]; dimension?: string };
  next_question?: { text?: string; options?: string[]; dimension?: string } | null;
  rounds_used?: number;
  max_rounds?: number;
  pending_supplements?: Array<{ field: string; value: string }>;
  message?: string;
}

interface RunSnapshot {
  itemType: "lost" | "found";
  itemId: string;
  minScore: number;
  topN: number;
  weightMode: "adaptive" | "fixed";
}

const DIM_LABELS_ZH: Record<string, string> = {
  category: "类别",
  color: "颜色",
  location: "地点空间",
  time: "时间接近度",
  brand: "品牌型号",
  description: "描述文本",
  image: "照片比对",
};

const DIM_LABELS_EN: Record<string, string> = {
  category: "Category",
  color: "Color",
  location: "Location",
  time: "Time Proximity",
  brand: "Brand",
  description: "Description Text",
  image: "Photo Comparison",
};

export function MatchingPage() {
  const {
    locale,
    t,
    categoryLabel,
    subcategoryLabel,
    statusLabel,
    itemDisplayInfo,
    itemLocation,
    semanticMethodLabel,
  } = useI18n();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  // URL 作为已选方向与目标物品的唯一真相源（彻底消除切换下拉项被旧 URL 弹回的问题）
  const itemType: "lost" | "found" = searchParams.get("type") === "found" ? "found" : "lost";
  const urlItemId = (searchParams.get("itemId") || "").trim();

  const [minScore, setMinScore] = useState(45);
  const [topN, setTopN] = useState(5);
  const [weightMode, setWeightMode] = useState<"adaptive" | "fixed">("adaptive");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [matchResult, setMatchResult] = useState<MatchRunResponse | null>(null);
  const [lastSnapshot, setLastSnapshot] = useState<RunSnapshot | null>(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState("");
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [drawerItem, setDrawerItem] = useState<PublicItem | null>(null);

  const [qState, setQState] = useState<SmartQuestioningResponse | null>(null);
  const [qAnswer, setQAnswer] = useState("");
  const [qBusy, setQBusy] = useState(false);
  const [qNotice, setQNotice] = useState("");

  // 并发竞态控制：递增请求序号 + 仅首次深链自动运行
  const runSeqRef = useRef(0);
  const initialDeepLinkRanRef = useRef(false);

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
  });

  const listParams = useMemo(
    () => ({ itemType, status: "open" as const, page: 1, pageSize: 50 }),
    [itemType],
  );

  const { data: openItemsData, isLoading: loadingOptions } = useQuery({
    queryKey: itemsKeys.list(listParams),
    queryFn: ({ signal }) => fetchItemsList(listParams, signal),
  });

  const openItems = useMemo(
    () => (openItemsData?.results ?? []).map((e) => e.item),
    [openItemsData?.results],
  );

  // 若 URL 指定了 itemId 且不在首屏 50 条开放列表中，直接通过详情接口单条读取，绝不冒用首条
  const needsDirectFetch = Boolean(
    urlItemId && !loadingOptions && !openItems.some((i) => i.id === urlItemId),
  );

  const {
    data: directDetailData,
    isLoading: loadingDirectDetail,
    isError: directDetailError,
  } = useQuery({
    queryKey: itemsKeys.detail(itemType, urlItemId),
    queryFn: ({ signal }) => fetchItemDetail(itemType, urlItemId, signal),
    enabled: needsDirectFetch,
    retry: false,
  });

  const directItem = directDetailData?.item ?? null;
  const directItemClosed = Boolean(directItem && directItem.status !== "open");

  // 合并后的可选列表（若深链是第 51 条开放记录，自动置顶加入下拉）
  const selectableItems = useMemo(() => {
    if (directItem && directItem.status === "open" && !openItems.some((i) => i.id === directItem.id)) {
      return [directItem, ...openItems];
    }
    return openItems;
  }, [directItem, openItems]);

  // 仅当 URL 未指定任何 itemId 且列表已加载时，默认选中首条
  useEffect(() => {
    if (!urlItemId && selectableItems.length > 0) {
      setSearchParams({ type: itemType, itemId: selectableItems[0].id }, { replace: true });
    }
  }, [urlItemId, itemType, selectableItems, setSearchParams]);

  const activeItem: PublicItem | null = useMemo(() => {
    if (!urlItemId) return null;
    return selectableItems.find((i) => i.id === urlItemId) ?? directItem ?? null;
  }, [urlItemId, selectableItems, directItem]);

  const dimLabels = locale === "en" ? DIM_LABELS_EN : DIM_LABELS_ZH;

  function itemOptionLabel(item: PublicItem): string {
    const d = itemDisplayInfo(item);
    return [item.id, d.headline, itemLocation(item.location)].filter(Boolean).join(" · ");
  }

  function handleDirectionChange(nextType: "lost" | "found") {
    if (nextType === itemType) return;
    runSeqRef.current += 1;
    setRunning(false);
    setRunError("");
    setMatchResult(null);
    setLastSnapshot(null);
    setQState(null);
    setQNotice("");
    setExpandedIds({});
    setSearchParams({ type: nextType }, { replace: true });
  }

  function handleSelectItem(nextId: string) {
    if (nextId === urlItemId) return;
    runSeqRef.current += 1;
    setRunning(false);
    setRunError("");
    setMatchResult(null);
    setLastSnapshot(null);
    setQState(null);
    setQNotice("");
    setExpandedIds({});
    setSearchParams({ type: itemType, itemId: nextId }, { replace: true });
  }

  async function executeMatch(
    override?: Partial<RunSnapshot>,
  ) {
    const targetType = override?.itemType ?? itemType;
    const targetId = override?.itemId ?? urlItemId;
    const targetMinScore = override?.minScore ?? minScore;
    const targetTopN = override?.topN ?? topN;
    const targetWeightMode = override?.weightMode ?? weightMode;

    if (!targetId) return;
    const seq = ++runSeqRef.current;
    setRunError("");
    setQState(null);
    setQNotice("");
    setRunning(true);

    try {
      const res = await apiRequest<MatchRunResponse>("/api/matching/run", {
        method: "POST",
        body: JSON.stringify({
          item_type: targetType,
          item_id: targetId,
          min_score: targetMinScore,
          top_n: targetTopN,
          weight_mode: targetWeightMode,
        }),
      });
      // 丢弃过期并发返回，避免旧目标结果覆盖当前页面
      if (runSeqRef.current !== seq) return;
      setMatchResult(res);
      setLastSnapshot({
        itemType: targetType,
        itemId: targetId,
        minScore: targetMinScore,
        topN: targetTopN,
        weightMode: targetWeightMode,
      });
      setExpandedIds({});
    } catch (err) {
      if (runSeqRef.current !== seq) return;
      setRunError(
        err instanceof ApiError
          ? err.message
          : t("匹配计算失败，请稍后重试。", "Matching failed. Please try again."),
      );
    } finally {
      if (runSeqRef.current === seq) {
        setRunning(false);
      }
    }
  }

  // 从首页/大厅/详情抽屉带 itemId 深链跳入时，仅首次自动计算一次
  useEffect(() => {
    if (
      !initialDeepLinkRanRef.current &&
      urlItemId &&
      activeItem &&
      activeItem.status === "open" &&
      !matchResult &&
      !running
    ) {
      initialDeepLinkRanRef.current = true;
      void executeMatch({ itemType, itemId: urlItemId });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlItemId, activeItem?.id, activeItem?.status]);

  async function handleStartQuestioning() {
    if (!urlItemId) return;
    setQBusy(true);
    setQNotice("");
    try {
      const res = await apiRequest<SmartQuestioningResponse>("/api/matching/questioning/start", {
        method: "POST",
        body: JSON.stringify({
          item_type: itemType,
          item_id: urlItemId,
          min_score: minScore,
          top_n: Math.max(2, topN),
          weight_mode: weightMode,
        }),
      });
      setQState(res);
      if (res.status !== "question_ready") {
        setQNotice(
          res.message ||
            t(
              "当前候选区分度已够清晰，无需额外追问。",
              "Candidates are already distinct enough; no extra follow-up needed.",
            ),
        );
      }
    } catch (err) {
      setQNotice(
        err instanceof ApiError
          ? err.message
          : t("启动补充追问失败。", "Failed to start follow-up questioning."),
      );
    } finally {
      setQBusy(false);
    }
  }

  async function handleAnswerQuestioning(answerText: string) {
    if (!qState?.session_id || !answerText.trim()) return;
    setQBusy(true);
    setQNotice("");
    try {
      const res = await apiRequest<SmartQuestioningResponse>("/api/matching/questioning/answer", {
        method: "POST",
        body: JSON.stringify({
          session_id: qState.session_id,
          answer: answerText.trim(),
        }),
      });
      setQState(res);
      setQAnswer("");
      if (res.message) setQNotice(res.message);
    } catch (err) {
      setQNotice(
        err instanceof ApiError
          ? err.message
          : t("提交回答失败。", "Failed to submit answer."),
      );
    } finally {
      setQBusy(false);
    }
  }

  async function handleApplySupplements() {
    if (!qState?.session_id) return;
    setQBusy(true);
    try {
      const res = await apiRequest<SmartQuestioningResponse>("/api/matching/questioning/apply", {
        method: "POST",
        body: JSON.stringify({ session_id: qState.session_id }),
      });
      setQNotice(res.message || t("补充线索已写回记录，正在重新计算。", "Supplements saved. Re-running match."));
      setQState(null);
      invalidateAllItemQueries(queryClient);
      void executeMatch();
    } catch (err) {
      setQNotice(
        err instanceof ApiError
          ? err.message
          : t("写回补充线索失败。", "Failed to apply supplements."),
      );
    } finally {
      setQBusy(false);
    }
  }

  /** 为候选卡片提炼 1–2 条人眼可直接核对的依据文案 */
  function buildEvidenceBullets(cand: MatchCandidate): string[] {
    const bullets: string[] = [];
    const bd = cand.breakdown || {};
    const matchedAttrs: string[] = [];
    if (typeof bd.color?.similarity === "number" && bd.color.similarity >= 0.8) {
      matchedAttrs.push(t("颜色", "color"));
    }
    if (typeof bd.brand?.similarity === "number" && bd.brand.similarity >= 0.8) {
      matchedAttrs.push(t("品牌", "brand"));
    }
    if (typeof bd.category?.similarity === "number" && bd.category.similarity >= 0.8) {
      matchedAttrs.push(t("类别", "category"));
    }
    if (matchedAttrs.length > 0) {
      bullets.push(
        locale === "en"
          ? `Matching ${matchedAttrs.join(", ")}`
          : `${matchedAttrs.join("、")}相符`,
      );
    }

    const locDim = bd.location;
    const placeName = cand.item.location?.place;
    if (locDim && typeof locDim.similarity === "number") {
      if (locDim.spatial_distance_m === 0 || locDim.spatial_status === "same_building") {
        bullets.push(
          placeName
            ? t(`两条登记均标注为同一栋楼（${placeName}）`, `Both records mark the same building (${placeName})`)
            : t("两条登记标注为同一栋楼", "Both records mark the same building"),
        );
      } else if (typeof locDim.spatial_distance_m === "number" && locDim.spatial_distance_m > 0) {
        bullets.push(
          t(
            `两处登记地点步行估算约 ${Math.round(locDim.spatial_distance_m)}m`,
            `Approx. ${Math.round(locDim.spatial_distance_m)}m walking distance between recorded buildings`,
          ),
        );
      } else if (locDim.similarity >= 0.5) {
        bullets.push(t("位于同一校区相近区域", "Same campus / nearby area"));
      }
    }

    if (bullets.length < 2 && bd.time && typeof bd.time.similarity === "number" && bd.time.similarity >= 0.6) {
      bullets.push(t("遗失与拾到时间衔接合理", "Lost & found timestamps align closely"));
    }

    return bullets.slice(0, 2);
  }

  /** 为候选卡片整理需要人工重点核对的差异点 */
  function buildVerifyChecks(cand: MatchCandidate): string[] {
    const checks: string[] = [];
    const d = itemDisplayInfo(cand.item);
    if (d.locationNote) checks.push(d.locationNote);
    if (d.hasTagMismatch && d.systemTag) {
      checks.push(
        t(
          `系统自动归类为「${d.systemTag}」，请以登记原文为准`,
          `System tagged as "${d.systemTag}"; rely on the original text`,
        ),
      );
    }
    if (cand.conflicts?.brand) {
      checks.push(t("双方填写的品牌存在差异，请重点确认", "Recorded brands differ; double-check"));
    }
    if (cand.information_sufficient === false) {
      checks.push(
        t("可用对比线索偏少，建议先补充特征再判断", "Limited overlapping details; add clues to narrow down"),
      );
    }
    return checks;
  }

  function renderLocationDimReason(dim: BreakdownDim, cand: MatchCandidate): string {
    const placeName = cand.item.location?.place;
    if (dim.spatial_distance_m === 0 || dim.spatial_status === "same_building") {
      return placeName
        ? t(`登记地点标注为同一栋楼（${placeName}）`, `Same recorded building (${placeName})`)
        : t("登记地点标注为同一栋楼", "Same recorded building");
    }
    if (typeof dim.spatial_distance_m === "number" && dim.spatial_distance_m > 0) {
      return t(
        `校园建筑图估算距离约 ${Math.round(dim.spatial_distance_m)}m`,
        `Campus graph estimated distance ~${Math.round(dim.spatial_distance_m)}m`,
      );
    }
    return dim.reason || t("按校区与楼宇层级规则比较", "Matched by campus & building hierarchy");
  }

  const currentQuestion = qState?.question || qState?.next_question || null;
  const embAvailable = bootstrap?.capabilities.embedding.embedding_available;
  const llmReady = bootstrap?.capabilities.llm.configured;

  const paramsChanged = Boolean(
    lastSnapshot &&
      (lastSnapshot.minScore !== minScore ||
        lastSnapshot.topN !== topN ||
        lastSnapshot.weightMode !== weightMode),
  );

  const canRunMatch = Boolean(
    urlItemId && activeItem && activeItem.status === "open" && !running && !directDetailError,
  );

  const sourceDisplay = matchResult?.source_item ? itemDisplayInfo(matchResult.source_item) : null;
  const weightLabelText = useMemo(() => {
    const mode = matchResult?.weight_mode || weightMode;
    if (mode === "fixed") {
      return t("固定基准权重", "Fixed baseline weights");
    }
    const cfg = matchResult?.weight_config;
    const cat = cfg?.subcategory
      ? subcategoryLabel(cfg.subcategory)
      : cfg?.category
        ? categoryLabel(cfg.category)
        : "";
    return cat
      ? t(`按「${cat}」类别自适应分配权重`, `Category-adaptive weights (${cat})`)
      : t("按物品类别自适应分配权重", "Category-adaptive weights");
  }, [matchResult?.weight_mode, matchResult?.weight_config, weightMode, t, categoryLabel, subcategoryLabel]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] md:text-[24px]">
            {t("智能匹配", "Smart Matching")}
          </h1>
          <p className="mt-1 text-[13.5px] text-[#52525B]">
            {t(
              "围绕颜色、品牌、时间与楼宇线索排列候选，给出可核对依据；最终归属须由工作人员线下核验。",
              "Rank candidate matches by color, brand, time, and building clues with transparent evidence. Staff confirm final ownership in person.",
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-[#52525B]">
          <span className="flex items-center gap-1.5">
            <span
              className={`h-2 w-2 rounded-full ${embAvailable ? "bg-[#266A4A]" : "bg-[#71717A]"}`}
            />
            {embAvailable
              ? t("本地语义向量已启用", "Local embeddings active")
              : t("描述按文字重合度比较", "Text overlap mode")}
          </span>
          <span className="flex items-center gap-1.5">
            <span
              className={`h-2 w-2 rounded-full ${llmReady ? "bg-[#266A4A]" : "bg-[#71717A]"}`}
            />
            {llmReady
              ? t(`助手模型可用（${bootstrap?.capabilities.llm.model || "DeepSeek"}）`, `LLM ready (${bootstrap?.capabilities.llm.model || "DeepSeek"})`)
              : t("确定性规则匹配模式", "Deterministic rule engine")}
          </span>
        </div>
      </div>

      {/* 主控制台：首屏只放方向、目标物品与开始匹配；调参收入可折叠区域 */}
      <div className="space-y-4 rounded-xl border border-[#E6E6E4] bg-white p-4 md:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-lg border border-[#E6E6E4] bg-[#F4F4F5] p-0.5">
            {(
              [
                { key: "lost", label: t("失物找拾物", "Lost → Found") },
                { key: "found", label: t("拾物找失物", "Found → Lost") },
              ] as const
            ).map((tab) => {
              const active = itemType === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => handleDirectionChange(tab.key)}
                  className={`relative min-h-[36px] rounded-md px-3.5 py-1.5 text-xs transition-colors ${
                    active ? "font-semibold text-[#18181B]" : "text-[#52525B] hover:text-[#18181B]"
                  }`}
                >
                  {active && (
                    <m.span
                      layoutId="match-dir-pill"
                      transition={SPRING_INDICATOR}
                      className="surface-elevated absolute inset-0 rounded-md bg-white"
                    />
                  )}
                  <span className="relative z-10">{tab.label}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}
            className="btn-secondary inline-flex min-h-[36px] items-center gap-1.5 rounded-md px-3 text-xs font-medium"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>
              {t(
                `调整匹配条件（≥${minScore}分 · 前${topN}条 · ${weightMode === "adaptive" ? "自适应" : "固定"}）`,
                `Match Options (≥${minScore} · Top ${topN} · ${weightMode === "adaptive" ? "Adaptive" : "Fixed"})`,
              )}
            </span>
            {showAdvanced ? (
              <ChevronUp className="h-3.5 w-3.5" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" />
            )}
          </button>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <label className="min-w-0 flex-1 space-y-1.5 text-xs text-[#71717A]">
            <span className="font-medium text-[#52525B]">
              {itemType === "lost"
                ? t("选择要查找线索的失物", "Select Lost Item to Match")
                : t("选择要查找失主的拾物", "Select Found Item to Match")}
            </span>
            <select
              value={selectableItems.some((i) => i.id === urlItemId) ? urlItemId : ""}
              disabled={loadingOptions || selectableItems.length === 0}
              onChange={(e) => handleSelectItem(e.target.value)}
              className="min-h-[44px] w-full rounded-lg border border-[#E6E6E4] bg-white px-3 py-2.5 text-sm leading-snug text-[#18181B] outline-none focus:border-[#7A1B33]"
            >
              {selectableItems.length === 0 ? (
                <option value="">{t("暂无开放记录", "No open records")}</option>
              ) : (
                <>
                  {!selectableItems.some((i) => i.id === urlItemId) && urlItemId && (
                    <option value="">{t(`指定编号 ${urlItemId}（未在开放列表）`, `Target ${urlItemId} (unavailable)`)}</option>
                  )}
                  {selectableItems.map((item) => (
                    <option key={item.id} value={item.id}>
                      {itemOptionLabel(item)}
                    </option>
                  ))}
                </>
              )}
            </select>
          </label>

          <div className="flex shrink-0 flex-wrap gap-2">
            <button
              type="button"
              disabled={!canRunMatch}
              onClick={() => void executeMatch()}
              className="btn-primary min-h-[44px] rounded-lg px-6 text-sm font-medium disabled:opacity-50"
            >
              {running ? t("计算中...", "Matching...") : t("开始匹配", "Run Match")}
            </button>

            {matchResult && matchResult.candidates.length >= 2 && (
              <button
                type="button"
                disabled={qBusy}
                onClick={handleStartQuestioning}
                className="btn-secondary inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-4 text-sm font-medium text-[#18181B] disabled:opacity-50"
              >
                <HelpCircle className="h-4 w-4 text-[#7A1B33]" />
                {t("补一条线索缩小范围", "Add a Clue to Narrow Down")}
              </button>
            )}
          </div>
        </div>

        {/* 折叠区：匹配参数 */}
        <SmoothCollapse open={showAdvanced}>
          <div className="grid grid-cols-1 gap-4 rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-4 sm:grid-cols-3">
            <label className="space-y-1.5 text-xs text-[#52525B]">
              <span className="tabular-nums font-medium">
                {t(`最低排序分阈值：${minScore}`, `Minimum Rank Score: ${minScore}`)}
              </span>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={minScore}
                onChange={(e) => setMinScore(Number(e.target.value))}
                className="w-full accent-[#7A1B33]"
              />
            </label>

            <label className="space-y-1.5 text-xs text-[#52525B]">
              <span className="tabular-nums font-medium">
                {t(`最多展示候选数：${topN}`, `Max Candidates: ${topN}`)}
              </span>
              <input
                type="range"
                min={1}
                max={20}
                value={topN}
                onChange={(e) => setTopN(Number(e.target.value))}
                className="w-full accent-[#7A1B33]"
              />
            </label>

            <label className="space-y-1.5 text-xs text-[#52525B]">
              <span className="font-medium">{t("权重策略", "Weighting Strategy")}</span>
              <select
                value={weightMode}
                onChange={(e) => setWeightMode(e.target.value as "adaptive" | "fixed")}
                className="h-9 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
              >
                <option value="adaptive">
                  {t("按物品类别自适应权重（推荐）", "Category-Adaptive Weights (Recommended)")}
                </option>
                <option value="fixed">{t("固定基准权重", "Fixed Baseline Weights")}</option>
              </select>
            </label>
          </div>
        </SmoothCollapse>

        {/* 指定编号异常态（无效 / 已关闭，绝不静默冒用首条） */}
        {loadingDirectDetail && (
          <div className="rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] px-3.5 py-2.5 text-xs text-[#52525B]">
            {t(`正在查找编号 ${urlItemId} 的详情...`, `Loading record ${urlItemId}...`)}
          </div>
        )}
        {directDetailError && urlItemId && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#F2C6C2] bg-[#FEF3F2] px-4 py-3 text-xs text-[#B42318]">
            <span>
              {t(
                `未找到编号为 ${urlItemId} 的${itemType === "lost" ? "失物" : "拾物"}记录，请从列表中重新选择。`,
                `Record ${urlItemId} was not found. Please pick another open item.`,
              )}
            </span>
            {openItems.length > 0 && (
              <button
                type="button"
                onClick={() => handleSelectItem(openItems[0].id)}
                className="rounded border border-[#F2C6C2] bg-white px-2.5 py-1 font-medium text-[#B42318] hover:bg-[#FEF3F2]"
              >
                {t("切回开放列表首条", "Pick first open item")}
              </button>
            )}
          </div>
        )}
        {directItemClosed && directItem && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
            <span>
              {t(
                `记录 ${directItem.id} 当前状态为「${statusLabel(directItem.status, directItem.type)}」，已关闭的记录不可再运行开放匹配。`,
                `Record ${directItem.id} is "${statusLabel(directItem.status, directItem.type)}" and cannot run open matching.`,
              )}
            </span>
            {openItems.length > 0 && (
              <button
                type="button"
                onClick={() => handleSelectItem(openItems[0].id)}
                className="rounded border border-amber-300 bg-white px-2.5 py-1 font-medium text-amber-900 hover:bg-amber-100"
              >
                {t("选择其他开放记录", "Choose an open record")}
              </button>
            )}
          </div>
        )}
      </div>

      {paramsChanged && matchResult && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/80 px-4 py-2.5 text-xs text-amber-900">
          <span>
            {t(
              "匹配条件已更改，当前显示的是上一次计算的结果。",
              "Match options changed. Showing results from the previous run.",
            )}
          </span>
          <button
            type="button"
            disabled={!canRunMatch}
            onClick={() => void executeMatch()}
            className="rounded-md bg-[#7A1B33] px-3 py-1 font-medium text-white hover:bg-[#611327]"
          >
            {t("按新条件重新计算", "Recalculate")}
          </button>
        </div>
      )}

      {runError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#F2C6C2] bg-[#FEF3F2] px-4 py-3 text-sm text-[#B42318]">
          <span>{runError}</span>
          <button
            type="button"
            onClick={() => void executeMatch()}
            className="rounded border border-[#F2C6C2] bg-white px-3 py-1 text-xs font-medium"
          >
            {t("重试", "Retry")}
          </button>
        </div>
      )}

      {/* 智能追问面板 */}
      {(qState || qNotice) && (
        <div className="space-y-3 rounded-xl border border-[#E6C7CF] bg-white p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E6E6E4] pb-2.5">
            <div>
              <div className="text-sm font-semibold text-[#18181B] tabular-nums">
                {t(
                  `补充线索缩小范围（第 ${qState?.rounds_used ?? 0} / ${qState?.max_rounds ?? 3} 轮）`,
                  `Narrow Down Candidates (Round ${qState?.rounds_used ?? 0} / ${qState?.max_rounds ?? 3})`,
                )}
              </div>
              <p className="mt-0.5 text-xs text-[#71717A]">
                {t(
                  "仅收集可公开特征，用于区分相近候选；确认写回后将自动重新匹配。",
                  "Collects public distinguishing details only; saves to the record and re-runs matching upon confirmation.",
                )}
              </p>
            </div>
          </div>

          {qNotice && <p className="text-xs text-[#52525B]">{qNotice}</p>}

          {qState?.pending_supplements && qState.pending_supplements.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-3">
              <div className="space-y-1 text-xs">
                <div className="font-medium text-[#18181B]">
                  {t("待写回的补充线索：", "Pending clues to save:")}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {qState.pending_supplements.map((sup, idx) => (
                    <span
                      key={`${sup.field}-${idx}`}
                      className="rounded border border-[#E6C7CF] bg-white px-2 py-0.5 text-[#7A1B33]"
                    >
                      {sup.field}: {sup.value}
                    </span>
                  ))}
                </div>
              </div>
              <button
                type="button"
                disabled={qBusy}
                onClick={handleApplySupplements}
                className="btn-primary min-h-[38px] rounded-lg px-3.5 text-xs font-medium"
              >
                {t("确认写回并重新匹配", "Save Clues & Re-match")}
              </button>
            </div>
          )}

          {currentQuestion && qState?.status === "question_ready" && (
            <div className="space-y-2.5">
              <p className="text-sm font-medium text-[#18181B]">{currentQuestion.text}</p>
              {currentQuestion.options && currentQuestion.options.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {currentQuestion.options.map((opt) => (
                    <button
                      key={opt}
                      type="button"
                      disabled={qBusy}
                      onClick={() => void handleAnswerQuestioning(opt)}
                      className="min-h-[36px] rounded-md border border-[#E6E6E4] bg-[#F9F9F8] px-3 py-1 text-xs text-[#18181B] hover:border-[#7A1B33]"
                    >
                      {opt}
                    </button>
                  ))}
                </div>
              )}
              <div className="flex gap-2">
                <input
                  type="text"
                  value={qAnswer}
                  onChange={(e) => setQAnswer(e.target.value)}
                  placeholder={t("输入补充线索", "Type your clue")}
                  className="h-10 flex-1 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
                />
                <button
                  type="button"
                  disabled={qBusy || !qAnswer.trim()}
                  onClick={() => void handleAnswerQuestioning(qAnswer)}
                  className="btn-primary h-10 rounded-lg px-4 text-xs font-medium disabled:opacity-50"
                >
                  {t("提交", "Submit")}
                </button>
                <button
                  type="button"
                  disabled={qBusy}
                  onClick={() => void handleAnswerQuestioning("不确定")}
                  className="h-10 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs text-[#52525B] hover:border-[#D4D4D8]"
                >
                  {t("不确定", "Not sure")}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 匹配结果区：先看可核对理由，再看算法拆解 */}
      {matchResult && (
        <section className="space-y-4">
          {/* 我的线索基准条 */}
          {matchResult.source_item && sourceDisplay && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#E6E6E4] bg-[#FAFAFA] px-4 py-3 text-xs">
              <div className="min-w-0 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-[#7A1B33]">
                    {itemType === "lost" ? t("我的失物线索", "Your Lost Item") : t("当前拾物线索", "Selected Found Item")}
                  </span>
                  <span className="font-mono text-[#52525B] tabular-nums">
                    {matchResult.source_item.id}
                  </span>
                  <span className="font-medium text-[#18181B]">{sourceDisplay.headline}</span>
                </div>
                <div className="text-[#71717A] tabular-nums">
                  {itemLocation(matchResult.source_item.location)} ·{" "}
                  {formatEventTime(matchResult.source_item.event_time)}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-[#71717A] tabular-nums">
                <span>{weightLabelText}</span>
                <span>·</span>
                <span>{semanticMethodLabel(matchResult.semantic_embedding?.method)}</span>
                {(matchResult.excluded_count ?? 0) > 0 && (
                  <>
                    <span>·</span>
                    <span>
                      {t(`已过滤 ${matchResult.excluded_count} 条无效/时间冲突记录`, `${matchResult.excluded_count} filtered out`)}
                    </span>
                  </>
                )}
              </div>
            </div>
          )}

          {matchResult.candidates.length === 0 ? (
            <div className="space-y-4 rounded-xl border border-[#E6E6E4] bg-white p-8 text-center">
              <p className="text-sm text-[#52525B]">
                {t(
                  `当前没有达到 ${lastSnapshot?.minScore ?? minScore} 分的候选记录。`,
                  `No candidates scored at least ${lastSnapshot?.minScore ?? minScore}.`,
                )}
              </p>
              <div className="flex flex-wrap justify-center gap-2.5">
                {(lastSnapshot?.minScore ?? minScore) > 25 && (
                  <button
                    type="button"
                    onClick={() => {
                      setMinScore(25);
                      void executeMatch({ minScore: 25 });
                    }}
                    className="btn-secondary min-h-[40px] rounded-lg px-4 text-xs font-medium"
                  >
                    {t("放宽最低分至 25 分重试", "Lower threshold to 25 & retry")}
                  </button>
                )}
                <Link
                  to={itemType === "lost" ? "/register/lost" : "/register/found"}
                  className="btn-primary inline-flex min-h-[40px] items-center rounded-lg px-4 text-xs font-medium"
                >
                  {t("去补充登记一条更完整线索", "Report with more clues")}
                </Link>
              </div>
            </div>
          ) : (
            <div className="space-y-3.5">
              {matchResult.candidates.map((cand) => {
                const item = cand.item;
                const display = itemDisplayInfo(item);
                const expanded = Boolean(expandedIds[item.id]);
                const bullets = buildEvidenceBullets(cand);
                const verifyChecks = buildVerifyChecks(cand);
                const photoDim = cand.breakdown?.image;
                const photoUsed = typeof photoDim?.similarity === "number";

                // 从失物找拾物时透传 lostItemId 到认领中心
                const claimUrl =
                  matchResult.source_item?.type === "lost" && matchResult.source_item?.id
                    ? `/claim?itemId=${encodeURIComponent(item.id)}&lostItemId=${encodeURIComponent(matchResult.source_item.id)}`
                    : `/claim?itemId=${encodeURIComponent(item.id)}`;

                return (
                  <div
                    key={item.id}
                    className="overflow-hidden rounded-xl border border-[#E6E6E4] bg-white"
                  >
                    <div className="p-4 md:p-5">
                      <div className="flex flex-col gap-4 sm:flex-row">
                        {/* 左侧缩略图 / 精简类别块 */}
                        <div
                          className={`h-20 shrink-0 overflow-hidden rounded-lg border border-[#EFEFEF] bg-[#F4F4F5] ${
                            item.thumb_url ? "w-24" : "w-20"
                          }`}
                        >
                          {item.thumb_url ? (
                            <img
                              src={item.thumb_url}
                              alt={display.headline}
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <CategoryPlaceholder
                              category={item.category}
                              subcategory={item.subcategory}
                              size="sm"
                            />
                          )}
                        </div>

                        {/* 中间：先看物品辨认与可核对依据 */}
                        <div className="min-w-0 flex-1 space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#71717A]">
                                {item.type === "found"
                                  ? t("可能有关的拾物", "Candidate Found Item")
                                  : t("可能有关的失物", "Candidate Lost Report")}
                              </span>
                              <span className="font-mono text-xs text-[#52525B] tabular-nums">
                                {item.id}
                              </span>
                              {item.brand && (
                                <span className="rounded border border-[#E6E6E4] bg-[#F9F9F8] px-1.5 py-0.5 text-[11px] text-[#52525B]">
                                  {item.brand}
                                </span>
                              )}
                            </div>

                            <div className="flex items-baseline gap-1.5 tabular-nums">
                              <span className="text-xs text-[#71717A]">
                                {t("排序分", "Rank Score")}
                              </span>
                              <span className="text-lg font-semibold text-[#18181B]">
                                {cand.score.toFixed(1)}
                              </span>
                              <span className="text-xs text-[#71717A]">/ 100</span>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <h3 className="text-[16px] font-semibold leading-snug text-[#18181B]">
                              {display.headline}
                            </h3>
                            <button
                              type="button"
                              onClick={() => setDrawerItem(item)}
                              className="inline-flex items-center gap-1 text-xs font-medium text-[#52525B] hover:text-[#7A1B33]"
                            >
                              <Eye className="h-3.5 w-3.5" />
                              {t("查看登记原文", "View Full Record")}
                            </button>
                          </div>

                          {/* 可直接核对的理由 */}
                          {bullets.length > 0 && (
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-[#18181B]">
                              {bullets.map((b, i) => (
                                <span key={i} className="inline-flex items-center gap-1.5">
                                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#266A4A]" />
                                  <span>{b}</span>
                                </span>
                              ))}
                            </div>
                          )}

                          <div className="text-[13px] text-[#52525B] tabular-nums">
                            {t("对方登记地点：", "Recorded at: ")}
                            <span className="font-medium text-[#18181B]">
                              {itemLocation(item.location)}
                            </span>
                            {" · "}
                            {formatEventTime(item.event_time)}
                          </div>

                          {/* 人工核对提示（如有标签差异 / 地点泛称 / 线索不足） */}
                          {verifyChecks.length > 0 && (
                            <div className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs leading-5 text-amber-900">
                              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                              <div className="space-y-0.5">
                                {verifyChecks.map((ck, idx) => (
                                  <div key={idx}>
                                    {t("请核对：", "Verify: ")}
                                    {ck}
                                  </div>
                                ))}
                              </div>
                            </div>
                          )}

                          {/* 底部动作栏 */}
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5">
                            <div className="flex items-center gap-2 text-xs text-[#71717A]">
                              {!photoUsed && (
                                <span className="inline-flex items-center gap-1 rounded border border-[#E6E6E4] bg-[#F9F9F8] px-2 py-0.5 text-[11px] text-[#52525B]">
                                  <CameraOff className="h-3 w-3" />
                                  {t("本次未比较照片", "Photos not compared")}
                                </span>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                aria-expanded={expanded}
                                onClick={() =>
                                  setExpandedIds((prev) => ({
                                    ...prev,
                                    [item.id]: !prev[item.id],
                                  }))
                                }
                                className="btn-secondary inline-flex min-h-[38px] items-center gap-1 rounded-md px-3 text-xs font-medium"
                              >
                                {t("为什么排在前面", "Why this rank")}
                                {expanded ? (
                                  <ChevronUp className="h-3.5 w-3.5" />
                                ) : (
                                  <ChevronDown className="h-3.5 w-3.5" />
                                )}
                              </button>

                              {item.type === "found" && item.status === "open" && (
                                <Link
                                  to={claimUrl}
                                  className="btn-primary inline-flex min-h-[38px] items-center gap-1.5 rounded-md px-3.5 text-xs font-medium"
                                >
                                  {t("去认领核验", "Verify & Claim")}
                                  <ArrowRight className="h-3.5 w-3.5" />
                                </Link>
                              )}
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* 展开层：算法依据三列表 + 真实得分贡献 + 缺失模态解释 */}
                    <SmoothCollapse open={expanded && Boolean(cand.breakdown)}>
                      {cand.breakdown && (
                        <div className="space-y-3 border-t border-[#E6E6E4] bg-[#F9F9F8] px-4 py-4 md:px-5">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#52525B]">
                            <span className="font-medium text-[#18181B]">
                              {weightLabelText}
                            </span>
                            <span>
                              {t("文本比对方式：", "Text method: ")}
                              {semanticMethodLabel(cand.semantic_method || matchResult.semantic_embedding?.method)}
                            </span>
                          </div>

                          <div className="overflow-x-auto rounded-lg border border-[#E6E6E4] bg-white">
                            <table className="w-full text-left text-xs">
                              <thead className="border-b border-[#E6E6E4] bg-[#FAFAFA] text-[11px] font-medium text-[#71717A]">
                                <tr>
                                  <th className="px-3.5 py-2.5">{t("比较项", "Dimension")}</th>
                                  <th className="px-3.5 py-2.5">{t("本次依据", "Evidence")}</th>
                                  <th className="px-3.5 py-2.5 text-right">
                                    {t("配置权重 / 得分贡献", "Weight / Contribution")}
                                  </th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[#EFEFEF] tabular-nums">
                                {Object.entries(cand.breakdown).map(([dim, info]) => {
                                  const participated = typeof info.similarity === "number";
                                  const pct = participated ? Math.round((info.similarity as number) * 100) : null;
                                  const weightPct = Math.round((info.original_weight || 0) * 100);
                                  const contribPts = ((info.weighted_contribution || 0) * 100).toFixed(1);
                                  const evidenceText =
                                    dim === "location"
                                      ? renderLocationDimReason(info, cand)
                                      : dim === "image" && !participated
                                        ? t(
                                            "本次未比较照片（未上传或未启用图像比对，已自动从分母剔除图片权重）",
                                            "Photos not compared (excluded from denominator automatically)",
                                          )
                                        : dim === "description"
                                          ? `${semanticMethodLabel(matchResult.semantic_embedding?.method)}${info.reason ? ` · ${info.reason}` : ""}`
                                          : info.reason || (participated ? t("已参与计算", "Evaluated") : t("未参与", "Skipped"));

                                  return (
                                    <tr key={dim} className={!participated ? "bg-[#FAFAFA]/70 text-[#71717A]" : ""}>
                                      <td className="whitespace-nowrap px-3.5 py-2.5 font-medium text-[#18181B]">
                                        {dimLabels[dim] || dim}
                                      </td>
                                      <td className="px-3.5 py-2.5 text-[#52525B]">
                                        <div>{evidenceText}</div>
                                        {participated && (
                                          <div className="mt-1.5 flex items-center gap-2">
                                            <div className="h-1.5 w-28 overflow-hidden rounded-sm bg-[#E6E6E4]">
                                              <div
                                                className="h-full bg-[#7A1B33] transition-[width] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
                                                style={{ width: expanded ? `${pct}%` : "0%" }}
                                              />
                                            </div>
                                            <span className="text-[11px] font-medium text-[#7A1B33]">
                                              {t(`单项相似 ${pct}%`, `Sim ${pct}%`)}
                                            </span>
                                          </div>
                                        )}
                                      </td>
                                      <td className="whitespace-nowrap px-3.5 py-2.5 text-right">
                                        {participated ? (
                                          <div>
                                            <div className="font-semibold text-[#18181B]">
                                              +{contribPts} {t("分", "pts")}
                                            </div>
                                            <div className="text-[11px] text-[#71717A]">
                                              {t(`配置权重 ${weightPct}%`, `Weight ${weightPct}%`)}
                                            </div>
                                          </div>
                                        ) : (
                                          <span className="inline-block rounded border border-dashed border-[#D4D4D8] px-2 py-0.5 text-[11px] text-[#71717A]">
                                            {t("未参与计算", "Skipped")}
                                          </span>
                                        )}
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[#52525B]">
                            <span>
                              {cand.information_sufficient
                                ? t(
                                    `可用线索充分（已参与维度的有效权重归一化占比 ${Math.round(cand.effective_weight_percent ?? 0)}%；缺图时已从分母剔除图片权重）`,
                                    `Sufficient clues (evaluated dimensions normalized to ${Math.round(cand.effective_weight_percent ?? 0)}%; missing photo weight excluded from denominator)`,
                                  )
                                : t(
                                    `可用线索偏少（有效权重占比 ${Math.round(cand.effective_weight_percent ?? 0)}%），建议点击上方「补一条线索缩小范围」`,
                                    `Limited clues (${Math.round(cand.effective_weight_percent ?? 0)}% effective weight); try adding another clue`,
                                  )}
                            </span>
                            <span className="text-[#71717A]">
                              {t("分数仅用于排序，不构成归属认定", "Ranking only; not proof of ownership")}
                            </span>
                          </div>
                        </div>
                      )}
                    </SmoothCollapse>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      <ItemDetailDrawer item={drawerItem} onClose={() => setDrawerItem(null)} />
    </div>
  );
}
