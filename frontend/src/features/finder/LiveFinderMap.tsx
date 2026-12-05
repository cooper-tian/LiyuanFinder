import { useEffect, useRef, useState, type FormEvent } from "react";
import { AlertTriangle, Loader2, MapPin, Minus, Plus, Route, ScanLine, Search, X } from "lucide-react";
import { AnimatePresence, m } from "motion/react";
import { useI18n } from "@/shared/i18n";
import { errorMessage, finder, type GeoPoint, type Place, type SpatialType } from "./finder";

type Coordinate = [number, number];
interface ClickEvent { lnglat: { getLng: () => number; getLat: () => number } }
interface Overlay {}
interface WebMap {
  on(event: "click", action: (event: ClickEvent) => void): void;
  on(event: "complete", action: () => void): void;
  clearMap(): void;
  add(overlays: Overlay[]): void;
  setCenter(center: Coordinate): void;
  setZoom(zoom: number): void;
  zoomIn(): void;
  zoomOut(): void;
  destroy(): void;
}
interface AMapSDK {
  Map: new (element: HTMLElement, options: object) => WebMap;
  CircleMarker: new (options: object) => Overlay;
  Polygon: new (options: object) => Overlay;
  Polyline: new (options: object) => Overlay;
}
type MapWindow = Window & {
  AMap?: AMapSDK;
  _AMapSecurityConfig?: { serviceHost: string };
};

let sdkPromise: Promise<AMapSDK> | undefined;

function loadAMap(key: string): Promise<AMapSDK> {
  const target = window as MapWindow;
  if (target.AMap) return Promise.resolve(target.AMap);
  if (sdkPromise) return sdkPromise;
  sdkPromise = new Promise<AMapSDK>((resolve, reject) => {
    target._AMapSecurityConfig = { serviceHost: new URL("/_AMapService", location.origin).href };
    const script = document.createElement("script");
    script.async = true;
    script.src = "https://webapi.amap.com/maps?" + new URLSearchParams({ v: "2.0", key });
    const fail = () => {
      clearTimeout(timeout);
      script.remove();
      reject(new Error("高德地图加载失败，请检查网络或开放平台域名设置。"));
    };
    const timeout = window.setTimeout(fail, 12000);
    script.onerror = fail;
    script.onload = () => {
      if (!target.AMap?.Map) { fail(); return; }
      clearTimeout(timeout);
      resolve(target.AMap);
    };
    document.head.append(script);
  }).catch((error) => {
    sdkPromise = undefined;
    throw error;
  });
  return sdkPromise;
}

const coordinate = ({ lng, lat }: GeoPoint): Coordinate => [lng, lat];
const same = (a: GeoPoint, b: GeoPoint) => a.lng === b.lng && a.lat === b.lat;
const EASE = [0.22, 1, 0.36, 1] as const;

interface Props {
  apiKey: string;
  centres: Record<string, Coordinate>;
  points: GeoPoint[];
  markers: GeoPoint[];
  hints: Place[];
  spatialType: SpatialType;
  onChange: (points: GeoPoint[]) => void;
  onTypeChange: (type: SpatialType) => void;
  onUnavailable: (message: string) => void;
  disabled?: boolean;
  pointOnly?: boolean;
}

interface Walking {
  distance_m: number;
  polyline: Coordinate[];
}

export function LiveFinderMap(props: Props) {
  const { locale, t, campusLabel, placeLabel } = useI18n();
  const { apiKey, centres, points, markers, hints, spatialType, disabled, pointOnly, onChange, onTypeChange, onUnavailable } = props;
  const campusNames = Object.keys(centres);
  const [campus, setCampus] = useState(points[0]?.campus ?? markers[0]?.campus ?? hints[0]?.campus ?? campusNames[0]);
  const [ready, setReady] = useState(false);
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<(GeoPoint & { address?: string })[]>();
  const [searching, setSearching] = useState(false);
  const [walking, setWalking] = useState<Walking>();
  const [routing, setRouting] = useState(false);
  const [error, setError] = useState("");
  const [errorSource, setErrorSource] = useState<"search" | "walking" | "general" | null>(null);
  const node = useRef<HTMLDivElement>(null);
  const mapRef = useRef<{ map: WebMap; sdk: AMapSDK } | undefined>(undefined);
  const searchRequest = useRef(0);
  const walkingRequest = useRef(0);
  const state = useRef({ props, campus });
  state.current = { props, campus };

  const options = [
    { value: "point" as const, label: t("单点", "Point"), Icon: MapPin },
    { value: "area" as const, label: t("区域", "Area"), Icon: ScanLine },
    { value: "route" as const, label: t("路线", "Route"), Icon: Route },
  ];

  const shortCampus = (name: string) => {
    if (locale === "en") return campusLabel(name).replace(/\s*Campus$/, "");
    return name.replace(/校区$/, "");
  };

  const modeHint = disabled
    ? t("只读位置对比，可使用右上角按钮缩放。", "Read-only comparison. Use +/- to zoom.")
    : pointOnly || spatialType === "point"
      ? t("搜索地点或点击地图标记 1 个位置。", "Search or click the map to pin 1 place.")
      : spatialType === "area"
        ? t("按边界顺序选 3–8 个点围出大致范围。", "Pick 3–8 boundary points in order to outline an area.")
        : t("按经过顺序选 2–8 个途经地点。", "Pick 2–8 waypoints along your path.");

  function switchCampus(next: string) {
    searchRequest.current++;
    setCampus(next);
    setSearch("");
    setResults(undefined);
    setSearching(false);
    setError("");
    setErrorSource(null);
  }

  function choose(point: GeoPoint) {
    const current = state.current.props;
    const selected = current.points;
    const mode = current.spatialType;
    if (current.disabled) return;
    setError("");
    setErrorSource(null);
    const existing = selected.some((candidate) => same(candidate, point));
    if (existing) current.onChange(selected.filter((candidate) => !same(candidate, point)));
    else if (mode === "point" || selected[0]?.campus !== point.campus) current.onChange([point]);
    else if (selected.length < 8) current.onChange([...selected, point]);
    else {
      setError(t("最多选择 8 个点。", "Up to 8 points."));
      setErrorSource("general");
    }
  }

  useEffect(() => {
    let disposed = false;
    let timer: number | undefined;
    void loadAMap(apiKey).then((sdk) => {
      if (disposed || !node.current) return;
      const current = state.current;
      const map = new sdk.Map(node.current, {
        center: current.props.centres[current.campus],
        zoom: 16,
        viewMode: "2D",
        mapStyle: "amap://styles/normal",
        resizeEnable: true,
        scrollWheel: false,
      });
      mapRef.current = { map, sdk };
      timer = window.setTimeout(() => state.current.props.onUnavailable("高德底图加载超时。"), 12000);
      map.on("complete", () => {
        clearTimeout(timer);
        if (!disposed) setReady(true);
      });
      map.on("click", (event) => {
        if (disposed || state.current.props.disabled) return;
        const activeCampus = state.current.campus;
        const [x, y] = state.current.props.centres[activeCampus];
        const lng = +event.lnglat.getLng().toFixed(6);
        const lat = +event.lnglat.getLat().toFixed(6);
        if (Math.hypot((lng - x) * 102700, (lat - y) * 111195) > 2090) {
          setError("请选择该校区及周边 2.1 公里内的地点。");
          setErrorSource("general");
          return;
        }
        setError("");
        setErrorSource(null);
        choose({ name: "地图标点", campus: activeCampus, lng, lat, source: "amap_click", crs: "GCJ-02" });
      });
    }).catch((err) => { if (!disposed) state.current.props.onUnavailable(errorMessage(err)); });
    return () => {
      disposed = true;
      clearTimeout(timer);
      mapRef.current?.map.destroy();
      mapRef.current = undefined;
    };
  }, [apiKey]);

  useEffect(() => {
    if (ready) {
      const location = state.current.props.points.find((point) => point.campus === campus)
        ?? state.current.props.markers.find((point) => point.campus === campus);
      mapRef.current?.map.setCenter(location ? coordinate(location) : state.current.props.centres[campus]);
      mapRef.current?.map.setZoom(16);
    }
  }, [campus, ready]);

  useEffect(() => {
    setWalking(undefined);
    walkingRequest.current++;
    setRouting(false);
  }, [points, spatialType, campus]);

  useEffect(() => {
    if (!ready || !mapRef.current) return;
    const { map, sdk } = mapRef.current;
    map.clearMap();
    const selected = points.filter((point) => point.campus === campus);
    const nearbyMarkers = markers.filter((point) => point.campus === campus);
    const line = selected.map(coordinate);
    const overlays: Overlay[] = [];
    if (spatialType === "area" && line.length >= 3) {
      overlays.push(new sdk.Polygon({
        path: line, fillColor: "#7A1B33", fillOpacity: 0.14, strokeColor: "#7A1B33", strokeWeight: 2.5,
      }));
    }
    if (spatialType === "route" && line.length >= 2) {
      overlays.push(new sdk.Polyline({
        path: walking?.polyline.length ? walking.polyline : line,
        strokeColor: "#7A1B33", strokeStyle: walking?.polyline.length ? "solid" : "dashed", strokeWeight: 3.5,
      }));
    }
    for (const point of [...selected, ...nearbyMarkers]) {
      overlays.push(new sdk.CircleMarker({
        center: coordinate(point), radius: 8, strokeColor: "#ffffff", strokeWeight: 2.5,
        fillColor: nearbyMarkers.includes(point) ? "#256051" : "#7A1B33", fillOpacity: 1, bubble: true,
      }));
    }
    if (overlays.length) map.add(overlays);
  }, [ready, points, markers, spatialType, campus, walking]);

  async function lookup(value: string) {
    const keyword = value.trim();
    if (!keyword) return;
    const id = ++searchRequest.current;
    setSearch(keyword);
    setSearching(true);
    setResults(undefined);
    setError("");
    setErrorSource(null);
    try {
      const query = new URLSearchParams({ campus, q: keyword });
      const response = await finder<{ points: (GeoPoint & { address?: string })[] }>("/map/search?" + query);
      if (id === searchRequest.current) setResults(response.points);
    } catch (err) {
      if (id === searchRequest.current) {
        setError(errorMessage(err));
        setErrorSource("search");
      }
    } finally {
      if (id === searchRequest.current) setSearching(false);
    }
  }

  async function buildWalking() {
    const id = ++walkingRequest.current;
    setRouting(true);
    setError("");
    setErrorSource(null);
    try {
      const next = await finder<Walking>("/map/walking", { points });
      if (id === walkingRequest.current) setWalking(next);
    } catch (err) {
      if (id === walkingRequest.current) {
        setError(errorMessage(err));
        setErrorSource("walking");
      }
    } finally {
      if (id === walkingRequest.current) setRouting(false);
    }
  }

  const visibleOptions = options.filter(({ value }) => !pointOnly || value === "point");
  const campusHints = hints.filter((point) => point.campus === campus);

  return (
    <section aria-label={t("高德校园地图", "AMap Campus Map")} data-testid="finder-map" className="min-w-0 space-y-3">
      {/* 工具栏：校区切换 + 模式分段 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="radiogroup"
            aria-label={t("选择校区", "Select campus")}
            className="inline-flex h-9 items-center rounded-[10px] bg-linen p-0.5"
          >
            {campusNames.map((name) => {
              const active = campus === name;
              return (
                <button
                  key={name}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  disabled={disabled}
                  onClick={() => switchCampus(name)}
                  className={
                    "inline-flex h-8 items-center rounded-lg px-2.5 text-xs font-medium transition-all disabled:opacity-60 " +
                    (active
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
              const active = spatialType === value;
              return (
                <button
                  type="button"
                  key={value}
                  disabled={disabled}
                  aria-pressed={active}
                  className={
                    "inline-flex h-8 items-center justify-center gap-1 rounded-lg px-2.5 text-xs font-medium transition-all disabled:opacity-50 " +
                    (active
                      ? "bg-white text-primary shadow-[0_1px_2px_rgba(24,24,27,.06)]"
                      : "text-ink-secondary hover:text-ink")
                  }
                  onClick={() => {
                    onTypeChange(value);
                    if (value === "point") onChange(points.slice(0, 1));
                  }}
                >
                  <Icon size={13} />
                  <span>{label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {!disabled && points.length > 0 && (
          <button
            type="button"
            onClick={() => onChange([])}
            className="inline-flex h-8 items-center rounded-lg px-2 text-xs font-medium text-ink-muted transition-colors hover:bg-linen hover:text-ink"
          >
            {t("清空", "Clear")}
          </button>
        )}
      </div>

      {/* 复合搜索槽 */}
      {!disabled && (
        <div className="relative">
          <form
            className="search-halo flex items-center rounded-[10px] border border-border bg-white pr-1"
            onSubmit={(event: FormEvent) => { event.preventDefault(); void lookup(search); }}
          >
            <Search size={14} className="ml-3 shrink-0 text-ink-muted" aria-hidden />
            <input
              className="h-9 min-w-0 flex-1 bg-transparent px-2.5 text-xs text-ink placeholder:text-[#A1A1AA] focus-visible:outline-none"
              aria-label={t("搜索校园地点", "Search campus places")}
              placeholder={t("搜索楼名、食堂、宿舍或别名（如北图、凯风）", "Search building, canteen, dorm, or alias")}
              value={search}
              onChange={(event) => { setSearch(event.target.value); setResults(undefined); }}
            />
            {search && (
              <button
                type="button"
                aria-label={t("清空搜索", "Clear search")}
                onClick={() => { setSearch(""); setResults(undefined); }}
                className="grid size-7 place-content-center rounded-md text-ink-muted hover:text-ink"
              >
                <X size={13} />
              </button>
            )}
            <button
              type="submit"
              disabled={searching || !search.trim()}
              className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md bg-linen px-2.5 text-xs font-medium text-ink transition-colors hover:bg-primary hover:text-white disabled:opacity-40"
            >
              {searching ? <Loader2 size={12} className="animate-spin" /> : t("搜索", "Search")}
            </button>
          </form>

          <AnimatePresence>
            {results && (
              <m.div
                initial={{ opacity: 0, y: -4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16, ease: EASE }}
                role="region"
                aria-label={t("地点搜索结果", "Location search results")}
                className="surface-elevated absolute inset-x-0 top-11 z-30 max-h-48 overflow-auto rounded-xl border border-border bg-white p-1"
              >
                {results.length ? results.map((point) => (
                  <button
                    key={point.name + point.lng + point.lat}
                    type="button"
                    disabled={disabled}
                    className="flex w-full items-baseline justify-between gap-2 rounded-lg px-3 py-2 text-left text-xs transition-colors hover:bg-primary-soft disabled:opacity-60"
                    onClick={() => { choose(point); mapRef.current?.map.setCenter(coordinate(point)); setResults(undefined); }}
                  >
                    <span className="font-medium text-ink">{point.name}</span>
                    {point.address && <span className="truncate text-[11px] text-ink-muted">{point.address}</span>}
                  </button>
                )) : (
                  <p className="px-3 py-2.5 text-xs text-ink-muted">
                    {t("没有匹配结果，可换别名或直接点击地图标点。", "No match. Try another keyword or click the map.")}
                  </p>
                )}
              </m.div>
            )}
          </AnimatePresence>
        </div>
      )}

      {!disabled && !points.length && campusHints.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-ink-muted">
          <span>{t("文本提及：", "From text:")}</span>
          {campusHints.map((point) => (
            <button
              key={point.id}
              type="button"
              onClick={() => void lookup(point.name)}
              className="rounded-md bg-linen px-2 py-1 text-xs font-medium text-ink-secondary transition-colors hover:bg-primary-soft hover:text-primary"
            >
              {placeLabel(point.name)}
            </button>
          ))}
        </div>
      )}

      {/* 地图画布 */}
      <div className="relative z-0 overflow-hidden rounded-xl border border-border bg-canvas">
        <div
          ref={node}
          data-testid="amap-canvas"
          role="application"
          aria-label={t("高德交互校园地图，点击可标记地点，使用右上角按钮缩放", "Interactive AMap campus map. Click to pin, use +/- buttons to zoom.")}
          className="h-64 w-full sm:h-[296px] md:h-[312px]"
        />
        {ready ? (
          <div className="absolute right-2.5 top-2.5 z-10 flex overflow-hidden rounded-lg border border-border/90 bg-white/95 shadow-sm backdrop-blur-xs">
            <button type="button" className="grid size-8 place-content-center text-ink-secondary transition-colors hover:bg-linen hover:text-ink" aria-label={t("缩小地图", "Zoom out")} onClick={() => mapRef.current?.map.zoomOut()}><Minus size={14} /></button>
            <button type="button" className="grid size-8 place-content-center border-l border-border text-ink-secondary transition-colors hover:bg-linen hover:text-ink" aria-label={t("放大地图", "Zoom in")} onClick={() => mapRef.current?.map.zoomIn()}><Plus size={14} /></button>
          </div>
        ) : (
          <div role="status" className="skeleton-shimmer absolute inset-0 grid place-content-center text-xs text-ink-secondary">
            {t("正在加载高德底图…", "Loading AMap…")}
          </div>
        )}
      </div>

      {/* 底栏说明 + 离线切换 */}
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] text-ink-muted">
        <p data-testid="amap-source" className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <span>{ready ? modeHint : t("正在连接高德底图", "Connecting to AMap")}</span>
          <span className="text-border-strong">·</span>
          <span>GCJ-02</span>
          {points.length > 0 && (
            <span className="inline-flex items-center gap-1 text-ink-secondary">
              <span className="lf-dot bg-primary" />
              {disabled ? t("失物", "Lost") : t("已选", "Selected")}
            </span>
          )}
          {markers.length > 0 && (
            <span className="inline-flex items-center gap-1 text-ink-secondary">
              <span className="lf-dot bg-[#256051]" />
              {t("拾物", "Found")}
            </span>
          )}
        </p>
        {!disabled && (
          <button
            type="button"
            className="text-[11px] text-ink-secondary transition-colors hover:text-primary hover:underline"
            onClick={() => onUnavailable(t("已切换为离线示意图。", "Switched to offline schematic."))}
          >
            {t("离线示意图", "Offline map")}
          </button>
        )}
      </div>

      {/* 已选点位 */}
      <AnimatePresence initial={false}>
        {points.length > 0 && (
          <m.div
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18, ease: EASE }}
            className="flex flex-wrap gap-1.5"
            aria-label={t("已选真实地点", "Selected GCJ-02 locations")}
          >
            {points.map((point, index) => (
              <button
                key={point.lng + "," + point.lat}
                type="button"
                disabled={disabled}
                title={`${point.lng}, ${point.lat} (GCJ-02)`}
                aria-label={disabled ? `${index + 1}. ${point.name}` : t(`取消 ${point.name}`, `Remove ${point.name}`)}
                onClick={() => choose(point)}
                className={
                  "inline-flex min-h-8 items-center gap-1.5 rounded-full border border-primary-border bg-primary-soft/80 px-2.5 py-1 text-xs font-medium text-primary transition-colors " +
                  (disabled ? "cursor-default" : "hover:bg-primary-soft")
                }
              >
                <span className="lf-index text-[10px] opacity-75">{index + 1}</span>
                <span>{point.name}</span>
                {!disabled && <X size={12} className="opacity-70" />}
              </button>
            ))}
          </m.div>
        )}
      </AnimatePresence>

      {spatialType === "area" && points.length > 0 && points.length < 3 && (
        <p className="text-xs text-ink-muted">
          {t(`还差 ${3 - points.length} 个边界点即可围成区域。`, `Select ${3 - points.length} more boundary point(s) to form an area.`)}
        </p>
      )}

      {spatialType === "route" && points.length >= 2 && points[0]?.campus === campus && (
        <div className="flex flex-wrap items-center gap-2.5 text-xs text-ink-secondary">
          <button
            type="button"
            disabled={routing}
            onClick={() => void buildWalking()}
            className="btn-secondary inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium disabled:opacity-50"
          >
            {routing ? <><Loader2 size={12} className="animate-spin" />{t("查询中…", "Routing…")}</> : t("查看步行路线", "Walking route")}
          </button>
          {walking && (
            <span data-testid="amap-walking-distance" className="text-ink-muted">
              {t(
                `步行约 ${Math.round(walking.distance_m)} 米（高德导航，匹配排序按几何距离）`,
                `~${Math.round(walking.distance_m)} m walking (AMap; matching uses geometric distance)`,
              )}
            </span>
          )}
        </div>
      )}

      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg border border-danger/20 bg-danger-soft px-3 py-2 text-xs text-danger">
          <AlertTriangle size={13} className="shrink-0" />
          <span>{error}</span>
          {errorSource === "walking" && (
            <button type="button" className="font-semibold underline" onClick={() => void buildWalking()}>{t("重试", "Retry")}</button>
          )}
          {errorSource === "search" && search.trim() && (
            <button type="button" className="font-semibold underline" onClick={() => void lookup(search)}>{t("重试", "Retry")}</button>
          )}
        </div>
      )}
    </section>
  );
}
