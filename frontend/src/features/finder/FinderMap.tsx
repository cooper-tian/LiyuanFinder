import { useEffect, useState } from "react";
import { Loader2, MapPin, Minus, Plus, Route, ScanLine, Search, X } from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useI18n } from "@/shared/i18n";
import { errorMessage, finder, type Place, type SpatialType } from "./finder";

interface MapProps {
  places: Place[];
  selected: string[];
  spatialType: SpatialType;
  onChange: (ids: string[]) => void;
  onTypeChange: (type: SpatialType) => void;
  markers?: string[];
  liveRoutes?: boolean;
  disabled?: boolean;
  pointOnly?: boolean;
}

interface RouteResult {
  source: string;
  distance_m: number | null;
  estimated: boolean;
  path: string[];
}

const EASE = [0.22, 1, 0.36, 1] as const;

export function FinderMap({
  places, selected, spatialType, onChange, onTypeChange, markers = [], liveRoutes, disabled, pointOnly,
}: MapProps) {
  const { locale, t, campusLabel, placeLabel } = useI18n();
  const campuses = [...new Set(places.map((place) => place.campus))];
  const [campus, setCampus] = useState("");
  const [zoom, setZoom] = useState(1);
  const [search, setSearch] = useState("");
  const [route, setRoute] = useState<RouteResult | null>(null);
  const [routeError, setRouteError] = useState("");
  const [routing, setRouting] = useState(false);
  const firstSelectedCampus = places.find((place) => place.id === selected[0])?.campus;
  const shownCampus = campus || firstSelectedCampus || campuses[0];
  const nodes = places.filter((place) => place.campus === shownCampus);
  const active = selected.flatMap((id) => nodes.find((node) => node.id === id) || []);
  const locationSearch = search.trim().toLowerCase();
  const searchResults = locationSearch ? nodes.filter((node) =>
    [node.name, ...node.aliases].some((value) => value.toLowerCase().includes(locationSearch)),
  ).slice(0, 6) : [];
  const [start, end] = [active[0]?.id, active.at(-1)?.id];

  const shortCampus = (name: string) => {
    if (locale === "en") return campusLabel(name).replace(/\s*Campus$/, "");
    return name.replace(/校区$/, "");
  };

  const spatialOptions = [
    { value: "point" as const, label: t("单点", "Point"), Icon: MapPin },
    { value: "area" as const, label: t("区域", "Area"), Icon: ScanLine },
    { value: "route" as const, label: t("路线", "Route"), Icon: Route },
  ];

  const modeHint = disabled
    ? t("只读示意对比，可缩放查看。", "Read-only schematic comparison.")
    : pointOnly || spatialType === "point"
      ? t("点击示意图地标或搜索选 1 个地点。", "Click a landmark or search to pick 1 place.")
      : spatialType === "area"
        ? t("点选多个可能地点形成大致范围。", "Pick multiple places to form a search area.")
        : t("按经过顺序点选多个地点形成路线。", "Pick places in order along your route.");

  useEffect(() => {
    setCampus("");
  }, [firstSelectedCampus]);

  useEffect(() => {
    setRoute(null);
    setRouteError("");
  }, [start, end, liveRoutes]);

  async function queryRoute() {
    if (!start || !end || start === end) return;
    setRouting(true);
    setRouteError("");
    try {
      const params = new URLSearchParams({ from_id: start, to_id: end, live: String(Boolean(liveRoutes)) });
      setRoute(await finder<RouteResult>("/route?" + params.toString()));
    } catch (error) {
      setRouteError(errorMessage(error));
    } finally {
      setRouting(false);
    }
  }

  function select(node: Place) {
    if (disabled || routing) return;
    setSearch("");
    if (selected.includes(node.id)) {
      onChange(selected.filter((id) => id !== node.id));
    } else if (spatialType === "point" || (firstSelectedCampus && node.campus !== firstSelectedCampus)) {
      onChange([node.id]);
    } else if (selected.length < 8) {
      onChange([...selected, node.id]);
    }
  }

  const bounds = active.length ? {
    left: Math.max(1, Math.min(...active.map((place) => place.x)) - 9),
    right: Math.min(99, Math.max(...active.map((place) => place.x)) + 9),
    top: Math.max(1, Math.min(...active.map((place) => place.y)) - 12),
    bottom: Math.min(99, Math.max(...active.map((place) => place.y)) + 12),
  } : null;

  const visibleOptions = spatialOptions.filter(({ value }) => !pointOnly || value === "point");

  return (
    <section aria-label={t("校园示意图", "Campus Schematic Map")} data-testid="finder-map" className="min-w-0 space-y-3">
      {/* 校区 + 模式分段 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="radiogroup"
            aria-label={t("选择校区", "Select campus")}
            className="inline-flex h-9 items-center rounded-[10px] bg-linen p-0.5"
          >
            {campuses.map((name) => {
              const isCurrent = shownCampus === name;
              return (
                <button
                  key={name}
                  type="button"
                  role="radio"
                  aria-checked={isCurrent}
                  disabled={disabled}
                  onClick={() => { setCampus(name); setSearch(""); setZoom(1); }}
                  className={
                    "inline-flex h-8 items-center rounded-lg px-2.5 text-xs font-medium transition-all disabled:opacity-60 " +
                    (isCurrent
                      ? "bg-white text-ink shadow-[0_1px_2px_rgba(24,24,27,.06)]"
                      : "text-ink-secondary hover:text-ink")
                  }
                >
                  {shortCampus(name)}
                </button>
              );
            })}
          </div>

          <div
            role="group"
            aria-label={t("位置标注模式", "Selection mode")}
            className="inline-flex h-9 items-center rounded-[10px] bg-linen p-0.5"
          >
            {visibleOptions.map(({ value, label, Icon }) => {
              const isSelectedMode = spatialType === value;
              return (
                <button
                  key={value}
                  type="button"
                  disabled={disabled || routing}
                  aria-pressed={isSelectedMode}
                  onClick={() => { onTypeChange(value); if (value === "point") onChange(selected.slice(0, 1)); }}
                  className={
                    "inline-flex h-8 items-center justify-center gap-1 rounded-lg px-2.5 text-xs font-medium transition-all disabled:opacity-50 " +
                    (isSelectedMode
                      ? "bg-white text-primary shadow-[0_1px_2px_rgba(24,24,27,.06)]"
                      : "text-ink-secondary hover:text-ink")
                  }
                >
                  <Icon size={13} />
                  <span>{label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {!disabled && active.length > 0 && (
          <button
            type="button"
            disabled={routing}
            onClick={() => onChange([])}
            className="inline-flex h-8 items-center rounded-lg px-2 text-xs font-medium text-ink-muted transition-colors hover:bg-linen hover:text-ink disabled:opacity-50"
          >
            {t("清空", "Clear")}
          </button>
        )}
      </div>

      {/* 地标搜索 */}
      {!disabled && (
        <div className="relative">
          <div className="search-halo flex items-center rounded-[10px] border border-border bg-white pr-1">
            <Search size={14} className="ml-3 shrink-0 text-ink-muted" aria-hidden />
            <input
              className="h-9 min-w-0 flex-1 bg-transparent px-2.5 text-xs text-ink placeholder:text-[#A1A1AA] focus-visible:outline-none"
              aria-label={t("搜索校园地点", "Search campus landmarks")}
              placeholder={t("搜索楼名或别名（如北图、凯风、宿舍）", "Search building or alias")}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {search && (
              <button
                type="button"
                aria-label={t("清空搜索", "Clear search")}
                onClick={() => setSearch("")}
                className="grid size-7 place-content-center rounded-md text-ink-muted hover:text-ink"
              >
                <X size={13} />
              </button>
            )}
          </div>
          <AnimatePresence>
            {locationSearch && (
              <m.div
                initial={{ opacity: 0, y: -4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16, ease: EASE }}
                className="surface-elevated absolute inset-x-0 top-11 z-30 rounded-xl border border-border bg-white p-1 text-xs"
              >
                {searchResults.length ? searchResults.map((place) => (
                  <button
                    key={place.id}
                    type="button"
                    onClick={() => select(place)}
                    disabled={disabled || routing}
                    className="flex w-full items-baseline justify-between gap-2 rounded-lg px-3 py-2 text-left transition-colors hover:bg-primary-soft"
                  >
                    <span className="font-medium text-ink">{placeLabel(place.name)}</span>
                    {place.aliases.length > 0 && <span className="truncate text-[11px] text-ink-muted">{place.aliases.slice(0, 2).join(" / ")}</span>}
                  </button>
                )) : (
                  <p className="px-3 py-2.5 text-ink-muted">{t("没有匹配地点，可直接点击下方地标。", "No match. Click a landmark below.")}</p>
                )}
              </m.div>
            )}
          </AnimatePresence>
        </div>
      )}

      {/* 示意图画布 */}
      <div className="relative overflow-hidden rounded-xl border border-border bg-[#f6f5f2]">
        <div
          className={
            "finder-map-view aspect-[16/10] sm:aspect-[2/1] " +
            (zoom > 1 ? "overflow-auto" : "overflow-hidden")
          }
          tabIndex={0}
          aria-label={t("校园位置示意图，点击地标可选择或取消", "Campus schematic map. Click landmarks to toggle.")}
        >
          <div className="finder-map-sheet relative" style={{ width: zoom * 100 + "%", height: zoom * 100 + "%" }}>
            {spatialType === "area" && bounds && (
              <div
                aria-hidden
                className="pointer-events-none absolute rounded-[44%] border-[1.5px] border-dashed border-primary/50 bg-primary/10 transition-all duration-200"
                style={{
                  left: bounds.left + "%", top: bounds.top + "%",
                  width: bounds.right - bounds.left + "%", height: bounds.bottom - bounds.top + "%",
                }}
              />
            )}
            {spatialType === "route" && active.slice(1).map((place, index) => {
              const previous = active[index];
              const dx = place.x - previous.x;
              const dy = (place.y - previous.y) / 2;
              return (
                <div
                  key={place.id}
                  aria-hidden
                  className="pointer-events-none absolute origin-left border-t-[2.5px] border-dashed border-primary/70"
                  style={{
                    left: previous.x + "%",
                    top: previous.y + "%",
                    width: Math.hypot(dx, dy) + "%",
                    transform: "rotate(" + Math.atan2(dy, dx) + "rad)",
                  }}
                />
              );
            })}
            {nodes.map((place) => {
              const isPicked = selected.includes(place.id);
              const isMarker = markers.includes(place.id);
              const alignClass = place.x > 76 ? "right-0" : place.x < 22 ? "left-0" : "left-1/2 -translate-x-1/2";
              const labelPosClass = place.y > 88 ? "bottom-7" : "top-6";
              return (
                <button
                  key={place.id}
                  type="button"
                  aria-pressed={isPicked}
                  aria-label={placeLabel(place.name) + (isMarker ? t("，拾物位置", ", found location") : "")}
                  title={place.name}
                  disabled={disabled || routing}
                  onClick={() => select(place)}
                  style={{ left: place.x + "%", top: place.y + "%" }}
                  className={
                    "group absolute grid size-9 -translate-x-1/2 -translate-y-1/2 place-content-center rounded-full focus-visible:z-30 " +
                    (isMarker ? "z-20" : isPicked ? "z-15" : "z-[5] hover:z-20")
                  }
                >
                  <span
                    className={
                      "transition-transform duration-150 " +
                      (isMarker
                        ? "grid size-6 place-content-center rounded-full border-2 border-white bg-[#256051] text-white shadow-sm"
                        : isPicked
                          ? "grid size-6 scale-105 place-content-center rounded-full border-2 border-white bg-primary text-white shadow-sm"
                          : "size-3 rounded-full border-2 border-white bg-[#8C8782] shadow-xs group-hover:scale-125 group-hover:bg-primary")
                    }
                  >
                    {(isPicked || isMarker) && (spatialType === "route" && !isMarker
                      ? <span className="lf-index text-[10px] leading-none">{selected.indexOf(place.id) + 1}</span>
                      : <MapPin size={11} />)}
                  </span>
                  <span
                    className={
                      "pointer-events-none absolute whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[10px] leading-tight transition-colors " +
                      alignClass + " " + labelPosClass + " " +
                      (isMarker
                        ? "border-[#256051]/30 bg-[#256051] font-semibold text-white shadow-xs"
                        : isPicked
                          ? "border-primary-border bg-white font-semibold text-primary shadow-xs"
                          : "border-border/75 bg-white/85 font-medium text-[#52525B] group-hover:border-primary-border group-hover:bg-white group-hover:text-primary")
                    }
                  >
                    {place.name}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        <div className="absolute top-2.5 right-2.5 z-20 flex overflow-hidden rounded-lg border border-border/90 bg-white/95 shadow-sm backdrop-blur-xs">
          <button type="button" aria-label={t("缩小地图", "Zoom out")} disabled={zoom <= 1} onClick={() => setZoom((value) => value - .25)}
            className="grid size-8 place-content-center text-ink-secondary transition-colors hover:bg-linen hover:text-ink disabled:opacity-35"><Minus size={14} /></button>
          <button type="button" aria-label={t("放大地图", "Zoom in")} disabled={zoom >= 1.75} onClick={() => setZoom((value) => value + .25)}
            className="grid size-8 place-content-center border-l border-border text-ink-secondary transition-colors hover:bg-linen hover:text-ink disabled:opacity-35"><Plus size={14} /></button>
        </div>
      </div>

      {/* 图例与坐标系声明 */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-muted">
        <span>{modeHint}</span>
        <span className="text-border-strong">·</span>
        <span className="inline-flex items-center gap-1 text-ink-secondary">
          <span className="lf-dot bg-primary" />
          {disabled ? t("失物", "Lost") : t("已选", "Selected")}
        </span>
        {markers.length > 0 && (
          <span className="inline-flex items-center gap-1 text-ink-secondary">
            <span className="lf-dot bg-[#256051]" />
            {t("拾物", "Found")}
          </span>
        )}
        <span>{t("平面示意坐标（非经纬度）", "Schematic layout (not GPS)")}</span>
      </div>

      {/* 已选地标 */}
      <AnimatePresence initial={false}>
        {active.length > 0 && (
          <m.div
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18, ease: EASE }}
            className="flex flex-wrap items-center gap-1.5"
            aria-label={t("已选地点", "Selected places")}
          >
            {active.map((place, index) => (
              <button
                key={place.id}
                type="button"
                disabled={disabled || routing}
                aria-label={disabled ? placeLabel(place.name) : t(`取消 ${place.name}`, `Remove ${place.name}`)}
                className={
                  "inline-flex min-h-8 items-center gap-1.5 rounded-full border border-primary-border bg-primary-soft/80 px-2.5 py-1 text-xs font-medium text-primary transition-colors " +
                  (disabled ? "cursor-default" : "hover:bg-primary-soft")
                }
                onClick={() => select(place)}
              >
                {spatialType === "route" && <span className="lf-index text-[10px] opacity-75">{index + 1}</span>}
                <span>{placeLabel(place.name)}</span>
                {!disabled && <X size={12} className="opacity-70" />}
              </button>
            ))}
          </m.div>
        )}
      </AnimatePresence>

      {spatialType === "route" && active.length >= 2 && (
        <div className="flex flex-wrap items-center gap-2.5 text-xs text-ink-secondary">
          <button
            className="btn-secondary inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium disabled:opacity-50"
            type="button"
            disabled={routing || disabled}
            onClick={() => void queryRoute()}
          >
            {routing ? <><Loader2 size={12} className="animate-spin" />{t("查询中…", "Calculating…")}</> : liveRoutes ? t("首尾步行距离", "Walking distance") : t("首尾校园图距离", "Graph distance")}
          </button>
          {route && (
            <span className="text-ink-muted">
              {route.distance_m === null
                ? t("暂无路线距离", "Unavailable")
                : (route.estimated ? t("估算约 ", "Est. ") : t("约 ", "~")) + Math.round(route.distance_m) + t(" 米", " m")}
              {" · "}{route.source}
            </span>
          )}
          {routeError && (
            <span role="alert" className="inline-flex items-center gap-2 text-danger">
              <span>{routeError}</span>
              <button type="button" className="font-semibold underline" onClick={() => void queryRoute()}>{t("重试", "Retry")}</button>
            </span>
          )}
        </div>
      )}
    </section>
  );
}
