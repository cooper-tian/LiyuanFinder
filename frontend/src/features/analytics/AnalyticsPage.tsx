import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Clock } from "lucide-react";
import { apiRequest, ApiError } from "@/shared/api/client";
import { EChartBox } from "@/shared/components/EChartBox";
import { useI18n } from "@/shared/i18n";

interface AnalysisStats {
  data_mode_label?: string;
  generated_at?: string;
  totals?: { lost?: number; found?: number };
  return_stats?: {
    return_rate_percent?: number | null;
    returned_found_count?: number;
    found_total?: number;
  };
  match_stats?: { notification_count?: number };
  lost_category_counts?: Record<string, number>;
  lost_location_counts?: Record<string, number>;
  daily_lost_counts?: Record<string, number>;
  lost_campus_counts?: Record<string, number>;
  suggestions?: string[];
  limitations?: string[];
}

interface AnalyticsOverviewResponse {
  exists: boolean;
  stats: AnalysisStats | null;
}

export default function AnalyticsPage() {
  const { locale, t, campusLabel, categoryLabel } = useI18n();
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["analytics-overview"],
    queryFn: ({ signal }) => apiRequest<AnalyticsOverviewResponse>("/api/analytics/overview", { signal }),
  });

  async function handleRefresh() {
    setErrorMsg("");
    setRefreshing(true);
    try {
      const next = await apiRequest<AnalyticsOverviewResponse>("/api/analytics/refresh", {
        method: "POST",
      });
      queryClient.setQueryData(["analytics-overview"], next);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError
          ? err.message
          : t("刷新统计快照失败，请稍后重试。", "Failed to refresh snapshot."),
      );
    } finally {
      setRefreshing(false);
    }
  }

  const stats = data?.stats;
  const returnedCount = stats?.return_stats?.returned_found_count ?? 0;
  const foundTotal = stats?.return_stats?.found_total ?? stats?.totals?.found ?? 0;

  const categoryOption = useMemo(() => {
    const entries = Object.entries(stats?.lost_category_counts || {});
    return {
      tooltip: { trigger: "axis" },
      grid: { left: 36, right: 16, top: 16, bottom: 44 },
      xAxis: {
        type: "category",
        data: entries.map(([k]) => categoryLabel(k)),
        axisLabel: { rotate: 20, color: "#52525B", fontSize: 11 },
      },
      yAxis: { type: "value", minInterval: 1 },
      series: [
        {
          name: locale === "en" ? "Lost Items" : "失物数量",
          type: "bar",
          data: entries.map(([, v]) => v),
          itemStyle: { color: "#7A1B33", borderRadius: [3, 3, 0, 0] },
          barMaxWidth: 32,
        },
      ],
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stats?.lost_category_counts, locale]);

  const locationOption = useMemo(() => {
    const entries = Object.entries(stats?.lost_location_counts || {})
      .slice(0, 8)
      .reverse();
    return {
      tooltip: { trigger: "axis" },
      grid: { left: 104, right: 20, top: 12, bottom: 24 },
      xAxis: { type: "value", minInterval: 1 },
      yAxis: {
        type: "category",
        data: entries.map(([k]) => k),
        axisLabel: { color: "#52525B", fontSize: 11 },
      },
      series: [
        {
          name: locale === "en" ? "Records" : "记录数",
          type: "bar",
          data: entries.map(([, v]) => v),
          itemStyle: { color: "#334155", borderRadius: [0, 3, 3, 0] },
          barMaxWidth: 20,
        },
      ],
    };
  }, [stats?.lost_location_counts, locale]);

  const dailyOption = useMemo(() => {
    const entries = Object.entries(stats?.daily_lost_counts || {}).sort(([a], [b]) =>
      a.localeCompare(b),
    );
    return {
      tooltip: { trigger: "axis" },
      grid: { left: 36, right: 20, top: 16, bottom: 38 },
      xAxis: {
        type: "category",
        data: entries.map(([k]) => k),
        axisLabel: { rotate: entries.length > 8 ? 30 : 0, color: "#52525B", fontSize: 11 },
      },
      yAxis: { type: "value", minInterval: 1 },
      series: [
        {
          name: locale === "en" ? "Daily Lost" : "每日失物数",
          type: "line",
          data: entries.map(([, v]) => v),
          itemStyle: { color: "#7A1B33" },
          lineStyle: { width: 2 },
        },
      ],
    };
  }, [stats?.daily_lost_counts, locale]);

  const returnPieOption = useMemo(() => {
    const unreturned = Math.max(0, foundTotal - returnedCount);
    return {
      tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
      legend: { bottom: 0, textStyle: { color: "#52525B", fontSize: 12 } },
      series: [
        {
          type: "pie",
          radius: ["48%", "70%"],
          center: ["50%", "44%"],
          itemStyle: { borderColor: "#fff", borderWidth: 2 },
          data: [
            {
              value: returnedCount,
              name: locale === "en" ? "Returned" : "已归还",
              itemStyle: { color: "#266A4A" },
            },
            {
              value: unreturned,
              name: locale === "en" ? "Unclaimed" : "未归还",
              itemStyle: { color: "#D4D4D8" },
            },
          ],
        },
      ],
    };
  }, [returnedCount, foundTotal, locale]);

  const campusOption = useMemo(() => {
    const entries = Object.entries(stats?.lost_campus_counts || {});
    return {
      tooltip: { trigger: "axis" },
      grid: { left: 36, right: 16, top: 16, bottom: 28 },
      xAxis: {
        type: "category",
        data: entries.map(([k]) => campusLabel(k)),
        axisLabel: { color: "#52525B", fontSize: 11 },
      },
      yAxis: { type: "value", minInterval: 1 },
      series: [
        {
          name: locale === "en" ? "Lost Items" : "失物数量",
          type: "bar",
          data: entries.map(([, v], idx) => ({
            value: v,
            itemStyle: {
              color: idx % 2 === 0 ? "#7A1B33" : "#334155",
              borderRadius: [3, 3, 0, 0],
            },
          })),
          barMaxWidth: 40,
        },
      ],
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stats?.lost_campus_counts, locale]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] md:text-[24px]">
            {t("登记统计快照", "Analytics Snapshot")}
          </h1>
          <p className="mt-1 text-[13.5px] text-[#52525B]">
            {t(
              "按最近一次手动生成的统计报告展示类别、地点分布与归还率（发布新记录不会自动重算，点击右侧按钮刷新）。",
              "Shows the latest generated analytics snapshot. New reports do not auto-recalculate charts until refreshed manually.",
            )}
          </p>
        </div>
        <button
          type="button"
          disabled={refreshing}
          onClick={handleRefresh}
          className="btn-primary flex min-h-[40px] items-center gap-1.5 rounded-lg px-4 text-xs font-medium disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          {refreshing ? t("正在重算快照...", "Refreshing...") : t("手动刷新统计快照", "Refresh Snapshot")}
        </button>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-[#F2C6C2] bg-[#FEF3F2] px-4 py-2.5 text-xs text-[#B42318]">
          {errorMsg}
        </div>
      )}

      {isError ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#F2C6C2] bg-[#FEF3F2] p-5 text-xs text-[#B42318]">
          <span>
            {t("读取统计接口失败：", "Failed to fetch analytics: ")}
            {(error as Error)?.message || t("请稍后重试", "Please retry")}
          </span>
          <button
            type="button"
            onClick={() => void refetch()}
            className="min-h-[36px] rounded border border-[#F2C6C2] bg-white px-3 font-medium"
          >
            {t("重试", "Retry")}
          </button>
        </div>
      ) : isLoading ? (
        <div className="py-12 text-center text-sm text-[#71717A]">
          {t("正在加载统计快照...", "Loading snapshot...")}
        </div>
      ) : !stats ? (
        <div className="rounded-xl border border-[#E6E6E4] bg-white p-10 text-center text-sm text-[#71717A]">
          {t(
            "尚未生成统计快照，点击右上角「手动刷新统计快照」即可生成。",
            "No analytics snapshot generated yet. Click 'Refresh Snapshot' above.",
          )}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[#E6E6E4] bg-white px-4 py-2.5 text-xs text-[#52525B] tabular-nums">
            <Clock className="h-3.5 w-3.5 text-[#7A1B33]" />
            <span className="font-medium text-[#18181B]">
              {t(
                `截至 ${stats.generated_at || "—"} · ${stats.data_mode_label || "模拟数据"}`,
                `Snapshot as of ${stats.generated_at || "—"} · ${stats.data_mode_label || "Test dataset"}`,
              )}
            </span>
            <span className="text-[#71717A]">
              {t(
                "（注：此处为快照生成时刻的静态统计，可能与首页实时在招领数存在差异）",
                "(Static snapshot; may differ from live open counts on Home)",
              )}
            </span>
          </div>

          <div className="grid grid-cols-2 divide-y divide-[#E6E6E4] rounded-xl border border-[#E6E6E4] bg-white sm:grid-cols-4 sm:divide-x sm:divide-y-0">
            <div className="p-4">
              <div className="text-xs text-[#71717A]">{t("快照失物总数", "Snapshot Lost")}</div>
              <div className="mt-1 text-2xl font-semibold text-[#18181B] tabular-nums">
                {stats.totals?.lost ?? 0}
              </div>
            </div>
            <div className="p-4">
              <div className="text-xs text-[#71717A]">{t("快照拾物总数", "Snapshot Found")}</div>
              <div className="mt-1 text-2xl font-semibold text-[#18181B] tabular-nums">
                {stats.totals?.found ?? 0}
              </div>
            </div>
            <div className="p-4">
              <div className="text-xs text-[#71717A]">{t("拾物归还率", "Return Rate")}</div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-2xl font-semibold text-[#266A4A]">
                  {typeof stats.return_stats?.return_rate_percent === "number"
                    ? `${stats.return_stats.return_rate_percent.toFixed(1)}%`
                    : "—"}
                </span>
                <span className="text-xs text-[#71717A]">
                  ({returnedCount} / {foundTotal})
                </span>
              </div>
            </div>
            <div className="p-4">
              <div className="text-xs text-[#71717A]">{t("主动匹配通知", "Match Alerts")}</div>
              <div className="mt-1 text-2xl font-semibold text-[#18181B] tabular-nums">
                {stats.match_stats?.notification_count ?? 0}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <h2 className="mb-3 text-sm font-semibold text-[#18181B]">
                {t("类别分布（失物）", "Lost Items by Category")}
              </h2>
              <EChartBox option={categoryOption} />
            </div>

            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <h2 className="mb-3 text-sm font-semibold text-[#18181B]">
                {t("高发地点（前 8 位）", "Top 8 Loss Locations")}
              </h2>
              <EChartBox option={locationOption} />
            </div>

            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4 lg:col-span-2">
              <h2 className="mb-3 text-sm font-semibold text-[#18181B]">
                {t("每日失物数量", "Daily Lost Reports")}
              </h2>
              <EChartBox option={dailyOption} height={240} />
            </div>

            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <div className="mb-3 flex items-baseline justify-between gap-2">
                <h2 className="text-sm font-semibold text-[#18181B]">
                  {t("拾物归还情况", "Found Item Return Status")}
                </h2>
                <span className="text-xs text-[#71717A] tabular-nums">
                  {t(`已归还 ${returnedCount} / ${foundTotal}`, `Returned ${returnedCount} / ${foundTotal}`)}
                </span>
              </div>
              <EChartBox option={returnPieOption} />
            </div>

            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <h2 className="mb-3 text-sm font-semibold text-[#18181B]">
                {t("校区失物对比", "Lost Items by Campus")}
              </h2>
              <EChartBox option={campusOption} />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <h3 className="text-sm font-semibold text-[#18181B]">
                {t("管理建议", "Operational Suggestions")}
              </h3>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5 text-[#52525B]">
                {(stats.suggestions || []).map((s, idx) => (
                  <li key={idx}>{s.replace(/`/g, "")}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-xl border border-[#E6E6E4] bg-white p-4">
              <h3 className="text-sm font-semibold text-[#18181B]">
                {t("数据局限", "Data Limitations")}
              </h3>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5 text-[#52525B]">
                {(stats.limitations || []).map((s, idx) => (
                  <li key={idx}>{s.replace(/`/g, "")}</li>
                ))}
              </ul>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
