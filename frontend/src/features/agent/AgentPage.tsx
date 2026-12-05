import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Wrench, Upload, X } from "lucide-react";
import { Link } from "react-router-dom";
import { apiRequest, ApiError } from "@/shared/api/client";
import { invalidateAllItemQueries } from "@/shared/api/queries";
import type { ItemSearchEntry, PublicItem } from "@/shared/api/types";
import { ItemCard } from "@/shared/components/ItemCard";
import { useI18n } from "@/shared/i18n";
import { cn, formatEventTime } from "@/shared/lib/format";
import { validateImageFile, validateVerificationPair } from "@/shared/lib/validation";

interface ChatMessage {
  role: "assistant" | "user";
  content: string;
}

interface MatchCandidate {
  item: PublicItem;
  score: number;
  match_level_label?: string;
}

interface AgentCard {
  card_id: string;
  type: "search_results" | "match_results" | "smart_question" | string;
  results?: ItemSearchEntry[];
  candidates?: MatchCandidate[];
  question?: {
    text?: string;
    options?: string[];
  };
}

interface PendingAction {
  action_id: string;
  action_type: "register_lost" | "register_found" | "submit_claim" | string;
  expires_at?: string;
  display_payload: {
    draft?: {
      category?: string;
      subcategory?: string;
      color?: string;
      brand?: string;
      description?: string;
      event_time?: string;
      location?: { campus?: string; place?: string; floor?: string };
    };
    duplicate_warning?: boolean;
    duplicate_candidates?: string[];
    found_item_id?: string;
    questions?: string[];
    manual_review_only?: boolean;
    handover_location?: string;
  };
}

interface ToolTraceEntry {
  tool?: string;
  name?: string;
  status?: string;
  args?: Record<string, unknown>;
}

interface AgentSessionResponse {
  available: boolean;
  messages: ChatMessage[];
  cards: AgentCard[];
  pending_actions: PendingAction[];
  tool_trace: ToolTraceEntry[];
}

const QUICK_PROMPTS_ZH = [
  "昨天下午在粤海校区图书馆丢了一个黑色无线耳机",
  "今天上午在丽湖校区启明楼捡到一个白色充电宝",
  "帮我查一下粤海校区最近的招领物品",
  "我想认领拾物 F000001",
];

const QUICK_PROMPTS_EN = [
  "I lost black wireless earbuds at Yuehai Library yesterday afternoon",
  "I found a white power bank at Lihu Qiming Building this morning",
  "Search recent found items at Yuehai Campus",
  "I want to claim found item F000001",
];

function RegisterActionCard({
  action,
  onExecuted,
  onCancelled,
}: {
  action: PendingAction;
  onExecuted: (next: AgentSessionResponse) => void;
  onCancelled: (next: AgentSessionResponse) => void;
}) {
  const { locale, t, itemTitle, itemLocation } = useI18n();
  const isEn = locale === "en";
  const isFound = action.action_type === "register_found";
  const label = isFound ? t("拾物", "Found Item") : t("失物", "Lost Item");
  const draft = action.display_payload.draft || {};
  const loc = draft.location || {};
  const draftLabel = itemTitle(draft);

  const [alias, setAlias] = useState("");
  const [imagePath, setImagePath] = useState("");
  const [thumbUrl, setThumbUrl] = useState("");
  const [uploading, setUploading] = useState(false);
  const [verifyQ, setVerifyQ] = useState("");
  const [verifyA, setVerifyA] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const verifyProblems = isFound
    ? validateVerificationPair(verifyQ, verifyA, draft.description || "", isEn)
    : [];

  async function handleUpload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setError("");
    const clientErr = validateImageFile(file, isEn);
    if (clientErr) {
      setError(clientErr);
      e.target.value = "";
      return;
    }
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await apiRequest<{ image_path: string; thumb_url: string }>(
        "/api/media/upload",
        { method: "POST", body: form },
      );
      setImagePath(res.image_path);
      setThumbUrl(res.thumb_url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("图片上传失败", "Photo upload failed"));
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  }

  async function handleConfirm(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (isFound && verifyProblems.length > 0) {
      setError(verifyProblems.join(" "));
      return;
    }
    setSubmitting(true);
    try {
      const payload: Record<string, unknown> = {
        contact_alias: alias.trim(),
        image_path: imagePath,
        duplicate_acknowledged: Boolean(action.display_payload.duplicate_warning),
      };
      if (isFound && verifyQ.trim() && verifyA.trim()) {
        payload.verification_features = [{ question: verifyQ.trim(), answer: verifyA.trim() }];
      }
      const next = await apiRequest<AgentSessionResponse>(
        `/api/agent/actions/${encodeURIComponent(action.action_id)}/execute`,
        { method: "POST", body: JSON.stringify(payload) },
      );
      onExecuted(next);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : t("确认登记失败", "Failed to confirm submission"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCancel() {
    setSubmitting(true);
    try {
      const next = await apiRequest<AgentSessionResponse>(
        `/api/agent/actions/${encodeURIComponent(action.action_id)}`,
        { method: "DELETE" },
      );
      onCancelled(next);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={handleConfirm}
      className="space-y-3.5 rounded-xl border border-[#D4D4D8] bg-white p-4"
    >
      <div className="border-b border-[#E6E6E4] pb-2.5 text-sm font-semibold text-[#18181B]">
        {t(`确认${label}登记信息`, `Confirm ${label} Report`)}
      </div>

      <dl className="grid grid-cols-1 gap-x-4 gap-y-2 rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-3 text-xs sm:grid-cols-2">
        <div>
          <dt className="text-[#71717A]">{t("物品", "Item")}</dt>
          <dd className="mt-0.5 font-medium text-[#18181B]">
            {[itemTitle(draft), draft.brand].filter(Boolean).join(" · ") || "—"}
          </dd>
        </div>
        <div>
          <dt className="text-[#71717A]">{t("地点", "Location")}</dt>
          <dd className="mt-0.5 font-medium text-[#18181B]">{itemLocation(loc)}</dd>
        </div>
        <div>
          <dt className="text-[#71717A]">{t("时间", "Time")}</dt>
          <dd className="mt-0.5 font-medium text-[#18181B] tabular-nums">
            {formatEventTime(draft.event_time)}
          </dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[#71717A]">{t("描述", "Description")}</dt>
          <dd className="mt-0.5 text-[#18181B]">{draft.description || "—"}</dd>
        </div>
      </dl>

      {action.display_payload.duplicate_warning && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-900">
          {t(
            `检测到相似记录 ${(action.display_payload.duplicate_candidates || []).join("、")}。确认后仍会保留为独立记录，不会自动合并。`,
            `Similar record(s) found: ${(action.display_payload.duplicate_candidates || []).join(", ")}. Confirming will keep this as a separate record without auto-merging.`,
          )}
        </div>
      )}

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        <input
          type="text"
          value={alias}
          onChange={(e) => setAlias(e.target.value)}
          placeholder={t("联系人称呼（可选，仅内部可见）", "Contact name (optional, staff only)")}
          className="h-9 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
        />
        {thumbUrl ? (
          <div className="flex h-9 items-center justify-between rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] px-2.5">
            <div className="flex items-center gap-2">
              <img src={thumbUrl} alt="preview" className="h-6 w-6 rounded object-cover" />
              <span className="text-xs text-[#18181B]">{t("已附照片", "Photo attached")}</span>
            </div>
            <button
              type="button"
              onClick={() => {
                setImagePath("");
                setThumbUrl("");
              }}
              className="text-[#71717A] hover:text-[#18181B]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <label className="flex h-9 cursor-pointer items-center justify-between rounded-lg border border-dashed border-[#D4D4D8] bg-[#F9F9F8] px-3 text-xs text-[#52525B] hover:border-[#7A1B33]">
            <span>{uploading ? t("上传中...", "Uploading...") : t("附加实物照片（可选）", "Attach photo (optional)")}</span>
            <Upload className="h-3.5 w-3.5 text-[#71717A]" />
            <input
              type="file"
              accept=".jpg,.jpeg,.png,.webp"
              onChange={handleUpload}
              disabled={uploading}
              className="hidden"
            />
          </label>
        )}
      </div>

      {isFound && (
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          <input
            type="text"
            value={verifyQ}
            onChange={(e) => setVerifyQ(e.target.value)}
            placeholder={t("认领验证问题（可选，如：挂件图案？）", "Verification question (optional)")}
            className="h-9 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
          />
          <input
            type="text"
            value={verifyA}
            onChange={(e) => setVerifyA(e.target.value)}
            placeholder={t("对应答案（不公开）", "Expected answer (kept private)")}
            className="h-9 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
          />
        </div>
      )}

      {error && <p className="text-xs text-[#B83B3E]">{error}</p>}

      <div className="flex items-center justify-between gap-3 pt-1">
        <span className="text-[11px] text-[#71717A]">
          {t(
            "以上补充信息直接提交至服务端，不进入模型对话上下文。",
            "Supplementary details are sent directly to the server and never enter the LLM context.",
          )}
        </span>
        <div className="flex shrink-0 gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={handleCancel}
            className="h-8 rounded-lg border border-[#E6E6E4] px-3 text-xs text-[#52525B] hover:border-[#D4D4D8]"
          >
            {t("取消", "Cancel")}
          </button>
          <button
            type="submit"
            disabled={submitting || uploading || verifyProblems.length > 0}
            className="btn-primary h-8 rounded-lg px-4 text-xs font-medium disabled:opacity-50"
          >
            {submitting
              ? t("写入中...", "Saving...")
              : t(`确认登记${label}（${draftLabel}）`, `Confirm ${label} (${draftLabel})`)}
          </button>
        </div>
      </div>
    </form>
  );
}

function ClaimActionCard({
  action,
  onExecuted,
  onCancelled,
}: {
  action: PendingAction;
  onExecuted: (next: AgentSessionResponse) => void;
  onCancelled: (next: AgentSessionResponse) => void;
}) {
  const { t } = useI18n();
  const questions = action.display_payload.questions || [];
  const manualOnly = action.display_payload.manual_review_only === true;
  const [alias, setAlias] = useState("");
  const [answers, setAnswers] = useState<string[]>(() => questions.map(() => ""));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  async function handleConfirm(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (!manualOnly && answers.some((a) => !a.trim())) {
      setError(t("请完整回答全部验证问题。", "Please answer all verification questions."));
      return;
    }
    setSubmitting(true);
    try {
      const next = await apiRequest<AgentSessionResponse>(
        `/api/agent/actions/${encodeURIComponent(action.action_id)}/execute`,
        {
          method: "POST",
          body: JSON.stringify({
            claimant_alias: alias.trim() || "线下认领人",
            answers: manualOnly ? [] : answers,
          }),
        },
      );
      onExecuted(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("提交认领失败", "Claim submission failed"));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCancel() {
    setSubmitting(true);
    try {
      const next = await apiRequest<AgentSessionResponse>(
        `/api/agent/actions/${encodeURIComponent(action.action_id)}`,
        { method: "DELETE" },
      );
      onCancelled(next);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={handleConfirm}
      className="space-y-3.5 rounded-xl border border-[#D4D4D8] bg-white p-4"
    >
      <div className="border-b border-[#E6E6E4] pb-2.5 text-sm font-semibold text-[#18181B]">
        {t(
          `确认认领申请（拾物 ${action.display_payload.found_item_id}）`,
          `Confirm Claim Request (Item ${action.display_payload.found_item_id})`,
        )}
      </div>

      {manualOnly ? (
        <div className="rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-3 text-xs text-[#52525B]">
          {t(
            `该拾物未设置线上验证问题，将提交人工核验。线下交接地点：${action.display_payload.handover_location || "由工作人员确认"}`,
            `No online verification questions set. Staff will verify in person. Handover point: ${action.display_payload.handover_location || "Confirmed by staff"}`,
          )}
        </div>
      ) : (
        <div className="space-y-2.5">
          {questions.map((q, idx) => (
            <div key={idx} className="space-y-1">
              <label className="block text-xs font-medium text-[#18181B]">
                {t(`问题 ${idx + 1}：${q}`, `Q${idx + 1}: ${q}`)}
              </label>
              <input
                type="text"
                value={answers[idx] || ""}
                onChange={(e) => {
                  const next = [...answers];
                  next[idx] = e.target.value;
                  setAnswers(next);
                }}
                placeholder={t("请输入答案", "Enter your answer")}
                className="h-9 w-full rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
              />
            </div>
          ))}
        </div>
      )}

      <input
        type="text"
        value={alias}
        onChange={(e) => setAlias(e.target.value)}
        placeholder={t("认领人称呼（如：赵同学）", "Your name / alias (e.g. Alex)")}
        className="h-9 w-full rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
      />

      {error && <p className="text-xs text-[#B83B3E]">{error}</p>}

      <div className="flex items-center justify-between gap-3 pt-1">
        <span className="text-[11px] text-[#71717A]">
          {t(
            "答案仅在服务端受限库核验，不发送给大模型，结果待工作人员审核。",
            "Answers are verified only on the server and never sent to the LLM. Final approval is handled by staff.",
          )}
        </span>
        <div className="flex shrink-0 gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={handleCancel}
            className="h-8 rounded-lg border border-[#E6E6E4] px-3 text-xs text-[#52525B] hover:border-[#D4D4D8]"
          >
            {t("取消", "Cancel")}
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="btn-primary h-8 rounded-lg px-4 text-xs font-medium disabled:opacity-50"
          >
            {submitting ? t("提交中...", "Submitting...") : t("确认提交", "Submit Claim")}
          </button>
        </div>
      </div>
    </form>
  );
}

export function AgentPage() {
  const { locale, t, itemTitle, itemLocation } = useI18n();
  const queryClient = useQueryClient();
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState("");
  const [showTrace, setShowTrace] = useState(false);
  const [questionAnswers, setQuestionAnswers] = useState<Record<string, string>>({});
  const bottomRef = useRef<HTMLDivElement>(null);

  const { data: session, isLoading } = useQuery({
    queryKey: ["agent-session"],
    queryFn: () => apiRequest<AgentSessionResponse>("/api/agent/session"),
  });

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [session?.messages.length, session?.cards.length, session?.pending_actions.length]);

  function updateSessionOnly(next: AgentSessionResponse) {
    queryClient.setQueryData(["agent-session"], next);
  }

  function updateSessionAfterMutation(next: AgentSessionResponse) {
    queryClient.setQueryData(["agent-session"], next);
    invalidateAllItemQueries(queryClient);
    queryClient.invalidateQueries({ queryKey: ["my-claims"] });
  }

  async function sendPrompt(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending) return;
    setSendError("");
    setInput("");
    setSending(true);
    try {
      const next = await apiRequest<AgentSessionResponse>("/api/agent/messages", {
        method: "POST",
        body: JSON.stringify({ content: trimmed }),
      });
      // 普通聊天只更新会话缓存，不误刷全站物品列表
      updateSessionOnly(next);
    } catch (err) {
      setSendError(
        err instanceof ApiError
          ? err.message
          : t("请求失败，请稍后重试。", "Request failed. Please try again."),
      );
    } finally {
      setSending(false);
    }
  }

  async function handleReset() {
    setSendError("");
    const next = await apiRequest<AgentSessionResponse>("/api/agent/session/reset", {
      method: "POST",
    });
    updateSessionOnly(next);
  }

  if (isLoading) {
    return (
      <div className="py-12 text-center text-sm text-[#71717A]">
        {t("正在加载对话...", "Loading conversation...")}
      </div>
    );
  }

  if (session && !session.available) {
    return (
      <div className="mx-auto max-w-xl space-y-4 rounded-xl border border-[#E6E6E4] bg-white p-6">
        <div>
          <h1 className="text-lg font-semibold text-[#18181B]">
            {t("可以继续查找物品或按表单登记", "Continue Searching or Report via Standard Forms")}
          </h1>
          <p className="mt-1.5 text-xs leading-5 text-[#52525B]">
            {t(
              "当前环境未启用对话式智能助手（未配置大模型 API），但物品检索、多维智能匹配、失物/拾物登记与认领核验均可正常使用。",
              "The conversational assistant is offline in this environment (LLM API unconfigured). Search, smart matching, reporting, and claiming are fully available.",
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Link
            to="/items"
            className="btn-obsidian inline-flex min-h-[42px] items-center rounded-lg px-4 text-xs font-medium"
          >
            {t("浏览物品大厅", "Browse Items Directory")}
          </Link>
          <Link
            to="/register/lost"
            className="btn-primary inline-flex min-h-[42px] items-center rounded-lg px-4 text-xs font-medium"
          >
            {t("我丢了东西（失物登记）", "Report Lost Item")}
          </Link>
          <Link
            to="/register/found"
            className="btn-secondary inline-flex min-h-[42px] items-center rounded-lg px-4 text-xs font-medium text-[#18181B]"
          >
            {t("我捡到东西（拾物登记）", "Report Found Item")}
          </Link>
          <Link
            to="/matching"
            className="btn-secondary inline-flex min-h-[42px] items-center rounded-lg px-4 text-xs font-medium text-[#18181B]"
          >
            {t("智能匹配", "Smart Matching")}
          </Link>
        </div>
      </div>
    );
  }

  const messages = session?.messages ?? [];
  const cards = session?.cards ?? [];
  const pendingActions = session?.pending_actions ?? [];
  const toolTrace = session?.tool_trace ?? [];
  const quickPrompts = locale === "en" ? QUICK_PROMPTS_EN : QUICK_PROMPTS_ZH;

  return (
    <div className="mx-auto flex max-w-3xl flex-col space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#18181B]">
            {t("智能助手", "AI Assistant")}
          </h1>
          <p className="mt-0.5 text-xs text-[#71717A]">
            {t(
              "通过文字描述办理查询、登记草稿与认领准备，所有写入均需手动确认。",
              "Describe what you lost or found to search, draft reports, or prepare claims. Every write action requires manual confirmation.",
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowTrace((v) => !v)}
            className="flex h-8 items-center gap-1.5 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs text-[#52525B] hover:border-[#D4D4D8]"
          >
            <Wrench className="h-3.5 w-3.5" />
            {t(`调用记录 (${toolTrace.length})`, `Tool Calls (${toolTrace.length})`)}
          </button>
          <button
            type="button"
            onClick={handleReset}
            className="flex h-8 items-center gap-1.5 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs text-[#52525B] hover:border-[#D4D4D8]"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {t("重置会话", "Reset")}
          </button>
        </div>
      </div>

      {showTrace && (
        <div className="rounded-xl border border-[#E6E6E4] bg-white p-3.5 text-xs">
          <div className="font-medium text-[#18181B]">{t("工具调用记录", "Tool Call Trace")}</div>
          {toolTrace.length === 0 ? (
            <p className="mt-1.5 text-[#71717A]">{t("暂无记录。", "No tool calls yet.")}</p>
          ) : (
            <div className="mt-2 max-h-44 space-y-1 overflow-y-auto font-mono text-[11px] text-[#52525B]">
              {toolTrace.map((entry, i) => (
                <div key={i} className="rounded bg-[#F4F4F5] px-2.5 py-1.5">
                  <span className="font-semibold text-[#7A1B33]">
                    {entry.tool || entry.name || "tool"}
                  </span>{" "}
                  <span>{JSON.stringify(entry.args || {})}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 对话主区 */}
      <div className="space-y-3 rounded-xl border border-[#E6E6E4] bg-white p-4 md:p-5">
        {messages.map((msg, idx) => (
          <div
            key={idx}
            className={cn("flex", msg.role === "user" ? "justify-end" : "justify-start")}
          >
            <div
              className={cn(
                "max-w-[85%] rounded-lg px-3.5 py-2.5 text-sm leading-6 whitespace-pre-wrap",
                msg.role === "user"
                  ? "bg-[#F2F2F1] text-[#18181B]"
                  : "border border-[#E6E6E4] bg-white text-[#18181B]",
              )}
            >
              {msg.content}
            </div>
          </div>
        ))}

        {messages.length <= 1 && (
          <div className="border-t border-[#E6E6E4] pt-3">
            <div className="mb-2 text-xs text-[#71717A]">
              {t("示例指令：", "Try asking:")}
            </div>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {quickPrompts.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => void sendPrompt(prompt)}
                  className="rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] px-3 py-2 text-left text-xs text-[#52525B] transition-colors hover:border-[#D4D4D8] hover:bg-white hover:text-[#18181B]"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}

        {cards.map((card) => {
          if (card.type === "search_results") {
            const results = card.results || [];
            return (
              <div key={card.card_id} className="space-y-2.5 pt-1">
                <div className="text-xs font-medium text-[#52525B]">
                  {t(`查询结果（${results.length}）`, `Search Results (${results.length})`)}
                </div>
                {results.length ? (
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    {results.map((entry) => (
                      <ItemCard key={entry.item.id} item={entry.item} relevance={entry.relevance} />
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#71717A]">
                    {t("没有符合条件的公开记录。", "No matching public records found.")}
                  </p>
                )}
              </div>
            );
          }

          if (card.type === "match_results") {
            const candidates = card.candidates || [];
            return (
              <div
                key={card.card_id}
                className="space-y-2.5 rounded-xl border border-[#E6E6E4] bg-[#F9F9F8] p-3.5"
              >
                <div className="text-xs font-semibold text-[#18181B]">
                  {t(
                    "候选匹配结果（仅供参考，不构成归属认定）",
                    "Candidate Matches (For reference only; staff verification required)",
                  )}
                </div>
                <div className="divide-y divide-[#E6E6E4] rounded-lg border border-[#E6E6E4] bg-white">
                  {candidates.map((cand) => (
                    <div
                      key={cand.item.id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                    >
                      <div>
                        <div className="flex items-center gap-2 tabular-nums">
                          <span className="font-semibold text-[#7A1B33]">
                            {cand.score.toFixed(1)} {t("分", "pts")}
                          </span>
                          <span className="text-[#71717A]">
                            {cand.match_level_label || t("候选", "Candidate")}
                          </span>
                          <span className="font-medium text-[#18181B]">{cand.item.id}</span>
                        </div>
                        <div className="mt-0.5 text-[#52525B]">
                          {[itemTitle(cand.item), itemLocation(cand.item.location)]
                            .filter(Boolean)
                            .join(" · ")}
                        </div>
                      </div>
                      {cand.item.type === "found" && cand.item.status === "open" && (
                        <button
                          type="button"
                          onClick={() =>
                            void sendPrompt(
                              t(
                                `我想发起认领拾物 ${cand.item.id}，请准备安全认领表单。`,
                                `I want to claim found item ${cand.item.id}. Please prepare the secure claim form.`,
                              ),
                            )
                          }
                          className="btn-primary rounded-lg px-3 py-1.5 text-xs font-medium"
                        >
                          {t(`申请认领 ${cand.item.id}`, `Claim ${cand.item.id}`)}
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            );
          }

          if (card.type === "smart_question") {
            const q = card.question || {};
            const ans = questionAnswers[card.card_id] || "";
            return (
              <div
                key={card.card_id}
                className="space-y-2.5 rounded-xl border border-[#E6E6E4] bg-[#F9F9F8] p-3.5"
              >
                <div className="text-xs font-semibold text-[#18181B]">
                  {t("补充确认", "Follow-up Question")}
                </div>
                <p className="text-sm text-[#18181B]">
                  {q.text || t("请补充一项可公开特征。", "Please provide one more public detail.")}
                </p>
                {q.options && q.options.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {q.options.map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => void sendPrompt(`对刚才的智能追问，我的回答是：${opt}`)}
                        className="rounded-md border border-[#E6E6E4] bg-white px-2.5 py-1 text-xs text-[#18181B] hover:border-[#7A1B33]"
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                )}
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={ans}
                    onChange={(e) =>
                      setQuestionAnswers((prev) => ({ ...prev, [card.card_id]: e.target.value }))
                    }
                    placeholder={t("输入补充回答", "Enter your answer")}
                    className="h-8 flex-1 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs outline-none focus:border-[#7A1B33]"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      ans.trim() && void sendPrompt(`对刚才的智能追问，我的回答是：${ans.trim()}`)
                    }
                    className="btn-primary h-8 rounded-lg px-3.5 text-xs font-medium"
                  >
                    {t("提交", "Submit")}
                  </button>
                  <button
                    type="button"
                    onClick={() => void sendPrompt("对刚才的智能追问，我的回答是：不确定")}
                    className="h-8 rounded-lg border border-[#E6E6E4] bg-white px-3 text-xs text-[#52525B]"
                  >
                    {t("不确定", "Not sure")}
                  </button>
                </div>
              </div>
            );
          }

          return null;
        })}

        {pendingActions.map((action) =>
          action.action_type === "submit_claim" ? (
            <ClaimActionCard
              key={action.action_id}
              action={action}
              onExecuted={updateSessionAfterMutation}
              onCancelled={updateSessionOnly}
            />
          ) : (
            <RegisterActionCard
              key={action.action_id}
              action={action}
              onExecuted={updateSessionAfterMutation}
              onCancelled={updateSessionOnly}
            />
          ),
        )}

        {sending && (
          <div className="text-xs text-[#71717A]">{t("正在处理请求...", "Processing...")}</div>
        )}
        <div ref={bottomRef} />
      </div>

      {sendError && (
        <div className="rounded-lg border border-[#E7C2C3] bg-[#FDF2F2] px-3.5 py-2.5 text-xs text-[#B83B3E]">
          {sendError}
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void sendPrompt(input);
        }}
        className="flex gap-2"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={sending}
          placeholder={t(
            "输入你要办理的事项，例如：昨天在粤海图书馆丢了一个黑色耳机",
            "Describe what you need, e.g. I lost black earbuds at Yuehai Library yesterday",
          )}
          className="h-10 flex-1 rounded-lg border border-[#E6E6E4] bg-white px-3.5 text-sm text-[#18181B] outline-none focus:border-[#7A1B33]"
        />
        <button
          type="submit"
          disabled={sending || !input.trim()}
          className="btn-primary h-10 rounded-lg px-5 text-sm font-medium disabled:opacity-50"
        >
          {t("发送", "Send")}
        </button>
      </form>
    </div>
  );
}
