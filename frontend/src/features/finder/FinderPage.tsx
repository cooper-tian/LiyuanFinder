import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  Check,
  CheckCircle2,
  ImagePlus,
  Loader2,
  MapPin,
  Mic,
  RotateCcw,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { useI18n } from "@/shared/i18n";
import { FinderMap } from "./FinderMap";
import { LiveFinderMap } from "./LiveFinderMap";
import { FinderNotices, FinderTasks } from "./FinderTasks";
import {
  airpodsText, formatTime, errorMessage, finder, preparePhoto, useFinderVoice,
  type Candidate, type Draft, type Extraction, type FinderConfig, type GeoPoint, type Kind, type LocationCatalog,
  type Notice, type SpatialType, type Task,
} from "./finder";
import "./finder.css";

const primary = "btn-primary inline-flex min-h-11 items-center justify-center gap-2 rounded-[10px] px-5 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-45";
const secondary = "btn-secondary inline-flex min-h-10 items-center justify-center gap-2 rounded-[10px] px-3.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50";
const ghost = "inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium text-ink-secondary transition-colors hover:bg-linen hover:text-ink disabled:opacity-50";
const noGeoPoints: GeoPoint[] = [];
const defaultCategories = ["电子产品", "证件卡类", "生活用品", "箱包钥匙", "学习用品", "其他"];
const EASE = [0.22, 1, 0.36, 1] as const;
type Panel = "register" | "map" | "tasks" | "found" | "notifications";
type ActionPhase = "idle" | "extract" | "submit" | "demo-found" | "close" | "reset";

/** 区块标题：等宽序号 + 标题 + 右侧辅助信息 */
function SectionHead({ index, title, done, aside }: { index: string; title: string; done?: boolean; aside?: ReactNode }) {
  return (
    <div className="flex items-center gap-2.5">
      <span
        className={
          "lf-index grid size-6 shrink-0 place-content-center rounded-full border transition-colors " +
          (done ? "border-primary bg-primary text-white" : "border-border-strong text-ink-secondary")
        }
        aria-hidden
      >
        {done ? <Check size={12} strokeWidth={3} /> : index}
      </span>
      <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-ink">{title}</h2>
      {aside && <div className="ml-auto text-xs text-ink-muted">{aside}</div>}
    </div>
  );
}

export function FinderPage({ demo = false }: { demo?: boolean }) {
  const { t, categoryLabel, placeLabel } = useI18n();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const kind: Kind = params.get("kind") === "found" ? "found" : "lost";
  const selectedPanel = params.get("view");
  const [text, setText] = useState("");
  const [audio, setAudio] = useState<string>();
  const [photo, setPhoto] = useState<{ url: string; name: string }>();
  const [cloud, setCloud] = useState(false);
  const [consentPrompt, setConsentPrompt] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [extraction, setExtraction] = useState<Extraction>();
  const [placeIds, setPlaceIds] = useState<string[]>([]);
  const [geoPoints, setGeoPoints] = useState<GeoPoint[]>([]);
  const [mapFailure, setMapFailure] = useState("");
  const [spatialType, setSpatialType] = useState<SpatialType>("point");
  const [mapItem, setMapItem] = useState<{ task: Task; found: Candidate }>();

  const panels = [
    { id: "register" as const, label: t("登记", "Register") },
    { id: "tasks" as const, label: t("我的寻物", "My Searches") },
    { id: "found" as const, label: t("我的拾物", "My Reports") },
    { id: "notifications" as const, label: t("站内消息", "Notices") },
  ];

  const panel: Panel = selectedPanel === "map" && mapItem ? "map"
    : panels.find(({ id }) => id === selectedPanel)?.id ?? "register";
  const [activeTask, setActiveTask] = useState("");
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<ActionPhase>("idle");
  const [preparing, setPreparing] = useState(false);
  const [error, setError] = useState("");
  const [lastFailedAction, setLastFailedAction] = useState<"extract" | null>(null);
  const [feedback, setFeedback] = useState("");
  const [draftScrollSeq, setDraftScrollSeq] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const draftRef = useRef<HTMLFormElement>(null);
  const draftHeadingRef = useRef<HTMLHeadingElement>(null);
  const mapSectionRef = useRef<HTMLElement>(null);
  const voice = useFinderVoice();

  const config = useQuery({ queryKey: ["finder-config"], queryFn: () => finder<FinderConfig>("/config"), retry: false });
  const ready = config.isSuccess && (!demo || config.data.demo_enabled);
  const locations = useQuery({ queryKey: ["finder-locations"], queryFn: () => finder<LocationCatalog>("/locations"), retry: false });
  const tasks = useQuery({
    queryKey: ["finder-tasks", demo],
    queryFn: () => finder<{ tasks: Task[] }>("/tasks?demo=" + demo),
    enabled: ready && (panel === "tasks" || demo),
    refetchInterval: panel === "tasks" ? 5000 : false,
    retry: false,
  });
  const notices = useQuery({
    queryKey: ["finder-notices", demo],
    queryFn: () => finder<{ notifications: Notice[] }>("/notifications?demo=" + demo),
    enabled: ready,
    refetchInterval: 6500,
    retry: false,
  });

  const foundRecords = useQuery({
    queryKey: ["finder-found", demo],
    queryFn: () => finder<{ records: { id: string; title: string; category: string; created_at: string }[] }>("/found?demo=" + demo),
    enabled: ready && panel === "found",
    refetchOnMount: "always",
    refetchOnWindowFocus: true,
    retry: false,
  });

  const places = locations.data?.places ?? [];
  const categories = locations.data?.categories || defaultCategories;
  const configData = config.data;
  const cloudAvailable = Boolean(configData?.vision_enabled || configData?.asr_enabled || configData?.embeddings_enabled);
  const canEdit = !busy && !preparing && !voice.active;
  const hasInput = Boolean(text.trim() || audio || photo);
  const hasLocation = geoPoints.length > 0 || placeIds.length > 0;
  const locationCount = geoPoints.length || placeIds.length;
  const timeRangeInvalid = Boolean(draft?.start && draft?.end && draft.end.slice(0, 16) < draft.start.slice(0, 16));

  function scrollToElement(element: HTMLElement | null, focusEl?: HTMLElement | null) {
    if (!element) return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    element.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
    if (focusEl) {
      window.setTimeout(() => focusEl.focus({ preventScroll: true }), reduced ? 0 : 320);
    }
  }

  function switchPanel(next: Panel, nextKind?: Kind) {
    setParams((previous) => {
      const updated = new URLSearchParams(previous);
      if (nextKind) updated.set("kind", nextKind);
      if (next === "register") updated.delete("view");
      else updated.set("view", next);
      return updated;
    });
    setError("");
    setLastFailedAction(null);
    setFeedback("");
    if (next !== "map") setMapItem(undefined);
  }

  async function run(nextPhase: ActionPhase, action: () => Promise<void>) {
    setBusy(true);
    setPhase(nextPhase);
    setError("");
    setLastFailedAction(null);
    setFeedback("");
    try {
      await action();
    } catch (caught) {
      setError(errorMessage(caught));
      if (nextPhase === "extract") setLastFailedAction("extract");
    } finally {
      setBusy(false);
      setPhase("idle");
    }
  }

  function refreshRecords() {
    void queryClient.invalidateQueries({ queryKey: ["finder-found", demo] });
    void queryClient.invalidateQueries({ queryKey: ["finder-tasks", demo] });
    void queryClient.invalidateQueries({ queryKey: ["finder-notices", demo] });
    void queryClient.invalidateQueries({ queryKey: ["finder-comparisons", demo] });
    if (!demo) void queryClient.invalidateQueries({ queryKey: ["finder-board"] });
  }

  function clearDraft() {
    setDraft(undefined);
    setExtraction(undefined);
  }

  function resetInputs() {
    setText("");
    setAudio(undefined);
    setPhoto(undefined);
    setPlaceIds([]);
    setGeoPoints([]);
    setSpatialType("point");
    setConsentPrompt(false);
    clearDraft();
  }

  useEffect(() => {
    if (!draftScrollSeq || !draft) return;
    const raf = window.requestAnimationFrame(() => {
      scrollToElement(draftRef.current, draftHeadingRef.current);
    });
    return () => window.cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftScrollSeq]);

  const previousKind = useRef(kind);
  useEffect(() => {
    if (previousKind.current === kind) return;
    previousKind.current = kind;
    setDraft(undefined);
    setExtraction(undefined);
    setError("");
    setLastFailedAction(null);
    setFeedback("");
    if (kind === "found") {
      setSpatialType("point");
      setPlaceIds((ids) => ids.slice(0, 1));
      setGeoPoints((points) => points.slice(0, 1));
    }
  }, [kind]);

  function changeKind(next: Kind) {
    if (next !== kind) setParams({ kind: next }, { replace: true });
  }

  async function selectPhoto(file: File) {
    setError("");
    setLastFailedAction(null);
    setPreparing(true);
    try {
      const url = await preparePhoto(file);
      setPhoto({ url, name: file.name });
      clearDraft();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setPreparing(false);
    }
  }

  async function extract(nextText: string, asDemo = demo, nextKind = kind) {
    let result: Extraction;
    try {
      result = await finder<Extraction>("/extract", {
        kind: nextKind, text: nextText, demo: asDemo, allow_cloud: !asDemo && cloud,
        ...(!asDemo && { image: photo?.url, audio }),
      });
    } catch (caught) {
      if (audio && !asDemo) throw new Error(t("录音提交失败：", "Voice upload failed: ") + errorMessage(caught));
      throw caught;
    }
    if (previousKind.current !== nextKind) return;
    setExtraction(result);
    const chosen = placeIds.length > 0 || geoPoints.length > 0;
    const selection = asDemo || !chosen ? result.draft.place_ids : placeIds;
    const mode = nextKind === "found" ? "point"
      : asDemo || !chosen ? result.draft.spatial_type : spatialType;
    if (asDemo) setGeoPoints([]);
    setPlaceIds(mode === "point" ? selection.slice(0, 1) : selection);
    setSpatialType(mode);
    setDraft(result.draft);
    if (result.transcript) {
      if (!nextText.trim()) setText(result.transcript);
      setAudio(undefined);
    }
    setDraftScrollSeq((count) => count + 1);
  }

  function startVoice(useCloudConsent: boolean) {
    setError("");
    setConsentPrompt(false);
    void voice.begin(useCloudConsent, (value) => {
      if (value.text) setText((previous) => [previous, value.text].filter(Boolean).join(" "));
      if (value.audio) setAudio(value.audio);
      clearDraft();
    }, setError);
  }

  function startDemo() {
    const example = configData?.demo_text || airpodsText;
    resetInputs();
    setParams({ kind: "lost" }, { replace: true });
    setCloud(false);
    setText(example);
    void run("extract", () => extract(example, true, "lost"));
  }

  function resetDemo() {
    void run("reset", async () => {
      await finder("/demo/reset", {});
      resetInputs();
      setActiveTask("");
      switchPanel("register", "lost");
      refreshRecords();
      setFeedback(t("演示数据已重置。", "Demo data reset."));
    });
  }

  function submitDraft(event: FormEvent) {
    event.preventDefault();
    if (!draft || timeRangeInvalid) return;
    void run("submit", async () => {
      const payload = {
        draft: { ...draft, place_ids: placeIds, geo_points: geoPoints, spatial_type: spatialType },
        text, image: photo?.url, demo, allow_cloud: !demo && cloud, extract_id: extraction?.extract_id,
      };
      if (kind === "lost") {
        const { task, matching_fallback, embedding_model } = await finder<{ task: Task; matching_fallback?: boolean; embedding_model?: string }>("/tasks", payload);
        setActiveTask(task.id);
        switchPanel("tasks");
        setFeedback(
          t("寻物任务已创建，新的拾物登记会自动比对。", "Search task created. New found reports will be matched automatically.") +
          (matching_fallback
            ? t(" 向量服务不可用，本次使用本地匹配。", " Embeddings unavailable; using local matching.")
            : embedding_model ? t(` 向量模型：${embedding_model}。`, ` Embedded with ${embedding_model}.`) : ""),
        );
      } else {
        const saved = await finder<{ found_id: string; notified: number; matching_fallback?: boolean; embedding_model?: string }>("/found", payload);
        switchPanel("found");
        setFeedback(
          (saved.notified > 0
            ? t(`拾物已登记，已为 ${saved.notified} 个寻物任务生成匹配提醒。`, `Found item saved. ${saved.notified} search task(s) notified.`)
            : t("拾物已登记，暂未匹配到寻物任务。", "Found item saved. No matching search task yet.")) +
          (saved.matching_fallback
            ? t(" 向量服务不可用，本次使用本地匹配。", " Embeddings unavailable; using local matching.")
            : saved.embedding_model ? t(` 向量模型：${saved.embedding_model}。`, ` Embedded with ${saved.embedding_model}.`) : ""),
        );
      }
      resetInputs();
      refreshRecords();
    });
  }

  function addDemoFound() {
    void run("demo-found", async () => {
      const saved = await finder<{ found_id: string; notified: number }>("/demo/found", {});
      refreshRecords();
      setFeedback(t(`模拟拾物已发布，生成 ${saved.notified} 条提醒。`, `Simulated found report published (${saved.notified} notice).`));
    });
  }

  function closeTask(id: string) {
    void run("close", async () => {
      await finder("/tasks/" + id + "/close", { demo });
      await tasks.refetch();
      if (!demo) void queryClient.invalidateQueries({ queryKey: ["finder-board"] });
      setFeedback(t("任务已结束，不再参与匹配。", "Task closed; matching stopped."));
    });
  }

  const map = (focused: boolean) => {
    const display = focused ? mapItem : undefined;
    const selected = display ? display.task.draft.place_ids : placeIds;
    if (!demo && configData?.amap_js_key && configData.map_centres && !mapFailure) {
      return <LiveFinderMap
        key={display?.task.id ?? "input"}
        apiKey={configData.amap_js_key}
        centres={configData.map_centres}
        points={display ? display.task.draft.geo_points ?? noGeoPoints : geoPoints}
        markers={display?.found.draft.geo_points ?? noGeoPoints}
        hints={places.filter((point) => selected.includes(point.id))}
        spatialType={display?.task.draft.spatial_type ?? spatialType}
        onChange={(points) => {
          setGeoPoints(kind === "found" ? points.slice(-1) : points);
          if (points.length) setPlaceIds([]);
        }}
        onTypeChange={setSpatialType}
        onUnavailable={setMapFailure}
        disabled={Boolean(busy || display)}
        pointOnly={kind === "found" && !display}
      />;
    }
    if (config.isLoading) return <div role="status" className="skeleton-shimmer h-72 rounded-xl border border-border" aria-label={t("正在加载地图", "Loading map")} />;
    return <>
      {!demo && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-linen px-3 py-2 text-xs text-ink-secondary">
          <span>
            <span className="font-medium text-ink">{t("离线示意图", "Offline schematic")}</span>
            <span className="mx-1.5 text-ink-muted">·</span>
            {mapFailure || t("未配置高德地图", "AMap not configured")}
          </span>
          {mapFailure && (
            <button type="button" className="font-medium text-primary hover:underline" onClick={() => setMapFailure("")}>
              {t("重新加载地图", "Retry AMap")}
            </button>
          )}
        </div>
      )}
      {locations.isError ? (
        <div role="alert" className="rounded-lg border border-danger/20 bg-danger-soft px-3 py-2.5 text-sm text-danger">
          {t("校园地点加载失败。", "Failed to load campus places.")}
          <button className="ml-2 font-medium underline" type="button" onClick={() => void locations.refetch()}>{t("重试", "Retry")}</button>
        </div>
      ) : locations.isLoading ? (
        <div role="status" className="skeleton-shimmer h-64 rounded-xl border border-border" aria-label={t("正在加载校园地点", "Loading places")} />
      ) : (
        <FinderMap
          places={places}
          selected={focused && mapItem ? mapItem.task.draft.place_ids : placeIds}
          spatialType={focused && mapItem ? mapItem.task.draft.spatial_type : spatialType}
          markers={focused ? mapItem?.found.draft.place_ids : undefined}
          onChange={(ids) => {
            setGeoPoints([]);
            setPlaceIds(kind === "found" ? ids.slice(-1) : ids);
          }}
          onTypeChange={setSpatialType}
          pointOnly={kind === "found" && !(focused && mapItem)}
          liveRoutes={!demo && configData?.amap_enabled}
          disabled={Boolean(busy || (focused && mapItem))}
        />
      )}
    </>;
  };

  if (demo && config.isSuccess && !config.data.demo_enabled) return <Navigate to="/" replace />;
  if (demo && !config.isSuccess) {
    return (
      <div role="status" className="mx-auto max-w-[1180px] p-6 text-sm text-ink-secondary">
        {config.isError ? (
          <button type="button" className="text-danger underline" onClick={() => void config.refetch()}>
            {t("演示配置加载失败，点击重试", "Failed to load demo config. Retry")}
          </button>
        ) : t("正在加载课堂演示…", "Loading demo…")}
      </div>
    );
  }

  const demoPrimaryTask = (tasks.data?.tasks ?? [])[0];
  const demoStage = !demoPrimaryTask
    ? draft ? 2 : 1
    : demoPrimaryTask.status === "closed"
      ? 6
      : demoPrimaryTask.candidates.some((c) => c.claim_status === "needs_review")
        ? 5
        : demoPrimaryTask.candidates.length > 0 ? 4 : 3;
  const demoStages = [
    t("载入案例", "Load"),
    t("创建任务", "Create"),
    t("模拟拾物", "Simulate"),
    t("查看与认领", "Claim"),
    t("结束任务", "Close"),
    t("重置", "Reset"),
  ];

  const cloudFeatures = [
    configData?.asr_enabled && t("语音", "voice"),
    configData?.vision_enabled && t("识图", "vision"),
    configData?.embeddings_enabled && t("向量匹配", "embeddings"),
  ].filter(Boolean) as string[];

  const noticeCount = notices.data?.notifications.length ?? 0;
  const micUnavailable = demo || !configData?.asr_enabled;

  const headings: Record<Panel, { title: string; sub: string }> = {
    register: {
      title: demo ? t("AirPods 课堂演示", "AirPods Demo") : t("物品登记", "Report an Item"),
      sub: demo
        ? t("载入预设案例，走完一次登记、匹配与认领。", "Walk through intake, matching and claim with a preset case.")
        : t("描述物品和地点，系统整理成档案，你确认后发布。", "Describe the item and place. Review the generated record, then publish."),
    },
    tasks: { title: t("我的寻物", "My Searches"), sub: t("新的拾物登记会自动比对。仅当前浏览器可见。", "New found reports are matched automatically. Visible in this browser only.") },
    found: { title: t("我的拾物", "My Reports"), sub: t("你在当前浏览器提交的拾物。", "Found items you submitted in this browser.") },
    notifications: { title: t("站内消息", "Notices"), sub: t("寻物任务出现新候选时提醒你。", "Alerts when a search task gets a new candidate.") },
    map: { title: t("位置对比", "Location Comparison"), sub: t("失物范围与候选拾物位置。", "Lost area vs. candidate found location.") },
  };
  const heading = headings[panel];

  return (
    <div className="mx-auto w-full max-w-[1180px] px-4 pt-6 pb-12 md:px-6 md:pt-10">
      {/* 演示模式身份条 */}
      {demo && (
        <div className="mb-6 flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-xl border border-primary-border bg-primary-soft/70 px-4 py-3">
          <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
            <span className="lf-chip bg-primary text-white">{t("课堂演示", "Demo")}</span>
            <ol className="no-scrollbar flex items-center gap-1 overflow-x-auto text-[12px]" aria-label={t("演示进度", "Demo progress")}>
              {demoStages.map((label, idx) => {
                const step = idx + 1;
                const current = step === demoStage;
                const done = step < demoStage;
                return (
                  <li key={label} className="flex shrink-0 items-center gap-1">
                    {idx > 0 && <span className={"h-px w-3 " + (done || current ? "bg-primary/50" : "bg-primary/20")} aria-hidden />}
                    <span
                      aria-current={current ? "step" : undefined}
                      className={
                        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 " +
                        (current ? "bg-white font-semibold text-primary shadow-xs" : done ? "text-primary" : "text-primary/55")
                      }
                    >
                      {done ? <Check size={11} strokeWidth={3} /> : <span className="lf-index">{step}</span>}
                      {label}
                    </span>
                  </li>
                );
              })}
            </ol>
          </div>
          <div className="flex shrink-0 gap-1.5">
            <button type="button" disabled={!canEdit} data-testid="finder-reset-demo" onClick={resetDemo} className={ghost + " text-primary hover:bg-white/70 hover:text-primary"}>
              <RotateCcw size={13} /> {phase === "reset" ? t("重置中…", "Resetting…") : t("重置演示", "Reset")}
            </button>
            <Link to="/" className={ghost + " text-primary hover:bg-white/70 hover:text-primary"}>{t("返回正式页", "Exit")}</Link>
          </div>
        </div>
      )}

      {/* 页面标题 */}
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <p className="lf-eyebrow">{demo ? t("合成数据 · 与正式记录隔离", "SYNTHETIC DATA · ISOLATED") : t("深圳大学 · 粤海 / 丽湖校区", "SHENZHEN UNIVERSITY · YUEHAI / LIHU")}</p>
          <h1 className="mt-2 text-[26px] font-semibold leading-tight tracking-[-0.025em] text-ink md:text-[32px]">{heading.title}</h1>
          <p className="mt-1.5 max-w-xl text-sm leading-6 text-ink-secondary">{heading.sub}</p>
        </div>
        {demo && panel === "register" && (
          <button type="button" data-testid="finder-start-demo" disabled={!canEdit} className={draft ? secondary : primary} onClick={startDemo}>
            <Sparkles size={15} />
            {draft ? t("重新载入案例", "Reload Case") : t("载入 AirPods 案例", "Load AirPods Case")}
          </button>
        )}
      </header>

      {/* 页内视图：下划线标签，轻量 */}
      <nav aria-label={t("寻物视图", "Finder views")} className="no-scrollbar mt-6 flex gap-6 overflow-x-auto border-b border-border">
        {panels.map(({ id, label }) => {
          const current = panel === id || (panel === "map" && id === "tasks");
          return (
            <button
              key={id}
              data-testid={"finder-tab-" + id}
              type="button"
              aria-current={current ? "page" : undefined}
              disabled={!canEdit}
              onClick={() => switchPanel(id)}
              className={
                "relative flex shrink-0 items-center gap-1.5 pb-3 text-sm transition-colors disabled:opacity-60 " +
                (current ? "font-semibold text-ink" : "text-ink-secondary hover:text-ink")
              }
            >
              {label}
              {id === "notifications" && noticeCount > 0 && (
                <span
                  aria-label={t(`${noticeCount} 条消息`, `${noticeCount} notices`)}
                  className="min-w-[18px] rounded-full bg-primary px-1.5 py-px text-center text-[10px] font-semibold leading-4 text-white tabular-nums"
                >
                  {noticeCount}
                </span>
              )}
              {current && (
                <m.span
                  layoutId={demo ? "finder-tab-demo" : "finder-tab"}
                  transition={{ type: "spring", stiffness: 520, damping: 40 }}
                  className="absolute inset-x-0 -bottom-px h-[2px] rounded-full bg-primary"
                />
              )}
            </button>
          );
        })}
      </nav>

      {config.isError && (
        <div role="alert" className="mt-5 flex flex-wrap items-center gap-2 rounded-xl border border-danger/20 bg-danger-soft px-4 py-3 text-sm text-danger">
          <AlertTriangle size={15} />
          <span>{t("服务配置加载失败。", "Failed to load configuration.")}</span>
          <button type="button" className="font-medium underline" onClick={() => void config.refetch()}>{t("重试", "Retry")}</button>
        </div>
      )}

      {/* 全局反馈：靠近内容顶部，进入/退出有过渡 */}
      <AnimatePresence initial={false}>
        {(feedback || (error && panel !== "register")) && (
          <m.div
            key={feedback ? "fb" : "err"}
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.22, ease: EASE }}
            role={feedback ? "status" : "alert"}
            className={
              "mt-5 flex items-start gap-2.5 rounded-xl border px-4 py-3 text-sm " +
              (feedback ? "border-success/20 bg-success-soft text-success" : "border-danger/20 bg-danger-soft text-danger")
            }
          >
            {feedback ? <CheckCircle2 size={16} className="mt-0.5 shrink-0" /> : <AlertTriangle size={16} className="mt-0.5 shrink-0" />}
            <span className="flex-1">{feedback || error}</span>
            <button type="button" aria-label={t("关闭提示", "Dismiss")} onClick={() => { setFeedback(""); setError(""); }} className="-mr-1 grid size-6 place-content-center rounded-md opacity-60 hover:opacity-100">
              <X size={14} />
            </button>
          </m.div>
        )}
      </AnimatePresence>

      <div className="mt-6">
        {panel === "register" && (
          <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.08fr)]">
            {/* 01 · 线索输入 */}
            <section className="lf-card p-5 md:p-6" aria-labelledby="finder-step-clues">
              <div
                role="radiogroup"
                aria-label={t("登记类型", "Report type")}
                className="grid grid-cols-2 gap-1 rounded-xl bg-linen p-1"
              >
                {([
                  { id: "lost" as const, title: t("我丢了东西", "I lost something"), sub: t("发布寻物任务", "Start a search") },
                  { id: "found" as const, title: t("我捡到东西", "I found something"), sub: t("登记拾物", "Report found item") },
                ]).map((option) => {
                  const active = kind === option.id;
                  return (
                    <button
                      key={option.id}
                      type="button"
                      role="radio"
                      aria-checked={active}
                      aria-pressed={active}
                      disabled={!canEdit}
                      onClick={() => changeKind(option.id)}
                      className="relative isolate min-h-[52px] rounded-[10px] px-3 py-2 text-left transition-colors disabled:opacity-60"
                    >
                      {active && (
                        <m.span
                          layoutId={demo ? "kind-pill-demo" : "kind-pill"}
                          transition={{ type: "spring", stiffness: 480, damping: 38 }}
                          className="absolute inset-0 -z-10 rounded-[10px] bg-white shadow-[0_1px_2px_rgba(24,24,27,.06),0_2px_8px_rgba(24,24,27,.04)]"
                        />
                      )}
                      <span className={"block text-sm font-semibold leading-5 " + (active ? "text-primary" : "text-ink-secondary")}>{option.title}</span>
                      <span className={"block text-[11px] leading-4 " + (active ? "text-ink-secondary" : "text-ink-muted")}>{option.sub}</span>
                    </button>
                  );
                })}
              </div>

              <div className="mt-6">
                <div id="finder-step-clues">
                  <SectionHead
                    index="01"
                    title={kind === "lost" ? t("物品与经过", "Item & what happened") : t("物品与拾取地点", "Item & where you found it")}
                    done={hasInput || Boolean(draft)}
                  />
                </div>

                {/* 多模态输入框：文字为主，语音/照片作为附件 */}
                <div className={"search-halo mt-3 overflow-hidden rounded-xl border bg-white " + (voice.active ? "border-primary" : "border-border")}>
                  <textarea
                    className="block min-h-[128px] w-full resize-none bg-transparent px-4 pt-3.5 pb-2 text-[15px] leading-7 text-ink placeholder:text-[#A1A1AA] focus-visible:outline-none disabled:opacity-70"
                    data-testid="finder-input-text"
                    aria-label={kind === "lost" ? t("描述丢失的物品和经过", "Describe the lost item") : t("描述拾到的物品和地点", "Describe the found item")}
                    placeholder={kind === "lost"
                      ? t("请描述物品特征、遗失时间和可能经过的地点。", "Describe the item, when you lost it and where you went.")
                      : t("请描述捡到的物品，以及拾取时间和地点。", "Describe the item and when and where you found it.")}
                    value={text}
                    maxLength={1200}
                    disabled={busy || voice.active}
                    onChange={(event) => { setText(event.target.value); clearDraft(); }}
                  />

                  <AnimatePresence initial={false}>
                    {(photo || audio || voice.active) && (
                      <m.div
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={{ duration: 0.22, ease: EASE }}
                        className="overflow-hidden"
                      >
                        <div className="flex flex-wrap gap-2 px-3 pb-3">
                          {voice.active && (
                            <div role="status" className="flex items-center gap-2.5 rounded-lg bg-primary-soft px-3 py-2 text-xs font-medium text-primary">
                              <span className="lf-eq flex items-center gap-[3px]" aria-hidden><span /><span /><span /><span /></span>
                              {t("正在录音，最长 15 秒", "Recording, up to 15 s")}
                            </div>
                          )}
                          {audio && (
                            <div className="flex min-w-0 items-center gap-2 rounded-lg border border-border bg-canvas py-1 pr-1 pl-3 text-xs text-ink-secondary">
                              <Mic size={13} className="shrink-0 text-primary" />
                              <span className="font-medium text-ink">{t("录音待转写", "Voice note")}</span>
                              <audio src={audio} controls className="h-7 max-w-[180px]" />
                              <button type="button" aria-label={t("移除录音", "Remove voice note")} onClick={() => { setAudio(undefined); clearDraft(); }} className="grid size-7 place-content-center rounded-md text-ink-muted hover:bg-linen hover:text-ink">
                                <X size={14} />
                              </button>
                            </div>
                          )}
                          {photo && (
                            <div className="flex min-w-0 max-w-full items-center gap-2.5 rounded-lg border border-border bg-canvas py-1 pr-1 pl-1">
                              <img src={photo.url} alt={t("物品照片预览", "Photo preview")} className="size-10 shrink-0 rounded-md object-cover" />
                              <div className="min-w-0">
                                <p className="max-w-[180px] truncate text-xs font-medium text-ink">{photo.name}</p>
                                <p className="text-[11px] text-ink-muted">
                                  {cloud && configData?.vision_enabled ? t("将用于识图", "Will be analysed") : t("已压缩，去除位置信息", "Compressed, EXIF removed")}
                                </p>
                              </div>
                              <button type="button" aria-label={t("移除照片", "Remove photo")} onClick={() => { setPhoto(undefined); clearDraft(); }} className="grid size-7 shrink-0 place-content-center rounded-md text-ink-muted hover:bg-linen hover:text-ink">
                                <X size={14} />
                              </button>
                            </div>
                          )}
                        </div>
                      </m.div>
                    )}
                  </AnimatePresence>

                  <div className="flex items-center justify-between gap-2 border-t border-border/70 bg-canvas/50 px-2 py-1.5">
                    <div className="flex items-center gap-0.5">
                      <button
                        type="button"
                        disabled={busy || micUnavailable}
                        title={micUnavailable ? t("语音需开启云端转写", "Voice requires cloud transcription") : undefined}
                        aria-label={voice.active ? t("停止录音", "Stop recording") : t("语音输入", "Voice input")}
                        className={
                          "inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 " +
                          (voice.active ? "bg-primary text-white" : "text-ink-secondary hover:bg-white hover:text-ink")
                        }
                        onClick={() => {
                          setError("");
                          if (!voice.active && (!cloud || !configData?.asr_enabled)) {
                            setConsentPrompt(true);
                            return;
                          }
                          startVoice(Boolean(cloud && configData?.asr_enabled));
                        }}
                      >
                        {voice.active ? <Square size={12} fill="currentColor" /> : <Mic size={14} />}
                        <span>{voice.active ? t("停止", "Stop") : t("语音", "Voice")}</span>
                      </button>
                      <input
                        ref={input}
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        aria-label={t("上传物品照片", "Upload item photo")}
                        className="sr-only"
                        tabIndex={-1}
                        disabled={busy || preparing || demo}
                        onChange={(event) => {
                          const file = event.target.files?.[0];
                          if (file) void selectPhoto(file);
                          event.target.value = "";
                        }}
                      />
                      <button
                        type="button"
                        disabled={busy || preparing || demo}
                        className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-white hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                        onClick={() => input.current?.click()}
                      >
                        {preparing ? <Loader2 size={14} className="animate-spin" /> : <ImagePlus size={14} />}
                        <span>{preparing ? t("处理中", "Processing") : photo ? t("换照片", "Replace") : t("照片", "Photo")}</span>
                      </button>
                    </div>
                    <span className="pr-2 text-[11px] text-ink-muted tabular-nums">{text.length} / 1200</span>
                  </div>
                </div>

                {micUnavailable && !demo && (
                  <p className="mt-2 text-[11px] text-ink-muted">{t("云端转写未开启，语音暂不可用；文字与照片照常使用。", "Cloud transcription is off; text and photos still work.")}</p>
                )}

                {cloudAvailable && !demo && (
                  <div className={"mt-3 rounded-lg px-3 py-2.5 transition-colors " + (consentPrompt && !cloud ? "bg-primary-soft ring-1 ring-primary-border" : "bg-canvas")}>
                    <label className="flex cursor-pointer items-start gap-2.5 text-xs leading-5 text-ink-secondary">
                      <input
                        type="checkbox"
                        disabled={!canEdit}
                        checked={cloud}
                        className="mt-0.5 size-4 accent-primary"
                        onChange={(event) => {
                          setCloud(event.target.checked);
                          setConsentPrompt(false);
                          if (!event.target.checked) { setAudio(undefined); clearDraft(); }
                        }}
                      />
                      <span>
                        <span className="font-medium text-ink">{t("本次允许百炼云端处理", "Allow Bailian cloud processing")}</span>
                        {cloudFeatures.length > 0 && <span className="text-ink-muted">（{cloudFeatures.join(" · ")}）</span>}
                        <span className="block text-ink-muted">{t("请勿包含姓名、学号、证件号。不勾选也能用本地规则整理。", "Avoid names and ID numbers. Local rules work without it.")}</span>
                      </span>
                    </label>
                    {consentPrompt && !cloud && (
                      <div className="mt-2 flex flex-wrap items-center gap-2 pl-6.5 text-xs text-primary">
                        <span>{t("语音转写需要先授权。", "Voice needs consent first.")}</span>
                        <button type="button" className="rounded-md bg-primary px-2.5 py-1 text-[11px] font-semibold text-white" onClick={() => { setCloud(true); setConsentPrompt(false); startVoice(true); }}>
                          {t("授权并录音", "Allow & record")}
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {error && panel === "register" && (
                  <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-danger/20 bg-danger-soft px-3 py-2.5 text-xs text-danger">
                    <span className="flex items-start gap-2"><AlertTriangle size={14} className="mt-0.5 shrink-0" />{error}</span>
                    {lastFailedAction === "extract" && hasInput && canEdit && (
                      <button type="button" className="font-semibold underline" onClick={() => void run("extract", () => extract(text))}>{t("重试", "Retry")}</button>
                    )}
                  </div>
                )}

                <div className="mt-5 flex flex-col-reverse items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <p className="text-xs text-ink-muted">
                    {draft
                      ? t("档案已生成，修改线索后可重新整理。", "Record generated. Edit clues to regenerate.")
                      : t("生成的是草稿，发布前可逐项修改。", "You can edit every field before publishing.")}
                  </p>
                  <button
                    data-testid="finder-extract"
                    type="button"
                    disabled={!canEdit || !hasInput}
                    className={draft ? secondary + " min-h-11" : primary}
                    onClick={() => void run("extract", () => extract(text))}
                  >
                    {phase === "extract" ? (
                      <><Loader2 size={15} className="animate-spin" />{audio ? t("上传并转写中…", "Transcribing…") : t("正在整理…", "Generating…")}</>
                    ) : (
                      <>{audio ? t("转写并整理", "Transcribe & Generate") : draft ? t("重新整理", "Regenerate") : t("整理成档案", "Generate Record")}<ArrowRight size={15} /></>
                    )}
                  </button>
                </div>
              </div>
            </section>

            {/* 02 · 地点 */}
            <section ref={mapSectionRef} className="lf-card scroll-mt-20 p-5 md:p-6" aria-labelledby="finder-step-place">
              <div id="finder-step-place">
                <SectionHead
                  index="02"
                  title={kind === "lost" ? t("可能遗失的地点", "Where it may be") : t("拾取地点", "Where you found it")}
                  done={hasLocation}
                  aside={hasLocation
                    ? <span className="font-medium text-primary">{t(`已选 ${locationCount} 处`, `${locationCount} selected`)}</span>
                    : <span>{t("可选 · 有助于匹配", "Optional")}</span>}
                />
              </div>
              <div className="mt-4">{map(false)}</div>
            </section>

            {/* 03 · 档案核对 */}
            <AnimatePresence>
              {draft && (
                <m.form
                  key="draft"
                  ref={draftRef}
                  id="finder-draft"
                  data-testid="finder-draft"
                  onSubmit={submitDraft}
                  initial={{ opacity: 0, y: 14 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: 8 }}
                  transition={{ duration: 0.32, ease: EASE }}
                  className="lf-card scroll-mt-20 overflow-hidden lg:col-span-2"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-4 md:px-6">
                    <div className="min-w-0 space-y-1.5">
                      <div className="flex items-center gap-2.5">
                        <span className="lf-index grid size-6 shrink-0 place-content-center rounded-full border border-primary text-primary">03</span>
                        <h2 ref={draftHeadingRef} tabIndex={-1} className="text-[15px] font-semibold tracking-[-0.01em] text-ink outline-none">
                          {t("核对档案", "Review record")}
                        </h2>
                        <span className="lf-chip bg-linen text-ink-secondary"><span className="lf-dot bg-[#D4A017]" />{t("草稿 · 未发布", "Draft")}</span>
                      </div>
                      {extraction && (
                        <p className="pl-[34px] text-xs text-ink-muted">
                          {t("整理来源：", "Source: ")}<span className="text-ink-secondary">{extraction.source}</span>
                          {extraction.audio_status === "success" && <span data-testid="asr-success" className="ml-2 text-success">· {t("语音已转写", "Voice transcribed")}</span>}
                          {extraction.vision_status === "success" && <span data-testid="vlm-success" className="ml-2 text-success">· {configData?.vision_model} {t("已分析", "analysed")}</span>}
                        </p>
                      )}
                    </div>
                    <button type="button" disabled={!canEdit} onClick={clearDraft} className={ghost}>
                      {t("放弃草稿", "Discard")}
                    </button>
                  </div>

                  {extraction && (extraction.audio_status === "failed" || extraction.audio_status === "disabled" || extraction.vision_status === "fallback" || extraction.notes.length > 0) && (
                    <div className="space-y-1 border-b border-border bg-canvas/70 px-5 py-3 text-xs leading-5 text-ink-secondary md:px-6">
                      {extraction.audio_status === "failed" && <p className="text-danger">{t("录音已上传，但没有拿到转写结果。可重试或直接补充文字。", "Audio uploaded but transcription failed. Retry or type the details.")}</p>}
                      {extraction.audio_status === "disabled" && <p className="text-danger">{t("录音未送去转写（需授权云端处理），请用文字补充。", "Audio was not transcribed (cloud consent required).")}</p>}
                      {extraction.vision_status === "fallback" && <p className="text-primary">{t("云端整理未成功，已改用本地规则，请重点核对字段。", "Cloud analysis failed; local rules were used.")}</p>}
                      {extraction.notes.map((note, index) => <p key={index}>{note}</p>)}
                    </div>
                  )}

                  <div className="grid gap-x-5 gap-y-4 px-5 py-5 sm:grid-cols-2 md:px-6 lg:grid-cols-4">
                    <label className="lf-label">
                      {t("物品名称", "Item")} <span className="text-primary">*</span>
                      <input className="lf-field mt-1.5" value={draft.title} maxLength={100} required onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
                    </label>
                    <label className="lf-label">
                      {t("类别", "Category")} <span className="text-primary">*</span>
                      <select className="lf-field mt-1.5" value={draft.category} required onChange={(event) => setDraft({ ...draft, category: event.target.value })}>
                        <option value="">{t("请选择", "Select")}</option>
                        {[...new Set([...categories, draft.category])].filter(Boolean).map((item) => (
                          <option key={item} value={item}>{categoryLabel(item)}</option>
                        ))}
                      </select>
                    </label>
                    <label className="lf-label">
                      {t("颜色", "Color")}
                      <input className="lf-field mt-1.5" value={draft.color} maxLength={40} onChange={(event) => setDraft({ ...draft, color: event.target.value })} />
                    </label>
                    <label className="lf-label">
                      {t("品牌", "Brand")}
                      <input className="lf-field mt-1.5" value={draft.brand} maxLength={60} onChange={(event) => setDraft({ ...draft, brand: event.target.value })} />
                    </label>
                    <label className="lf-label sm:col-span-2">
                      {t("外观特征", "Distinguishing features")}
                      <textarea className="lf-field mt-1.5 min-h-[76px] resize-y" value={draft.description} maxLength={1000} onChange={(event) => setDraft({ ...draft, description: event.target.value })} />
                    </label>
                    <label className="lf-label">
                      {kind === "lost" ? t("最后见到", "Last seen") : t("拾取时间", "Found at")}
                      <input type="datetime-local" className="lf-field mt-1.5" value={draft.start.slice(0, 16)} onChange={(event) => setDraft({ ...draft, start: event.target.value })} />
                    </label>
                    <label className="lf-label">
                      {kind === "lost" ? t("发现丢失", "Noticed missing") : t("最晚可能时间", "Latest possible")}
                      <input type="datetime-local" className={"lf-field mt-1.5 " + (timeRangeInvalid ? "!border-danger" : "")} min={draft.start.slice(0, 16)} value={draft.end.slice(0, 16)} onChange={(event) => setDraft({ ...draft, end: event.target.value })} />
                      {timeRangeInvalid && <span role="alert" className="mt-1 block text-[11px] font-normal text-danger">{t("不能早于开始时间", "Must be after start time")}</span>}
                    </label>
                  </div>

                  {!demo && (
                    <p className="px-5 pb-3 text-xs text-ink-secondary md:px-6">
                      {t("广场会显示物品名称、类别、校区和登记时间。请勿在名称里填写联系方式或核验暗记。", "The board shows the item name, category, campus and report time. Keep contact details and ownership clues out of the name.")}
                    </p>
                  )}
                  <div className="flex flex-col gap-4 border-t border-border bg-canvas/60 px-5 py-4 md:flex-row md:items-center md:justify-between md:px-6">
                    <div className="flex min-w-0 items-start gap-2 text-xs text-ink-secondary">
                      <MapPin size={14} className="mt-0.5 shrink-0 text-primary" />
                      <div className="min-w-0">
                        {geoPoints.length > 0 ? (
                          <span><span className="font-medium text-ink">{geoPoints.map((point) => point.name).join(" → ")}</span><span className="ml-1.5 text-ink-muted">{t("高德 · GCJ-02", "AMap · GCJ-02")}</span></span>
                        ) : placeIds.length > 0 ? (
                          <span><span className="font-medium text-ink">{placeIds.map((id) => placeLabel(places.find((place) => place.id === id)?.name ?? id)).join(" → ")}</span><span className="ml-1.5 text-ink-muted">{t("校园示意图", "Schematic")}</span></span>
                        ) : (
                          <span>{t("未选地点，也可以直接发布。", "No location selected. You can still publish.")}</span>
                        )}
                        <button type="button" onClick={() => scrollToElement(mapSectionRef.current)} className="ml-2 inline-flex items-center gap-0.5 font-medium text-primary hover:underline">
                          {hasLocation ? t("调整", "Edit") : t("去选点", "Pick")}<ArrowDown size={11} className="rotate-180" />
                        </button>
                      </div>
                    </div>
                    <button
                      data-testid="finder-confirm-draft"
                      type="submit"
                      className={primary + " shrink-0"}
                      disabled={!canEdit || !draft.title.trim() || !draft.category || timeRangeInvalid}
                    >
                      {phase === "submit" ? (
                        <><Loader2 size={15} className="animate-spin" />{t("正在发布…", "Publishing…")}</>
                      ) : kind === "lost" ? t("确认并创建寻物任务", "Publish Search Task") : t("确认并登记拾物", "Publish Found Item")}
                    </button>
                  </div>
                </m.form>
              )}
            </AnimatePresence>
          </div>
        )}

        {panel === "map" && (
          <section className="lf-card mx-auto max-w-[860px] p-5 md:p-6">
            <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
              {mapItem && (
                <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs">
                  <dt className="flex items-center gap-1.5 text-ink-muted"><span className="lf-dot bg-primary" />{t("失物", "Lost")}</dt>
                  <dt className="flex items-center gap-1.5 text-ink-muted"><span className="lf-dot bg-[#256051]" />{t("候选拾物", "Candidate")}</dt>
                  <dd className="font-medium text-ink">{mapItem.task.draft.title}</dd>
                  <dd className="font-medium text-ink">{mapItem.found.draft.title}</dd>
                </dl>
              )}
              <button type="button" className={secondary} onClick={() => switchPanel(mapItem ? "tasks" : "register")}>
                {mapItem ? t("返回任务", "Back to task") : t("返回登记", "Back")}
              </button>
            </div>
            {map(true)}
          </section>
        )}

        {panel === "tasks" && (
          tasks.isError ? (
            <div role="alert" className="flex items-center gap-2 rounded-xl border border-danger/20 bg-danger-soft px-4 py-3.5 text-sm text-danger">
              <AlertTriangle size={15} />{t("寻物任务加载失败。", "Failed to load tasks.")}
              <button className="font-medium underline" type="button" onClick={() => void tasks.refetch()}>{t("重试", "Retry")}</button>
            </div>
          ) : tasks.isLoading ? (
            <div role="status" aria-label={t("正在加载", "Loading")} className="grid gap-5 lg:grid-cols-[minmax(240px,.62fr)_minmax(0,1.65fr)]">
              <div className="skeleton-shimmer h-48 rounded-2xl border border-border" />
              <div className="skeleton-shimmer h-80 rounded-2xl border border-border" />
            </div>
          ) : (
            <FinderTasks
              tasks={tasks.data?.tasks ?? []}
              activeId={activeTask}
              notices={notices.data?.notifications ?? []}
              onSelect={setActiveTask}
              places={places}
              busy={busy}
              closing={phase === "close"}
              publishing={phase === "demo-found"}
              demo={demo}
              onMap={(task, found) => { switchPanel("map"); setMapItem({ task, found }); }}
              onNotice={() => switchPanel("notifications")}
              onClose={closeTask}
              onDemoFound={addDemoFound}
              onStartRegister={() => switchPanel("register", "lost")}
            />
          )
        )}

        {panel === "notifications" && (
          notices.isError ? (
            <div role="alert" className="flex items-center gap-2 rounded-xl border border-danger/20 bg-danger-soft px-4 py-3.5 text-sm text-danger">
              <AlertTriangle size={15} />{t("消息加载失败。", "Failed to load notices.")}
              <button className="font-medium underline" type="button" onClick={() => void notices.refetch()}>{t("重试", "Retry")}</button>
            </div>
          ) : notices.isLoading ? (
            <div role="status" aria-label={t("正在加载", "Loading")} className="skeleton-shimmer h-40 rounded-2xl border border-border" />
          ) : (
            <FinderNotices
              notices={notices.data?.notifications ?? []}
              demo={demo}
              openTask={(id) => { setActiveTask(id); switchPanel("tasks"); }}
              onStartRegister={() => switchPanel("register", "lost")}
            />
          )
        )}

        {panel === "found" && (
          foundRecords.isError ? (
            <div role="alert" className="flex items-center gap-2 rounded-xl border border-danger/20 bg-danger-soft px-4 py-3.5 text-sm text-danger">
              <AlertTriangle size={15} />{t("拾物记录加载失败。", "Failed to load reports.")}
              <button type="button" className="font-medium underline" onClick={() => void foundRecords.refetch()}>{t("重试", "Retry")}</button>
            </div>
          ) : !foundRecords.data ? (
            <div role="status" aria-label={t("正在加载", "Loading")} className="skeleton-shimmer h-40 rounded-2xl border border-border" />
          ) : foundRecords.data.records.length === 0 ? (
            <div className="lf-card px-6 py-14 text-center">
              <h3 className="text-base font-semibold text-ink">{t("还没有拾物登记", "No found reports yet")}</h3>
              <p className="mx-auto mt-2 max-w-sm text-sm leading-6 text-ink-secondary">
                {t("提交后会出现在这里，刷新也能查到。更换浏览器或清除 Cookie 后看不到原记录。", "Submitted items appear here and survive refresh. Records don't follow you across browsers.")}
              </p>
              <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
                <button type="button" className={primary} onClick={() => switchPanel("register", "found")}>{t("登记拾物", "Report Found Item")}</button>
              </div>
            </div>
          ) : (
            <section className="lf-card overflow-hidden">
              <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
                <span className="text-xs text-ink-muted">{t(`共 ${foundRecords.data.records.length} 条`, `${foundRecords.data.records.length} records`)}</span>
                <button type="button" className={ghost} onClick={() => switchPanel("register", "found")}>{t("登记新拾物", "New report")}<ArrowRight size={13} /></button>
              </div>
              <ul className="divide-y divide-border">
                {foundRecords.data.records.map((record, index) => (
                  <m.li
                    key={record.id}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.24, delay: Math.min(index, 8) * 0.03, ease: EASE }}
                    className="flex items-center justify-between gap-4 px-5 py-4"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-ink">{record.title}</p>
                      <p className="mt-1 text-xs text-ink-muted">
                        {categoryLabel(record.category)}<span className="mx-1.5">·</span>{formatTime(record.created_at)}
                      </p>
                    </div>
                    <span className="lf-chip shrink-0 bg-success-soft text-success"><span className="lf-dot bg-success" />{t("已登记", "Published")}</span>
                  </m.li>
                ))}
              </ul>
            </section>
          )
        )}
      </div>
    </div>
  );
}
