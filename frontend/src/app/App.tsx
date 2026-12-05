import { lazy, Suspense } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes, Navigate } from "react-router-dom";
import { domMax, LazyMotion, MotionConfig } from "motion/react";
import { apiRequest } from "@/shared/api/client";
import { fetchBootstrap } from "@/shared/api/queries";
import type { AuthStatusResponse } from "@/shared/api/types";
import { AccessGate } from "@/features/auth/AccessGate";
import { Layout } from "@/app/Layout";
import { HomePage } from "@/features/home/HomePage";
import { FinderPage } from "@/features/finder/FinderPage";
import { ItemsHallPage } from "@/features/items/ItemsHallPage";
import { ClaimCenterPage } from "@/features/claim/ClaimCenterPage";
import { useI18n } from "@/shared/i18n";

// 非首屏重型路由按需拆包：首屏不下载助手、匹配拆解或 ECharts 脚本
const AgentPage = lazy(() =>
  import("@/features/agent/AgentPage").then((m) => ({ default: m.AgentPage })),
);
const MatchingPage = lazy(() =>
  import("@/features/matching/MatchingPage").then((m) => ({ default: m.MatchingPage })),
);
const AnalyticsPage = lazy(() => import("@/features/analytics/AnalyticsPage"));
const ExperimentsPage = lazy(() => import("@/features/analytics/ExperimentsPage"));

function PageFallback() {
  const { t } = useI18n();
  return (
    <div className="py-16 text-center text-sm text-[#71717A]">
      {t("正在加载页面...", "Loading page...")}
    </div>
  );
}

export function App() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const {
    data: auth,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["auth-status"],
    queryFn: ({ signal }) => apiRequest<AuthStatusResponse>("/api/auth/status", { signal }),
    retry: false,
  });

  useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
    enabled: Boolean(auth?.authenticated),
    staleTime: 60_000,
  });

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#F9F9F8] text-sm text-[#71717A]">
        {t("正在连接荔园寻物通...", "Connecting to LiyuanFinder...")}
      </div>
    );
  }

  // 将「连接/服务异常」与「明确未通过门禁」区分开，避免下游页面连环报错
  if (isError || !auth) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#F9F9F8] px-4">
        <div className="w-full max-w-md space-y-4 rounded-xl border border-[#E6E6E4] bg-white p-6 text-center">
          <h1 className="text-base font-semibold text-[#18181B]">
            {t("无法连接到失物招领服务", "Unable to Reach Service")}
          </h1>
          <p className="text-xs leading-5 text-[#52525B]">
            {(error as Error)?.message ||
              t(
                "请检查本地或校园网络连接后重试，不会影响你之前提交的记录。",
                "Please check your connection and retry.",
              )}
          </p>
          <button
            type="button"
            onClick={() => void refetch()}
            className="btn-primary min-h-[42px] rounded-md px-5 text-sm font-medium"
          >
            {t("重新连接", "Retry Connection")}
          </button>
        </div>
      </div>
    );
  }

  if (!auth.authenticated) {
    return (
      <LazyMotion features={domMax}>
        <MotionConfig reducedMotion="user">
          <AccessGate
            onSuccess={() => {
              queryClient.invalidateQueries({ queryKey: ["auth-status"] });
            }}
          />
        </MotionConfig>
      </LazyMotion>
    );
  }

  async function handleLogout() {
    await apiRequest("/api/auth/logout", { method: "POST" });
    queryClient.clear();
    queryClient.invalidateQueries({ queryKey: ["auth-status"] });
  }

  return (
    <LazyMotion features={domMax}>
      <MotionConfig reducedMotion="user">
        <BrowserRouter>
          <Routes>
            <Route
              element={
                <Layout
                  dataMode={auth.data_mode ?? "formal"}
                  accessRequired={Boolean(auth.access_required)}
                  onLogout={handleLogout}
                />
              }
            >
              <Route index element={<FinderPage key="formal" />} />
              <Route path="/demo" element={<FinderPage key="demo" demo />} />
              <Route path="/finder" element={<Navigate to="/" replace />} />
              <Route path="/overview" element={<HomePage />} />
              <Route
                path="/agent"
                element={
                  <Suspense fallback={<PageFallback />}>
                    <AgentPage />
                  </Suspense>
                }
              />
              <Route path="/items" element={<ItemsHallPage />} />
              <Route path="/register/lost" element={<Navigate to="/?kind=lost" replace />} />
              <Route path="/register/found" element={<Navigate to="/?kind=found" replace />} />
              <Route
                path="/matching"
                element={
                  <Suspense fallback={<PageFallback />}>
                    <MatchingPage />
                  </Suspense>
                }
              />
              <Route path="/claim" element={<ClaimCenterPage />} />
              <Route
                path="/analytics"
                element={
                  <Suspense fallback={<PageFallback />}>
                    <AnalyticsPage />
                  </Suspense>
                }
              />
              <Route
                path="/experiments"
                element={
                  <Suspense fallback={<PageFallback />}>
                    <ExperimentsPage />
                  </Suspense>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </MotionConfig>
    </LazyMotion>
  );
}
