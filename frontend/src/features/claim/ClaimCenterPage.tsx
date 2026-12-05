import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  MapPin,
  Clock,
  Info,
  Link2,
  X,
  ShieldCheck,
  AlertTriangle,
  Languages,
} from "lucide-react";
import { ClipboardText } from "@phosphor-icons/react";
import { apiRequest, ApiError } from "@/shared/api/client";
import { fetchItemDetail, fetchItemsList, itemsKeys } from "@/shared/api/queries";
import type { PublicItem } from "@/shared/api/types";
import { CategoryPlaceholder } from "@/shared/components/CategoryPlaceholder";
import { useI18n } from "@/shared/i18n";
import { useItemTranslation } from "@/shared/i18n/useItemTranslation";
import { formatEventTime } from "@/shared/lib/format";

interface ClaimQuestionsResponse {
  found_item_id: string;
  status: string;
  questions: string[];
  attempts_used: number;
  attempt_limit: number;
  manual_review_only: boolean;
  handover_location: string;
}

interface ClaimRecord {
  id: string;
  found_item_id: string;
  lost_item_id?: string;
  status: string;
  review_required?: boolean;
  created_at?: string;
}

interface SubmitClaimResponse {
  status: string;
  claim: ClaimRecord;
  handover_location?: string;
  message?: string;
}

interface ClaimReceipt {
  claimId: string;
  foundItemId: string;
  lostItemId?: string;
  status: string;
  handoverLocation: string;
}

export function ClaimCenterPage() {
  const queryClient = useQueryClient();
  const { t, statusLabel, itemDisplayInfo, itemLocation } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();

  const selectedId = (searchParams.get("itemId") || "").trim();
  const linkedLostId = (searchParams.get("lostItemId") || "").trim();

  const listParams = useMemo(
    () => ({ itemType: "found" as const, status: "open" as const, page: 1, pageSize: 50 }),
    [],
  );

  const { data: openFoundData, isLoading: loadingItems } = useQuery({
    queryKey: itemsKeys.list(listParams),
    queryFn: ({ signal }) => fetchItemsList(listParams, signal),
  });

  const openFoundItems = useMemo(
    () => (openFoundData?.results ?? []).map((e) => e.item),
    [openFoundData?.results],
  );

  // 带 itemId 深链但不在前 50 条开放列表时，直接读取详情（不静默冒用首条）
  const needsDirectFetch = Boolean(
    selectedId && !loadingItems && !openFoundItems.some((i) => i.id === selectedId),
  );

  const {
    data: directItemData,
    isLoading: loadingDirectItem,
    isError: directItemError,
  } = useQuery({
    queryKey: itemsKeys.detail("found", selectedId),
    queryFn: ({ signal }) => fetchItemDetail("found", selectedId, signal),
    enabled: needsDirectFetch,
    retry: false,
  });

  const directItem = directItemData?.item ?? null;
  const directItemClosed = Boolean(directItem && directItem.status !== "open");

  const selectableItems = useMemo(() => {
    if (
      directItem &&
      directItem.status === "open" &&
      !openFoundItems.some((i) => i.id === directItem.id)
    ) {
      return [directItem, ...openFoundItems];
    }
    return openFoundItems;
  }, [directItem, openFoundItems]);

  const selectedItem: PublicItem | null = useMemo(() => {
    if (!selectedId) return null;
    return selectableItems.find((i) => i.id === selectedId) ?? directItem ?? null;
  }, [selectedId, selectableItems, directItem]);

  const itemClaimable = Boolean(selectedItem && selectedItem.status === "open");

  const {
    data: qData,
    isLoading: loadingQuestions,
    isError: qIsError,
    error: qError,
  } = useQuery({
    queryKey: ["claim-questions", selectedId],
    queryFn: ({ signal }) =>
      apiRequest<ClaimQuestionsResponse>(
        `/api/claims/questions/${encodeURIComponent(selectedId)}`,
        { signal },
      ),
    enabled: itemClaimable,
    retry: false,
  });

  const { data: myClaimsData } = useQuery({
    queryKey: ["my-claims"],
    queryFn: ({ signal }) => apiRequest<{ claims: ClaimRecord[] }>("/api/claims/mine", { signal }),
  });

  const {
    canTranslate,
    isPending: translating,
    showTranslated,
    translatedDescription,
    toggleTranslate,
  } = useItemTranslation(selectedItem);

  const [answers, setAnswers] = useState<string[]>([]);
  const [claimantAlias, setClaimantAlias] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [receipt, setReceipt] = useState<ClaimReceipt | null>(null);
  const [imgFailed, setImgFailed] = useState(false);

  // 切换物品时清空旧答案、错误与图片容错态
  useEffect(() => {
    setAnswers((qData?.questions ?? []).map(() => ""));
    setSubmitError("");
    setImgFailed(false);
  }, [selectedId, qData?.questions?.length]);

  function handleSelectChange(nextId: string) {
    setSubmitError("");
    setReceipt(null);
    const next = new URLSearchParams(searchParams);
    if (nextId) next.set("itemId", nextId);
    else next.delete("itemId");
    setSearchParams(next, { replace: true });
  }

  function handleUnlinkLost() {
    const next = new URLSearchParams(searchParams);
    next.delete("lostItemId");
    setSearchParams(next, { replace: true });
  }

  function itemOptionLabel(item: PublicItem): string {
    const d = itemDisplayInfo(item);
    return [item.id, d.headline, itemLocation(item.location)].filter(Boolean).join(" · ");
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedId || !qData || !itemClaimable) return;
    setSubmitError("");
    setReceipt(null);

    if (!qData.manual_review_only && answers.some((a) => !a.trim())) {
      setSubmitError(t("请完整回答全部验证问题。", "Please answer all verification questions."));
      return;
    }

    setSubmitting(true);
    try {
      const payload: Record<string, unknown> = {
        found_item_id: selectedId,
        claimant_alias: claimantAlias.trim() || "线下认领人",
        manual_review_requested: qData.manual_review_only,
        answers: qData.manual_review_only ? [] : answers,
      };
      if (linkedLostId) {
        payload.lost_item_id = linkedLostId;
      }

      const res = await apiRequest<SubmitClaimResponse>("/api/claims", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      setReceipt({
        claimId: res.claim?.id || "—",
        foundItemId: res.claim?.found_item_id || selectedId,
        lostItemId: res.claim?.lost_item_id || linkedLostId || undefined,
        status: res.claim?.status || "pending_human_review",
        handoverLocation: res.handover_location || qData.handover_location || "",
      });
      setAnswers((qData.questions ?? []).map(() => ""));
      queryClient.invalidateQueries({ queryKey: ["my-claims"] });
      queryClient.invalidateQueries({ queryKey: ["claim-questions", selectedId] });
    } catch (err) {
      setSubmitError(
        err instanceof ApiError
          ? err.message
          : t("提交认领申请失败，请稍后重试。", "Failed to submit claim."),
      );
    } finally {
      setSubmitting(false);
    }
  }

  const remainingAttempts = qData ? Math.max(0, qData.attempt_limit - qData.attempts_used) : 5;
  const attemptsExhausted = Boolean(qData && remainingAttempts <= 0);
  const selectedDisplay = selectedItem
    ? itemDisplayInfo(selectedItem, showTranslated ? translatedDescription : "")
    : null;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] md:text-[24px]">
          {t("认领中心", "Claim Center")}
        </h1>
        <p className="mt-1 text-[13.5px] text-[#52525B]">
          {t(
            "核对拾物信息 → 回答开放验证题 → 提交申请 → 等待工作人员线下核验交接。",
            "Verify item details → Answer verification questions → Submit request → In-person staff handover.",
          )}
        </p>
      </div>

      <div className="flex items-start gap-2.5 rounded-lg border border-[#E6E6E4] bg-white px-4 py-3 text-xs leading-5 text-[#52525B]">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#7A1B33]" />
        <span>
          {t(
            "验证答案仅在服务端受限库比对，不回显、不写入公开记录，也不经过大模型；提交后仍须工作人员线下核验。",
            "Answers are verified strictly server-side, never shown publicly or sent to LLMs. Final handover always requires in-person staff verification.",
          )}
        </span>
      </div>

      {linkedLostId && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#E6C7CF] bg-[#FBF4F6] px-4 py-2.5 text-xs text-[#7A1B33]">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <Link2 className="h-3.5 w-3.5" />
            {t(
              `已自动关联你的失物记录 ${linkedLostId}，提交认领时将一并带入便于核对。`,
              `Linked to your lost report ${linkedLostId}; it will be included with this claim.`,
            )}
          </span>
          <button
            type="button"
            onClick={handleUnlinkLost}
            className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] hover:bg-[#F2DFE4]"
          >
            <X className="h-3 w-3" />
            {t("取消关联", "Unlink")}
          </button>
        </div>
      )}

      {loadingItems ? (
        <div className="skeleton-shimmer h-44 rounded-lg border border-[#E6E6E4]" />
      ) : openFoundItems.length === 0 && !selectedId ? (
        <div className="rounded-lg border border-[#E6E6E4] bg-white p-10 text-center text-sm text-[#71717A]">
          {t("当前没有可认领的开放拾物记录。", "No open found items available to claim.")}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-5">
          {/* 左侧：目标拾物选择与辨认卡 */}
          <div className="rounded-xl border border-[#E6E6E4] bg-white p-4 lg:col-span-2">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="claim-item-select" className="block text-xs font-medium text-[#52525B]">
                {selectedId
                  ? t("当前核验拾物", "Selected Found Item")
                  : t("选择要认领的拾物", "Select Found Item")}
              </label>
              {selectedId && (
                <span className="font-mono text-[11px] font-medium text-[#7A1B33] tabular-nums">
                  {selectedId}
                </span>
              )}
            </div>
            <select
              id="claim-item-select"
              value={selectableItems.some((i) => i.id === selectedId) ? selectedId : ""}
              onChange={(e) => handleSelectChange(e.target.value)}
              className="mt-1.5 min-h-[40px] w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 py-2 text-sm leading-snug text-[#18181B] outline-none focus:border-[#7A1B33]"
            >
              <option value="">{t("— 请选择要认领的物品 —", "— Choose a found item —")}</option>
              {selectableItems.map((item) => (
                <option key={item.id} value={item.id}>
                  {itemOptionLabel(item)}
                </option>
              ))}
            </select>

            {loadingDirectItem && (
              <div className="mt-4 rounded-md border border-[#E6E6E4] bg-[#F9F9F8] p-3 text-xs text-[#52525B]">
                {t(`正在读取拾物 ${selectedId} 详情...`, `Loading found item ${selectedId}...`)}
              </div>
            )}

            {directItemError && selectedId && (
              <div className="mt-4 rounded-md border border-[#F2C6C2] bg-[#FEF3F2] p-3 text-xs leading-5 text-[#B42318]">
                {t(
                  `未找到编号为 ${selectedId} 的拾物记录，请从上方下拉框重新选择。`,
                  `Found item ${selectedId} does not exist. Please pick another item above.`,
                )}
              </div>
            )}

            {selectedItem && selectedDisplay && (
              <div className="mt-4 overflow-hidden rounded-lg border border-[#E6E6E4]">
                <div className="h-36 bg-[#F4F4F5]">
                  {selectedItem.thumb_url && !imgFailed ? (
                    <img
                      src={selectedItem.thumb_url}
                      alt={selectedDisplay.headline}
                      onError={() => setImgFailed(true)}
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <CategoryPlaceholder
                      category={selectedItem.category}
                      subcategory={selectedItem.subcategory}
                      size="lg"
                    />
                  )}
                </div>
                <div className="space-y-2 bg-[#FAFAFA] p-3.5 text-xs text-[#52525B]">
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-[15px] font-semibold leading-snug text-[#18181B]">
                      {selectedDisplay.headline}
                    </div>
                    <span className="shrink-0 rounded border border-[#E6E6E4] bg-white px-1.5 py-0.5 text-[11px] font-medium text-[#52525B]">
                      {statusLabel(selectedItem.status, selectedItem.type)}
                    </span>
                  </div>
                  {selectedDisplay.hasTagMismatch && selectedDisplay.systemTag && (
                    <div className="text-[11px] text-amber-800">
                      {t(
                        `识别类别：${selectedDisplay.systemTag}（请以原文为准）`,
                        `Tagged: ${selectedDisplay.systemTag} (rely on description)`,
                      )}
                    </div>
                  )}
                  {selectedItem.description && (
                    <p className="leading-5 text-[#52525B]">
                      {showTranslated ? translatedDescription : selectedItem.description}
                    </p>
                  )}
                  {canTranslate && (
                    <button
                      type="button"
                      disabled={translating}
                      onClick={toggleTranslate}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-[#7A1B33] hover:underline"
                    >
                      <Languages className="h-3 w-3" />
                      {translating
                        ? "Translating..."
                        : showTranslated
                          ? "Show original"
                          : "Translate description"}
                    </button>
                  )}
                  <div className="flex items-center gap-1.5 pt-1 text-[#71717A]">
                    <MapPin className="h-3.5 w-3.5 shrink-0" />
                    <span>{itemLocation(selectedItem.location)}</span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[#71717A] tabular-nums">
                    <Clock className="h-3.5 w-3.5 shrink-0" />
                    <span>
                      {t("拾到", "Found")} {formatEventTime(selectedItem.event_time)}
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* 右侧：认领验证与回执卡 */}
          <div className="rounded-xl border border-[#E6E6E4] bg-white p-5 lg:col-span-3">
            <div className="flex items-center justify-between border-b border-[#E6E6E4] pb-3">
              <h2 className="text-[15px] font-semibold text-[#18181B]">
                {t("认领核验表单", "Verification Form")}
              </h2>
              {qData && itemClaimable && (
                <span className="text-xs text-[#71717A] tabular-nums">
                  {t(
                    `本项剩余核验次数 ${remainingAttempts} / ${qData.attempt_limit}`,
                    `Attempts left: ${remainingAttempts} / ${qData.attempt_limit}`,
                  )}
                </span>
              )}
            </div>

            {!selectedId ? (
              <div className="flex flex-col items-center justify-center py-12 text-center">
                <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-lg bg-[#F4F4F5]">
                  <ClipboardText size={24} weight="duotone" className="text-[#7A1B33]" />
                </div>
                <p className="text-sm font-medium text-[#18181B]">
                  {t("请先选择要认领的物品", "Select an item to start verification")}
                </p>
                <p className="mt-1 max-w-sm text-xs leading-5 text-[#71717A]">
                  {t(
                    "你可以在左侧下拉列表中选择，也可以先在物品大厅或智能匹配页找到疑似物品后再点「去认领」。",
                    "Pick a found item on the left, or browse the Items Directory / Smart Matching first.",
                  )}
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  <Link
                    to="/items?type=found"
                    className="btn-secondary min-h-[38px] rounded-md px-3.5 py-2 text-xs font-medium"
                  >
                    {t("去物品大厅看看", "Browse Found Items")}
                  </Link>
                  <Link
                    to="/matching"
                    className="btn-primary min-h-[38px] rounded-md px-3.5 py-2 text-xs font-medium"
                  >
                    {t("用失物匹配拾物", "Run Smart Match")}
                  </Link>
                </div>
              </div>
            ) : directItemClosed && directItem ? (
              <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs leading-5 text-amber-900">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
                <div>
                  <div className="font-semibold">
                    {t(
                      `该拾物当前状态为「${statusLabel(directItem.status, directItem.type)}」`,
                      `This item is currently "${statusLabel(directItem.status, directItem.type)}"`,
                    )}
                  </div>
                  <p className="mt-1">
                    {t(
                      "已归还或已撤销的物品不可再次提交认领申请。如有疑问请联系校区失物招领服务台。",
                      "Returned or revoked items can no longer be claimed online. Please check with the campus desk if needed.",
                    )}
                  </p>
                </div>
              </div>
            ) : loadingQuestions ? (
              <div className="py-10 text-center text-xs text-[#71717A]">
                {t("正在加载核验信息...", "Loading verification questions...")}
              </div>
            ) : qIsError ? (
              <div className="mt-4 rounded-lg border border-[#F2C6C2] bg-[#FEF3F2] p-4 text-xs text-[#B42318]">
                {(qError as Error)?.message ||
                  t("暂时无法读取核验信息，请稍后重试。", "Unable to load verification questions.")}
              </div>
            ) : attemptsExhausted && qData ? (
              <div className="mt-4 space-y-3 rounded-lg border border-amber-200 bg-amber-50/80 p-4 text-xs leading-5 text-amber-950">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <AlertTriangle className="h-4 w-4 text-amber-700" />
                  {t("本物品线上验证次数已达上限", "Online Verification Limit Reached")}
                </div>
                <p>
                  {t(
                    "为防止他人反复试错冒领，系统已锁定该拾物的线上验证提交。如确认是你的物品，请携带校园卡或有效凭证前往线下服务台核验。",
                    "To prevent guessing, online attempts are locked for this item. Please bring your Campus ID to the staff desk for in-person verification.",
                  )}
                </p>
                <div className="rounded border border-amber-200 bg-white px-3 py-2 text-[#18181B]">
                  <span className="text-[#71717A]">{t("线下核验地点：", "Handover Desk: ")}</span>
                  <span className="font-medium">
                    {qData.handover_location || t("由校园工作人员确认", "Confirmed by campus staff")}
                  </span>
                </div>
              </div>
            ) : qData ? (
              <div className="mt-4 space-y-5">
                {/* 可保留的结构化申请回执卡（待审核态绝不使用绿色成功态，避免误解为已通过） */}
                {receipt && (
                  <div className="space-y-3 rounded-lg border border-[#E6C7CF] bg-[#FBF4F6]/65 p-4 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E6C7CF]/70 pb-2.5">
                      <div className="flex items-center gap-2 font-semibold text-[#18181B]">
                        <ShieldCheck className="h-4 w-4 text-[#7A1B33]" />
                        {t("认领申请已提交 · 等待人工审核", "Claim Submitted · Pending Staff Review")}
                      </div>
                      <span className="rounded-full border border-[#E6C7CF] bg-white px-2.5 py-0.5 text-[11px] font-medium text-[#7A1B33]">
                        {statusLabel(receipt.status)}
                      </span>
                    </div>
                    <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <div>
                        <dt className="text-[#71717A]">{t("申请编号", "Claim ID")}</dt>
                        <dd className="mt-0.5 font-mono text-sm font-semibold text-[#18181B] tabular-nums">
                          {receipt.claimId}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[#71717A]">{t("对应拾物 / 关联失物", "Found / Linked Lost")}</dt>
                        <dd className="mt-0.5 font-mono font-medium text-[#18181B] tabular-nums">
                          {receipt.foundItemId}
                          {receipt.lostItemId ? ` ← ${receipt.lostItemId}` : ""}
                        </dd>
                      </div>
                      <div className="sm:col-span-2">
                        <dt className="text-[#71717A]">{t("线下核验地点", "Handover Desk")}</dt>
                        <dd className="mt-0.5 font-medium text-[#18181B]">
                          {receipt.handoverLocation ||
                            t("由校园工作人员联系确认", "To be confirmed by campus staff")}
                        </dd>
                      </div>
                    </dl>
                    <p className="text-[11.5px] leading-5 text-[#52525B]">
                      {t(
                        "请记下申请编号，工作人员核验后会按校园招领流程安排线下归还。你也可在下方「我的认领申请」随时查看本次记录。",
                        "Keep your claim ID for reference. Campus staff will review and coordinate in-person handover.",
                      )}
                    </p>
                  </div>
                )}

                <form onSubmit={handleSubmit} className="space-y-4">
                  {qData.manual_review_only ? (
                    <div className="rounded-lg border border-[#E6E6E4] bg-[#FAFAFA] p-3.5 text-xs leading-5 text-[#52525B]">
                      {t(
                        "该拾物未设置线上验证问题，可直接提交人工核验申请，由工作人员线下核对归属。",
                        "No online verification question is set for this item. Submit a staff verification request instead.",
                      )}
                      <div className="mt-1.5 font-medium text-[#18181B]">
                        {t("线下核验地点：", "Handover Desk: ")}
                        {qData.handover_location || t("由工作人员确认", "Confirmed by staff")}
                      </div>
                    </div>
                  ) : (
                    qData.questions.map((question, idx) => (
                      <div key={idx} className="space-y-1.5">
                        <label className="block text-sm font-medium text-[#18181B]">
                          {t(`验证问题 ${idx + 1}：`, `Question ${idx + 1}: `)}
                          {question}
                        </label>
                        <input
                          type="text"
                          value={answers[idx] || ""}
                          onChange={(e) => {
                            const next = [...answers];
                            next[idx] = e.target.value;
                            setAnswers(next);
                          }}
                          placeholder={t("请输入对应的具体特征答案", "Enter your specific answer")}
                          className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm outline-none focus:border-[#7A1B33]"
                        />
                      </div>
                    ))
                  )}

                  <div className="space-y-1.5">
                    <label className="block text-sm font-medium text-[#18181B]">
                      {t("认领人称呼", "Your Name / Alias")}
                    </label>
                    <input
                      type="text"
                      value={claimantAlias}
                      onChange={(e) => setClaimantAlias(e.target.value)}
                      placeholder={t("如：赵同学（仅工作人员核验时使用）", "e.g. Alex (staff use only)")}
                      className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm outline-none focus:border-[#7A1B33]"
                    />
                  </div>

                  {submitError && (
                    <div className="rounded-md border border-[#F2C6C2] bg-[#FEF3F2] px-3.5 py-2.5 text-xs text-[#B42318]">
                      {submitError}
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={submitting || attemptsExhausted}
                    className="btn-primary min-h-[44px] w-full rounded-md text-sm font-medium disabled:opacity-50"
                  >
                    {submitting
                      ? t("提交中...", "Submitting...")
                      : qData.manual_review_only
                        ? t("提交人工核验申请", "Request Staff Verification")
                        : t("提交认领核验申请", "Submit Claim Request")}
                  </button>
                </form>
              </div>
            ) : null}
          </div>
        </div>
      )}

      <section className="rounded-xl border border-[#E6E6E4] bg-white p-5">
        <h2 className="text-sm font-semibold text-[#18181B]">
          {t("我的认领申请（当前浏览器会话）", "My Claims (Current Browser Session)")}
        </h2>
        {myClaimsData?.claims.length ? (
          <div className="mt-3 divide-y divide-[#E6E6E4]">
            {myClaimsData.claims.map((claim) => (
              <div
                key={claim.id}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm tabular-nums"
              >
                <div className="flex flex-wrap items-center gap-2 text-[#18181B]">
                  <span className="font-mono font-medium">{claim.id}</span>
                  <span className="text-[#E6E6E4]">|</span>
                  <span className="text-[#52525B]">
                    {t("拾物", "Found")} {claim.found_item_id}
                  </span>
                  {claim.lost_item_id && (
                    <span className="rounded border border-[#E6E6E4] bg-[#F9F9F8] px-1.5 py-0.5 font-mono text-[11px] text-[#52525B]">
                      {t("关联失物", "Lost")} {claim.lost_item_id}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-3 text-xs">
                  <span className="rounded border border-[#E6C7CF] bg-[#FBF4F6] px-2 py-0.5 font-medium text-[#7A1B33]">
                    {statusLabel(claim.status)}
                  </span>
                  <span className="text-[#71717A]">{formatEventTime(claim.created_at)}</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-3 flex flex-col items-center py-5 text-center">
            <div className="mb-2.5 flex h-11 w-11 items-center justify-center rounded-lg bg-[#F4F4F5]">
              <ClipboardText size={24} weight="duotone" className="text-[#7A1B33]/80" />
            </div>
            <p className="text-xs text-[#71717A]">
              {t(
                "当前浏览器会话尚未提交认领申请。出于隐私保护，仅展示本会话内提交的记录。",
                "No claims submitted in this browser session yet. Only your own session claims are visible.",
              )}
            </p>
          </div>
        )}
      </section>
    </div>
  );
}
