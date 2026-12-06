import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Headphones,
  Loader2,
  MapPin,
  Package,
  ShieldCheck,
} from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useQueryClient } from "@tanstack/react-query";
import { FinderComparisons } from "./FinderComparisons";
import { Link } from "react-router-dom";
import { useI18n } from "@/shared/i18n";
import { errorMessage, finder, formatTime, type Candidate, type Notice, type Place, type Task } from "./finder";

const primary = "btn-primary inline-flex min-h-10 items-center justify-center gap-2 rounded-[10px] px-4 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-45";
const secondary = "btn-secondary inline-flex min-h-10 items-center justify-center gap-2 rounded-[10px] px-3.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50";
const ghost = "inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium text-ink-secondary transition-colors hover:bg-linen hover:text-ink disabled:opacity-50";
const EASE = [0.22, 1, 0.36, 1] as const;
const VISIBLE_REASONS = 3;

function formatEvidenceItem(raw: string, t: (zh: string, en: string) => string): { label: string; muted: boolean } {
  const text = raw.trim();
  if (/Embedding\s*不可用/i.test(text)) {
    return { label: t("未使用向量，按文字与属性比对", "Text & attribute rules (no embeddings)"), muted: true };
  }
  const colorMatch = text.match(/标准化后同为\s*([^）)。\s]+)/);
  if (colorMatch) return { label: t(`颜色一致：${colorMatch[1]}`, `Color: ${colorMatch[1]}`), muted: false };
  return { label: text, muted: false };
}

function isAudioItem(title: string) {
  return /耳机|airpods|earbuds|headphone/i.test(title);
}

/** 匹配度：数字 + 细进度条；明确它只用于排序 */
function ScoreMeter({ score, label }: { score: number; label: string }) {
  const value = Math.max(0, Math.min(100, Math.round(score)));
  return (
    <div className="w-[72px] shrink-0 text-right" title={label}>
      <div className="flex items-baseline justify-end gap-0.5">
        <span className="text-lg font-semibold leading-none tracking-tight text-ink tabular-nums">{value}</span>
        <span className="text-[10px] text-ink-muted">/100</span>
      </div>
      <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-linen">
        <m.div
          className="h-full rounded-full bg-primary"
          initial={{ width: 0 }}
          animate={{ width: value + "%" }}
          transition={{ duration: 0.6, ease: EASE }}
        />
      </div>
      <p className="mt-1 text-[10px] text-ink-muted">{label}</p>
    </div>
  );
}

function EmptyBlock({ title, body, children }: { title: string; body: string; children?: React.ReactNode }) {
  return (
    <div className="lf-card px-6 py-14 text-center">
      <h3 className="text-base font-semibold text-ink">{title}</h3>
      <p className="mx-auto mt-2 max-w-sm text-sm leading-6 text-ink-secondary">{body}</p>
      {children && <div className="mt-6 flex flex-wrap items-center justify-center gap-2">{children}</div>}
    </div>
  );
}

export function FinderTasks({
  tasks, activeId, notices = [], onSelect, onMap, onNotice, onClose, onDemoFound, onStartRegister,
  busy, closing = false, publishing = false, demo, places,
}: {
  tasks: Task[];
  activeId: string;
  notices?: Notice[];
  onSelect: (id: string) => void;
  onMap: (task: Task, found: Candidate) => void;
  onNotice: () => void;
  onClose: (id: string) => void;
  onDemoFound: () => void;
  onStartRegister?: () => void;
  busy: boolean;
  closing?: boolean;
  publishing?: boolean;
  demo: boolean;
  places: Place[];
}) {
  const { t, placeLabel } = useI18n();
  const queryClient = useQueryClient();
  const task = tasks.find((entry) => entry.id === activeId) ?? tasks[0];
  const [claimFor, setClaimFor] = useState("");
  const [answer, setAnswer] = useState("");
  const [claimFeedback, setClaimFeedback] = useState<{ foundId: string; tone: "success" | "error"; text: string } | null>(null);
  const [claiming, setClaiming] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const claimFormRef = useRef<HTMLFormElement>(null);
  const claimInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => { setConfirmClose(false); }, [task?.id]);

  useEffect(() => {
    if (!claimFor) return;
    const timer = window.setTimeout(() => {
      const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      claimFormRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
      claimInputRef.current?.focus({ preventScroll: true });
    }, 120);
    return () => window.clearTimeout(timer);
  }, [claimFor]);

  function openClaim(foundId: string) {
    setClaimFor(foundId);
    setAnswer("");
    if (foundId) setClaimFeedback(null);
  }

  async function submitClaim(event: FormEvent, item: Candidate) {
    event.preventDefault();
    if (!task || !answer.trim()) return;
    setClaiming(true);
    setClaimFeedback(null);
    try {
      const result = await finder<{ status: string }>("/tasks/" + task.id + "/claim", {
        demo, found_id: item.found_id, answer: answer.trim(),
      });
      if (result.status === "needs_review") {
        setClaimFeedback({
          foundId: item.found_id,
          tone: "success",
          text: demo
            ? t("暗记核验通过，等待模拟工作人员确认。", "Verified. Awaiting simulated staff confirmation.")
            : t("归属证明已提交，等待工作人员线下核验。", "Submitted. Staff will verify in person."),
        });
        setAnswer("");
        setClaimFor("");
        void queryClient.invalidateQueries({ queryKey: ["finder-tasks", demo] });
      } else {
        setClaimFeedback({ foundId: item.found_id, tone: "error", text: t("答案不一致。请回忆只有物主知道的细节。", "That doesn't match. Try a detail only the owner would know.") });
      }
    } catch (error) {
      setClaimFeedback({ foundId: item.found_id, tone: "error", text: errorMessage(error) });
    } finally {
      setClaiming(false);
    }
  }

  if (!task) {
    return (
      <EmptyBlock
        title={demo ? t("还没有演示任务", "No demo task yet") : t("还没有寻物任务", "No search tasks yet")}
        body={demo
          ? t("回到「登记」载入 AirPods 案例并确认档案。", "Load the AirPods case in Register and confirm the record.")
          : t("确认失物档案后，系统会比对已有和之后登记的拾物。记录只保存在当前浏览器。", "Confirm a lost-item record to start matching. Records stay in this browser.")}
      >
        {onStartRegister && <button type="button" className={primary} onClick={onStartRegister}>{demo ? t("去载入案例", "Load case") : t("登记失物", "Report Lost Item")}</button>}
      </EmptyBlock>
    );
  }

  const taskNoticeCount = notices.filter((notice) => notice.task_id === task.id).length;
  const placeText = task.draft.geo_points?.length
    ? task.draft.geo_points.map((point) => point.name).join(" → ")
    : task.draft.place_ids.map((id) => placeLabel(places.find((place) => place.id === id)?.name ?? id)).join(" → ");
  const active = task.status === "active";

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(240px,.62fr)_minmax(0,1.65fr)]" data-testid="finder-tasks">
      {/* 任务列表 */}
      <aside className="lf-card overflow-hidden lg:sticky lg:top-20">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <span className="lf-eyebrow">{t("任务", "TASKS")}</span>
          <span className="text-xs text-ink-muted tabular-nums">{tasks.length}</span>
        </div>
        <div className="max-h-[380px] overflow-y-auto p-1.5">
          {tasks.map((entry) => {
            const selected = task.id === entry.id;
            const open = entry.status === "active";
            return (
              <button
                key={entry.id}
                type="button"
                disabled={busy || claiming}
                onClick={() => { onSelect(entry.id); openClaim(""); setClaimFeedback(null); }}
                aria-pressed={selected}
                className={
                  "relative flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-colors " +
                  (selected ? "bg-primary-soft" : "hover:bg-canvas")
                }
              >
                <span className={"lf-dot " + (open ? "bg-primary" : "bg-border-strong")} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className={"block truncate text-sm " + (selected ? "font-semibold text-primary" : "font-medium text-ink")}>{entry.draft.title}</span>
                  <span className="mt-0.5 block text-xs text-ink-muted">
                    {open ? t("寻找中", "Active") : t("已结束", "Closed")}
                    {entry.candidates.length > 0 && <> · {t(`${entry.candidates.length} 个候选`, `${entry.candidates.length} match(es)`)}</>}
                  </span>
                </span>
                <ChevronRight size={14} className={selected ? "text-primary" : "text-ink-muted"} />
              </button>
            );
          })}
        </div>
      </aside>

      {/* 任务详情 */}
      <m.section
        key={task.id}
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.26, ease: EASE }}
        className="lf-card min-w-0 overflow-hidden"
      >
        <div className="border-b border-border px-5 py-5 md:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <span className={"lf-chip " + (active ? "bg-primary-soft text-primary" : "bg-linen text-ink-muted")}>
              <span className={"lf-dot " + (active ? "bg-primary" : "bg-ink-muted")} />
              {active ? t("寻找中 · 自动比对", "Active · Matching") : t("已结束 · 停止比对", "Closed")}
            </span>
            {task.created_at && <span className="text-xs text-ink-muted">{t("创建于 ", "Created ")}{formatTime(task.created_at)}</span>}
            {taskNoticeCount > 0 && (
              <button type="button" onClick={onNotice} className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
                <Bell size={12} />{t(`${taskNoticeCount} 条提醒`, `${taskNoticeCount} notice(s)`)}
              </button>
            )}
          </div>
          <h2 className="mt-3 text-xl font-semibold tracking-[-0.015em] text-ink">{task.draft.title}</h2>
          {active && (
            <a href="#finder-comparisons" className="inline-flex min-h-11 items-center gap-1.5 text-sm font-medium text-primary hover:underline md:hidden">
              {t("查看全部拾物对比", "Compare All Found Items")}<ChevronDown size={15} aria-hidden />
            </a>
          )}
          {task.draft.description && <p className="mt-1.5 text-sm leading-6 text-ink-secondary">{task.draft.description}</p>}
          {placeText && (
            <p className="mt-2 flex items-start gap-1.5 text-xs text-ink-muted">
              <MapPin size={13} className="mt-px shrink-0 text-primary" />
              <span>{placeText}</span>
            </p>
          )}
        </div>

        {demo && active && task.candidates.length === 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-primary-soft/60 px-5 py-4 md:px-6">
            <div className="max-w-md">
              <p className="text-sm font-semibold text-primary">{t("下一步：模拟拾物", "Next: simulate a found report")}</p>
              <p className="mt-0.5 text-xs leading-5 text-primary/80">{t("另一位同学在凯风餐厅拾到白色 AirPods。", "Another student finds white AirPods at Kaifeng Canteen.")}</p>
            </div>
            <button data-testid="finder-demo-found" type="button" disabled={busy} onClick={onDemoFound} className={primary}>
              {publishing ? <><Loader2 size={15} className="animate-spin" />{t("发布中…", "Publishing…")}</> : t("模拟拾物发布", "Simulate Found Report")}
            </button>
          </div>
        )}

        <div className="px-5 py-5 md:px-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-sm font-semibold text-ink">
              {t("候选拾物", "Candidates")}
              <span className="ml-1.5 text-ink-muted tabular-nums">{task.candidates.length}</span>
            </h3>
            {task.candidates.length > 0 && <span className="text-[11px] text-ink-muted">{t("按匹配度排序 · 归属以人工核验为准", "Ranked by match · Ownership verified by staff")}</span>}
          </div>

          {task.candidates.length === 0 && (
            <p className="mt-3 rounded-xl bg-canvas px-4 py-6 text-center text-sm text-ink-secondary">
              {active
                ? t("暂无候选。有符合的拾物登记时会出现在这里。", "No candidates yet. Matching found reports will appear here.")
                : t("任务已结束，没有候选。", "Task closed with no candidates.")}
            </p>
          )}

          <div className="mt-3 space-y-3">
            {task.candidates.map((candidate, index) => {
              const candidatePlace = candidate.draft.geo_points?.length
                ? candidate.draft.geo_points.map((point) => point.name).join(" · ")
                : candidate.draft.place_ids.map((id) => placeLabel(places.find((place) => place.id === id)?.name ?? id)).join(" · ");
              const timeText = formatTime(candidate.draft.end || candidate.draft.start);
              const reasons = candidate.evidence.map((line) => formatEvidenceItem(line, t));
              const showAll = expanded[candidate.found_id];
              const visible = showAll ? reasons : reasons.slice(0, VISIBLE_REASONS);
              const feedbackForItem = claimFeedback?.foundId === candidate.found_id ? claimFeedback : null;
              const pending = candidate.claim_status === "needs_review";
              const Icon = isAudioItem(candidate.draft.title) ? Headphones : Package;
              const hasMap = candidate.draft.place_ids.length > 0 || Boolean(candidate.draft.geo_points?.length);
              const claimOpen = claimFor === candidate.found_id && active;

              return (
                <m.article
                  key={candidate.found_id}
                  id={"finder-candidate-" + candidate.found_id}
                  data-testid="finder-candidate"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.3, delay: Math.min(index, 5) * 0.05, ease: EASE }}
                  className={"overflow-hidden rounded-xl border bg-white transition-colors " + (claimOpen ? "border-primary-border" : "border-border")}
                >
                  <div className="flex gap-4 p-4">
                    {candidate.image ? (
                      <img alt={demo ? t("模拟拾物照片", "Simulated photo") : t("拾物照片", "Found item photo")} src={candidate.image} className="size-[72px] shrink-0 rounded-lg border border-border object-cover sm:size-20" />
                    ) : (
                      <div className="grid size-[72px] shrink-0 place-content-center rounded-lg bg-canvas text-ink-muted sm:size-20"><Icon size={24} aria-hidden /></div>
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <h4 className="truncate text-[15px] font-semibold text-ink">{candidate.draft.title}</h4>
                          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-ink-secondary">
                            {candidatePlace && <span className="inline-flex items-center gap-1"><MapPin size={12} className="text-primary" />{candidatePlace}</span>}
                            {timeText && <span className="inline-flex items-center gap-1 text-ink-muted"><Clock size={12} />{timeText}</span>}
                          </div>
                        </div>
                        <ScoreMeter score={candidate.score} label={t("匹配度", "Match")} />
                      </div>
                      {candidate.draft.description && <p className="mt-2 line-clamp-2 text-[13px] leading-5 text-ink-secondary">{candidate.draft.description}</p>}
                    </div>
                  </div>

                  {(reasons.length > 0 || candidate.conflicts.length > 0) && (
                    <div className="px-4 pb-3.5">
                      <ul aria-label={t("匹配依据", "Match reasons")} className="flex flex-wrap gap-1.5">
                        {visible.map((item, i) => (
                          <li key={i} className={"rounded-md px-2 py-1 text-xs " + (item.muted ? "bg-canvas text-ink-muted" : "bg-linen text-ink-secondary")}>{item.label}</li>
                        ))}
                        {reasons.length > VISIBLE_REASONS && (
                          <li>
                            <button
                              type="button"
                              onClick={() => setExpanded((prev) => ({ ...prev, [candidate.found_id]: !showAll }))}
                              className="inline-flex items-center gap-0.5 rounded-md px-2 py-1 text-xs font-medium text-primary hover:bg-primary-soft"
                            >
                              {showAll ? t("收起", "Less") : t(`另 ${reasons.length - VISIBLE_REASONS} 条`, `+${reasons.length - VISIBLE_REASONS} more`)}
                              <ChevronDown size={12} className={"transition-transform " + (showAll ? "rotate-180" : "")} />
                            </button>
                          </li>
                        )}
                      </ul>
                      {typeof candidate.coverage === "number" && (
                        <p className="mt-2 text-[11px] text-ink-muted">{t("证据覆盖", "Evidence coverage")} {Math.round(candidate.coverage * 100)}%</p>
                      )}
                      {candidate.conflicts.length > 0 && (
                        <p className="mt-2 flex items-start gap-1.5 text-xs leading-5 text-danger">
                          <AlertTriangle size={13} className="mt-0.5 shrink-0" /><span>{candidate.conflicts.join(" · ")}</span>
                        </p>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-canvas/50 px-4 py-2.5">
                    <div className="min-w-0 text-xs">
                      {feedbackForItem?.tone === "success" ? (
                        <span role="status" data-testid="finder-claim-result" className="inline-flex items-center gap-1.5 font-medium text-success">
                          <CheckCircle2 size={14} />{feedbackForItem.text}
                        </span>
                      ) : pending ? (
                        <span className="lf-chip bg-primary-soft text-primary"><span className="lf-dot bg-primary" />{demo ? t("已核验 · 待模拟确认", "Verified · pending review") : t("已提交 · 待人工核验", "Submitted · pending review")}</span>
                      ) : candidate.claim_status === "incorrect" ? (
                        <span className="text-ink-muted">{t("上次核验未通过", "Last attempt didn't match")}</span>
                      ) : (
                        <span className="text-ink-muted">{active ? t("核对实物特征后再认领", "Check details before claiming") : t("任务已结束", "Task closed")}</span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {hasMap && (
                        <button type="button" className={ghost} onClick={() => onMap(task, candidate)}>
                          <MapPin size={14} />{t("位置对比", "Compare")}
                        </button>
                      )}
                      {active && !pending && (candidate.legacy_claimable ? (
                        <Link className={secondary + " min-h-9"} to={"/claim?itemId=" + encodeURIComponent(candidate.found_id)}>
                          <ShieldCheck size={14} />{t("去历史认领", "Archive claim")}
                        </Link>
                      ) : (
                        <button
                          data-testid="finder-open-claim"
                          type="button"
                          className={(claimOpen ? secondary : primary) + " min-h-9"}
                          onClick={() => openClaim(claimOpen ? "" : candidate.found_id)}
                        >
                          <ShieldCheck size={14} />
                          {claimOpen ? t("收起", "Hide") : demo ? t("演示认领核验", "Verify (Demo)") : t("这是我的", "Claim")}
                        </button>
                      ))}
                    </div>
                  </div>

                  <AnimatePresence initial={false}>
                    {claimOpen && (
                      <m.div
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: "auto", opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={{ duration: 0.26, ease: EASE }}
                        className="overflow-hidden"
                      >
                        <form ref={claimFormRef} className="space-y-3 border-t border-primary-border bg-primary-soft/30 px-4 py-4" onSubmit={(event) => void submitClaim(event, candidate)}>
                          <label className="lf-label text-ink">
                            {candidate.claim_question || t("写一个只有物主知道的细节", "A detail only the owner would know")}
                            <input
                              ref={claimInputRef}
                              className="lf-field mt-2"
                              data-testid="finder-claim-answer"
                              placeholder={demo ? t("演示案例中挂件的图案", "The charm's pattern") : t("如：壳内贴纸、划痕位置、刻字", "e.g. sticker, scratch, engraving")}
                              value={answer}
                              onChange={(event) => setAnswer(event.target.value)}
                              maxLength={200}
                              required
                              autoComplete="off"
                            />
                          </label>
                          {feedbackForItem?.tone === "error" && (
                            <p role="alert" data-testid="finder-claim-result" className="text-xs text-danger">{feedbackForItem.text}</p>
                          )}
                          <div className="flex flex-wrap items-center gap-2">
                            <button data-testid="finder-submit-claim" type="submit" disabled={claiming || !answer.trim()} className={primary + " min-h-9"}>
                              {claiming ? <><Loader2 size={14} className="animate-spin" />{t("提交中…", "Submitting…")}</> : t("提交核验", "Submit")}
                            </button>
                            <button type="button" disabled={claiming} className={ghost} onClick={() => openClaim("")}>{t("取消", "Cancel")}</button>
                            <span className="text-[11px] text-ink-muted">{t("答案不会公开展示。", "Your answer is never shown publicly.")}</span>
                          </div>
                        </form>
                      </m.div>
                    )}
                  </AnimatePresence>
                </m.article>
              );
            })}
          </div>
        </div>

        {active && (
          <FinderComparisons key={task.id} task={task} demo={demo} />
        )}

        {active && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-5 py-3.5 md:px-6">
            <AnimatePresence mode="wait" initial={false}>
              {confirmClose ? (
                <m.div key="confirm" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.16 }} className="flex w-full flex-wrap items-center justify-between gap-3">
                  <p className="text-xs text-ink-secondary">{t("结束后不再比对新拾物，记录仍保留。", "Matching stops; the record is kept.")}</p>
                  <div className="flex gap-1.5">
                    <button type="button" disabled={busy || claiming} onClick={() => setConfirmClose(false)} className={ghost}>{t("取消", "Cancel")}</button>
                    <button type="button" data-testid="finder-confirm-close" disabled={busy || claiming} onClick={() => { setConfirmClose(false); onClose(task.id); }} className={secondary + " min-h-9 border-danger/30 text-danger hover:!text-danger"}>
                      {closing ? t("正在结束…", "Closing…") : t("确认结束任务", "Confirm close")}
                    </button>
                  </div>
                </m.div>
              ) : (
                <m.div key="idle" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.16 }} className="flex w-full items-center justify-between gap-3">
                  <span className="text-xs text-ink-muted">{t("找回了？", "Found it?")}</span>
                  <button type="button" className={ghost} data-testid="finder-close-task" disabled={busy || claiming} onClick={() => setConfirmClose(true)}>
                    {t("结束任务", "Close task")}
                  </button>
                </m.div>
              )}
            </AnimatePresence>
          </div>
        )}
      </m.section>
    </div>
  );
}

export function FinderNotices({ notices, openTask, onStartRegister, demo = false }: {
  notices: Notice[];
  openTask: (id: string) => void;
  onStartRegister?: () => void;
  demo?: boolean;
}) {
  const { t } = useI18n();
  if (notices.length === 0) {
    return (
      <div data-testid="finder-notices">
        <EmptyBlock
          title={t("暂无消息", "No notices")}
          body={demo
            ? t("在演示任务中点「模拟拾物发布」后，这里会出现提醒。", "Simulate a found report in the demo task to receive a notice.")
            : t("寻物任务出现新的候选拾物时，会在这里提醒你。", "You'll be alerted here when a search task gets a new candidate.")}
        >
          {onStartRegister && <button type="button" className={ghost} onClick={onStartRegister}>{demo ? t("回到登记", "Back to Register") : t("登记失物", "Report Lost Item")}<ArrowRight size={13} /></button>}
        </EmptyBlock>
      </div>
    );
  }
  return (
    <section className="lf-card overflow-hidden" data-testid="finder-notices">
      <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
        <span className="text-xs text-ink-muted">{t(`共 ${notices.length} 条 · 点击查看对应任务`, `${notices.length} notices · open to view task`)}</span>
      </div>
      <ul className="divide-y divide-border">
        {notices.map((notice, index) => (
          <m.li key={notice.id} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.24, delay: Math.min(index, 8) * 0.03, ease: EASE }}>
            <button type="button" className="group flex w-full items-center gap-3.5 px-5 py-4 text-left transition-colors hover:bg-canvas" onClick={() => openTask(notice.task_id)}>
              <span className="grid size-8 shrink-0 place-content-center rounded-full bg-primary-soft text-primary"><Bell size={14} /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium text-ink">{notice.message}</span>
                <span className="mt-0.5 block text-xs text-ink-muted">{formatTime(notice.created_at)}</span>
              </span>
              <span className="inline-flex shrink-0 items-center gap-0.5 text-xs font-medium text-ink-muted transition-colors group-hover:text-primary">
                {t("查看任务", "View task")}<ChevronRight size={14} className="transition-transform group-hover:translate-x-0.5" />
              </span>
            </button>
          </m.li>
        ))}
      </ul>
    </section>
  );
}
