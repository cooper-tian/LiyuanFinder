import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Bell,
  Bot,
  Home,
  Search,
  PlusCircle,
  ClipboardList,
  GitCompareArrows,
  Play,
  LogOut,
  Globe,
  Github,
  Mail,
  ChevronDown,
  ShieldCheck,
  BarChart3,
  FlaskConical,
  Menu,
  X,
} from "lucide-react";
import { HandHeart, Package } from "@phosphor-icons/react";
import { AnimatePresence, m } from "motion/react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { finder, type FinderConfig } from "@/features/finder/finder";
import { fetchBootstrap } from "@/shared/api/queries";
import { PageTransition, SPRING_INDICATOR } from "@/shared/components/MotionPrimitives";
import { useI18n } from "@/shared/i18n";
import { cn } from "@/shared/lib/format";

interface LayoutProps {
  dataMode: "formal" | "test";
  accessRequired: boolean;
  onLogout: () => void;
}

export function Layout({ dataMode, accessRequired, onLogout }: LayoutProps) {
  const location = useLocation();
  const { locale, toggleLocale, t } = useI18n();
  const isFullBleed = ["/", "/demo", "/overview"].includes(location.pathname);

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
    staleTime: 60_000,
  });

  const { data: config } = useQuery({
    queryKey: ["finder-config"],
    queryFn: () => finder<FinderConfig>("/config"),
    retry: false,
  });
  const moreLinks = [
    ...(config?.demo_enabled ? [{ to: "/demo", label: t("AirPods 课堂演示", "AirPods Demo"), Icon: Play }] : []),
    { to: "/?view=notifications", label: t("站内消息", "Notices"), Icon: Bell },
    { to: "/claim", label: t("历史拾物认领", "Archive Claims"), Icon: ShieldCheck },
    { to: "/matching", label: t("历史物品匹配", "Archive Matching"), Icon: GitCompareArrows },
    ...(bootstrap?.capabilities?.llm?.configured ? [{ to: "/agent", label: t("智能助手", "Assistant"), Icon: Bot }] : []),
    { to: "/analytics", label: t("登记统计快照", "Analytics Snapshot"), Icon: BarChart3 },
    { to: "/experiments", label: t("算法实验对比", "Algorithm Benchmarks"), Icon: FlaskConical },
  ];

  const [openMenu, setOpenMenu] = useState<"register" | "course" | "mobileMore" | null>(null);
  const [mobileRegisterSheet, setMobileRegisterSheet] = useState(false);
  const headerRef = useRef<HTMLElement>(null);
  const registerBtnRef = useRef<HTMLButtonElement>(null);
  const courseBtnRef = useRef<HTMLButtonElement>(null);
  const mobileMoreBtnRef = useRef<HTMLButtonElement>(null);
  const mobileRegisterBtnRef = useRef<HTMLButtonElement>(null);
  const sheetFirstLinkRef = useRef<HTMLAnchorElement>(null);

  // 路由切换时收起下拉与弹层
  useEffect(() => {
    setOpenMenu(null);
    setMobileRegisterSheet(false);
  }, [location.pathname, location.search]);

  // 移动弹层打开时锁定背景滚动并将焦点移入弹层
  useEffect(() => {
    if (!mobileRegisterSheet) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const raf = window.requestAnimationFrame(() => {
      sheetFirstLinkRef.current?.focus();
    });
    return () => {
      window.cancelAnimationFrame(raf);
      document.body.style.overflow = previousOverflow;
    };
  }, [mobileRegisterSheet]);

  // 点击外部或 Esc 收起下拉并恢复触发按钮焦点
  useEffect(() => {
    if (!openMenu && !mobileRegisterSheet) return;
    function onPointerDown(e: MouseEvent) {
      if (openMenu && headerRef.current && !headerRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (mobileRegisterSheet) {
          setMobileRegisterSheet(false);
          mobileRegisterBtnRef.current?.focus();
        } else if (openMenu) {
          const targetRef =
            openMenu === "register"
              ? registerBtnRef
              : openMenu === "course"
                ? courseBtnRef
                : mobileMoreBtnRef;
          setOpenMenu(null);
          targetRef.current?.focus();
        }
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenu, mobileRegisterSheet]);

  const search = new URLSearchParams(location.search);
  const view = location.pathname === "/" ? search.get("view") : null;
  const activeKind = location.pathname === "/" ? (search.get("kind") === "found" ? "found" : "lost") : null;
  const isRegisterActive = location.pathname === "/" && !view;
  const isHomeActive = isRegisterActive && !search.has("kind");
  const isMoreActive =
    moreLinks.some(({ to }) => (to.includes("?") ? false : to === location.pathname)) ||
    view === "notifications";
  const kindQuery = location.pathname === "/" && search.get("kind") === "found" ? "&kind=found" : "";
  const personalLinks = [
    { to: "/?view=tasks" + kindQuery, current: view === "tasks" || view === "map", label: t("我的寻物", "My Searches"), Icon: ClipboardList },
    { to: "/?view=found" + kindQuery, current: view === "found", label: t("我的拾物", "My Reports"), Icon: Package },
  ];

  const footerLinks = [
    { to: "/items", label: t("历史物品档案", "Item Archive") },
    { to: "/?kind=lost", label: t("失物登记", "Report Lost") },
    { to: "/?kind=found", label: t("拾物登记", "Report Found") },
    { to: "/?view=tasks" + kindQuery, label: t("我的寻物", "My Searches") },
    { to: "/?view=found" + kindQuery, label: t("我的拾物", "My Reports") },
    { to: "/?view=notifications" + kindQuery, label: t("站内消息", "Notices") },
  ];

  function renderMoreLinks(mobile: boolean) {
    return moreLinks.map(({ to, label, Icon }) => {
      const active = to === "/?view=notifications" ? view === "notifications" : location.pathname === to;
      return (
        <Link
          key={to}
          to={to}
          role="menuitem"
          aria-current={active ? "page" : undefined}
          target={to === "/demo" && location.pathname !== "/demo" ? "_blank" : undefined}
          rel={to === "/demo" ? "noopener" : undefined}
          onClick={() => setOpenMenu(null)}
          className={cn(
            "flex items-center gap-2.5 rounded-md px-3 text-xs transition-colors",
            active
              ? "bg-[#F9F0F2] font-semibold text-[#7A1B33]"
              : "text-[#18181B] hover:bg-[#F9F9F8]",
            mobile ? "min-h-10" : "py-2",
          )}
        >
          <Icon className="h-4 w-4 shrink-0 text-[#7A1B33]" />
          <span>{label}</span>
        </Link>
      );
    });
  }

  return (
    <div className="flex min-h-screen flex-col bg-[#F9F9F8] pb-20 md:pb-0">
      {/* 顶栏：2px 酒红建筑眉线 + 纯白毛玻璃导航 + 课程展示折叠 + 语言切换 */}
      <header
        ref={headerRef}
        className="sticky top-0 z-30 border-t-2 border-b border-t-[#7A1B33] border-b-[#E6E6E4] bg-white/95 backdrop-blur-md"
      >
        <div className="mx-auto flex h-14 max-w-[1180px] items-center justify-between gap-3 px-4 md:px-6">
          <div className="flex min-w-0 items-center gap-4 lg:gap-6">
            <NavLink to="/" className="flex shrink-0 items-center gap-2">
              <img
                src="/assets/logo-mark.webp"
                alt={t("荔园寻物通", "LiyuanFinder")}
                className="h-7 w-7 rounded object-contain"
              />
              <span className="whitespace-nowrap text-[15px] font-semibold tracking-[-0.02em] text-[#18181B]">
                {t("荔园寻物通", "LiyuanFinder")}
              </span>
              {dataMode === "test" && (
                <span className="whitespace-nowrap rounded border border-[#E6C7CF] bg-[#F9F0F2] px-1.5 py-0.5 text-[10px] font-medium text-[#7A1B33]">
                  {t("测试", "TEST")}
                </span>
              )}
            </NavLink>

            {/* 桌面主导航 */}
            <nav className="hidden h-14 items-center gap-1 md:flex" aria-label={t("主导航", "Main navigation")}>
              <NavLink
                to="/items"
                className={({ isActive }) =>
                  cn(
                    "relative flex h-14 items-center whitespace-nowrap px-2.5 text-[13.5px] transition-colors",
                    isActive
                      ? "font-semibold text-[#7A1B33]"
                      : "text-[#52525B] hover:text-[#18181B]",
                  )
                }
              >
                {({ isActive }) => (
                  <>
                    <span>{t("历史档案", "Item Archive")}</span>
                    {isActive && (
                      <m.span
                        layoutId="top-nav-indicator"
                        transition={SPRING_INDICATOR}
                        className="absolute bottom-0 left-2 right-2 h-[2px] rounded-full bg-[#7A1B33]"
                      />
                    )}
                  </>
                )}
              </NavLink>

              {/* 登记物品双入口下拉 */}
              <div className="relative flex h-14 items-center">
                <button
                  ref={registerBtnRef}
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={openMenu === "register"}
                  onClick={() => setOpenMenu((m) => (m === "register" ? null : "register"))}
                  className={cn(
                    "relative flex h-14 items-center gap-1 whitespace-nowrap px-2.5 text-[13.5px] transition-colors",
                    isRegisterActive
                      ? "font-semibold text-[#7A1B33]"
                      : "text-[#52525B] hover:text-[#18181B]",
                  )}
                >
                  <span>{t("登记物品", "Report")}</span>
                  <ChevronDown
                    className={cn(
                      "h-3.5 w-3.5 transition-transform",
                      openMenu === "register" && "rotate-180",
                    )}
                  />
                  {isRegisterActive && (
                    <m.span
                      layoutId="top-nav-indicator"
                      transition={SPRING_INDICATOR}
                      className="absolute bottom-0 left-2 right-2 h-[2px] rounded-full bg-[#7A1B33]"
                    />
                  )}
                </button>

                <AnimatePresence>
                  {openMenu === "register" && (
                    <m.div
                      initial={{ opacity: 0, y: -4, scale: 0.98 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: -4, scale: 0.98 }}
                      transition={{ duration: 0.15, ease: [0.22, 1, 0.36, 1] }}
                      role="menu"
                      aria-label={t("选择登记类型", "Choose Report Type")}
                      className="surface-elevated absolute left-0 top-[52px] z-40 w-64 rounded-xl border border-[#E6E6E4] bg-white p-1.5"
                    >
                      <Link
                        to="/?kind=lost"
                        role="menuitem"
                        aria-current={isRegisterActive && activeKind === "lost" ? "page" : undefined}
                        onClick={() => setOpenMenu(null)}
                        className={cn(
                          "flex items-start gap-2.5 rounded-lg px-3 py-2.5 transition-colors",
                          isRegisterActive && activeKind === "lost"
                            ? "bg-[#F9F0F2]"
                            : "hover:bg-[#F9F9F8]",
                        )}
                      >
                        <Package size={18} weight="duotone" className="mt-0.5 shrink-0 text-[#7A1B33]" />
                        <div>
                          <div className="text-[13px] font-medium text-[#18181B]">
                            {t("失物登记", "Report Lost Item")}
                          </div>
                          <div className="text-[11px] leading-4 text-[#71717A]">
                            {t("我丢了东西，发布线索排查", "Post lost clues to match")}
                          </div>
                        </div>
                      </Link>
                      <Link
                        to="/?kind=found"
                        role="menuitem"
                        aria-current={isRegisterActive && activeKind === "found" ? "page" : undefined}
                        onClick={() => setOpenMenu(null)}
                        className={cn(
                          "flex items-start gap-2.5 rounded-lg px-3 py-2.5 transition-colors",
                          isRegisterActive && activeKind === "found"
                            ? "bg-[#F9F0F2]"
                            : "hover:bg-[#F9F9F8]",
                        )}
                      >
                        <HandHeart size={18} weight="duotone" className="mt-0.5 shrink-0 text-[#7A1B33]" />
                        <div>
                          <div className="text-[13px] font-medium text-[#18181B]">
                            {t("拾物登记", "Report Found Item")}
                          </div>
                          <div className="text-[11px] leading-4 text-[#71717A]">
                            {t("我捡到东西，登记物品和拾取地点", "Report item details and pickup spot")}
                          </div>
                        </div>
                      </Link>
                    </m.div>
                  )}
                </AnimatePresence>
              </div>

              {personalLinks.map(({ to, current, label }) => (
                <Link
                  key={to}
                  to={to}
                  aria-current={current ? "page" : undefined}
                  className={cn(
                    "relative flex h-14 items-center whitespace-nowrap px-2.5 text-[13.5px] transition-colors",
                    current ? "font-semibold text-[#7A1B33]" : "text-[#52525B] hover:text-[#18181B]",
                  )}
                >
                  {label}
                  {current && (
                    <m.span
                      layoutId="top-nav-indicator"
                      transition={SPRING_INDICATOR}
                      className="absolute bottom-0 left-2 right-2 h-[2px] rounded-full bg-[#7A1B33]"
                    />
                  )}
                </Link>
              ))}
            </nav>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {/* 桌面更多菜单 */}
            <div className="relative hidden md:block">
              <button
                ref={courseBtnRef}
                type="button"
                aria-haspopup="menu"
                aria-expanded={openMenu === "course"}
                onClick={() => setOpenMenu((m) => (m === "course" ? null : "course"))}
                className={cn(
                  "flex h-8 items-center gap-1 whitespace-nowrap rounded-md px-2.5 text-xs transition-colors",
                  isMoreActive
                    ? "bg-[#F9F0F2] font-semibold text-[#7A1B33]"
                    : "text-[#52525B] hover:bg-[#F4F4F5] hover:text-[#18181B]",
                )}
              >
                <span>{t("更多", "More")}</span>
                <ChevronDown
                  className={cn(
                    "h-3.5 w-3.5 transition-transform",
                    openMenu === "course" && "rotate-180",
                  )}
                />
              </button>

              <AnimatePresence>
                {openMenu === "course" && (
                  <m.div
                    initial={{ opacity: 0, y: -4, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: -4, scale: 0.98 }}
                    transition={{ duration: 0.15, ease: [0.22, 1, 0.36, 1] }}
                    role="menu"
                    aria-label={t("更多入口", "More links")}
                    className="surface-elevated absolute right-0 top-10 z-40 w-52 rounded-xl border border-[#E6E6E4] bg-white p-1.5"
                  >
                    {renderMoreLinks(false)}
                  </m.div>
                )}
              </AnimatePresence>
            </div>

            <button
              type="button"
              onClick={toggleLocale}
              title={t("Switch to English", "切换为中文")}
              className="btn-secondary flex h-8 items-center gap-1 rounded-md px-2.5 text-xs font-medium"
            >
              <Globe className="h-3.5 w-3.5 text-[#7A1B33]" />
              <span>{locale === "zh" ? "EN" : "中文"}</span>
            </button>

            {accessRequired && (
              <button
                type="button"
                onClick={onLogout}
                className="btn-secondary flex h-8 items-center gap-1 rounded-md px-2.5 text-xs font-medium"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{t("退出", "Sign out")}</span>
              </button>
            )}

            {/* 移动端更多菜单 */}
            <div className="relative md:hidden">
              <button
                ref={mobileMoreBtnRef}
                type="button"
                aria-haspopup="menu"
                aria-label={t("打开更多菜单", "Open menu")}
                aria-expanded={openMenu === "mobileMore"}
                onClick={() => setOpenMenu((m) => (m === "mobileMore" ? null : "mobileMore"))}
                className="btn-secondary flex h-9 w-9 items-center justify-center rounded-md"
              >
                {openMenu === "mobileMore" ? (
                  <X className="h-4 w-4" />
                ) : (
                  <Menu className="h-4 w-4" />
                )}
              </button>

              <AnimatePresence>
                {openMenu === "mobileMore" && (
                  <m.div
                    initial={{ opacity: 0, y: -4, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: -4, scale: 0.98 }}
                    transition={{ duration: 0.15, ease: [0.22, 1, 0.36, 1] }}
                    role="menu"
                    aria-label={t("更多入口", "More links")}
                    className="surface-elevated absolute right-0 top-11 z-40 w-52 rounded-xl border border-[#E6E6E4] bg-white p-1.5"
                  >
                    {renderMoreLinks(true)}
                  </m.div>
                )}
              </AnimatePresence>
            </div>
          </div>
        </div>
      </header>

      {/* 主体：首页全宽色带交替，内页标准 1180px 留白版心 */}
      <main
        className={
          isFullBleed
            ? "flex-1"
            : "mx-auto w-full max-w-[1180px] flex-1 px-4 py-6 md:px-6 md:py-9"
        }
      >
        <PageTransition routeKey={location.pathname}>
          <Outlet />
        </PageTransition>
      </main>

      {/* 精简紧凑的深炭黑页脚 */}
      <footer className="border-t border-[#27272A] bg-[#18181B] text-[#D4D4D8]">
        <div className="mx-auto max-w-[1180px] px-4 py-5 md:px-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2.5">
              <img
                src="/assets/favicon.png"
                alt={t("荔园寻物通", "LiyuanFinder")}
                className="h-5 w-5 rounded"
              />
              <span className="text-sm font-semibold text-white">
                {t("荔园寻物通", "LiyuanFinder")}
              </span>
              <span className="text-xs text-[#71717A]">
                · {t("深圳大学失物招领", "SZU Lost & Found")}
              </span>
            </div>

            <nav aria-label={t("页脚导航", "Footer navigation")} className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-[#A1A1AA]">
              {footerLinks.map((item) => (
                <Link key={item.to} to={item.to} className="transition-colors hover:text-white">
                  {item.label}
                </Link>
              ))}
            </nav>

            <div className="flex flex-wrap items-center gap-4 text-xs text-[#A1A1AA]">
              <a
                href="https://github.com/QintaoLi/LiyuanFinder"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 transition-colors hover:text-white"
              >
                <Github className="h-3.5 w-3.5" />
                <span>GitHub</span>
              </a>
              <a
                href="mailto:hi.coopertian@gmail.com"
                className="inline-flex items-center gap-1.5 transition-colors hover:text-white"
              >
                <Mail className="h-3.5 w-3.5" />
                <span>hi.coopertian@gmail.com</span>
              </a>
            </div>
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[#27272A] pt-3.5 text-[11px] text-[#71717A]">
            <span>
              {t(
                "公开信息不含联系方式与验证答案；归属以线下人工核验为准。",
                "Contact details and verification answers stay private; final handover requires in-person staff review.",
              )}
            </span>
            <span className="font-mono tabular-nums">
              LiyuanFinder · {dataMode === "test" ? "TEST" : "PROD"}
            </span>
          </div>
        </div>
      </footer>

      {/* 移动端登记二选一弹层（让失主与拾取者在 390px 任意页面都能直达） */}
      <AnimatePresence>
        {mobileRegisterSheet && (
          <div
            className="fixed inset-0 z-50 flex items-end md:hidden"
            role="dialog"
            aria-modal="true"
            aria-label={t("选择登记类型", "Choose Report Type")}
            aria-labelledby="mobile-report-title"
          >
            <m.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => {
                setMobileRegisterSheet(false);
                mobileRegisterBtnRef.current?.focus();
              }}
              className="fixed inset-0 bg-[#18181B]/40"
            />
            <m.div
              initial={{ y: "100%" }}
              animate={{ y: 0 }}
              exit={{ y: "100%" }}
              transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
              className="pb-safe relative z-10 w-full rounded-t-2xl border-t border-[#E6E6E4] bg-white px-4 pt-2.5 pb-5 shadow-2xl"
            >
              <div className="mx-auto mb-3 h-1 w-9 rounded-full bg-[#E6E6E4]" aria-hidden />
              <div className="mb-3 flex items-center justify-between">
                <span id="mobile-report-title" className="text-sm font-semibold text-[#18181B]">
                  {t("选择登记类型", "Choose Report Type")}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setMobileRegisterSheet(false);
                    mobileRegisterBtnRef.current?.focus();
                  }}
                  aria-label={t("关闭", "Close")}
                  className="flex h-9 w-9 items-center justify-center rounded-md text-[#71717A] hover:bg-[#F4F4F5]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="space-y-2.5">
                <Link
                  ref={sheetFirstLinkRef}
                  to="/?kind=lost"
                  onClick={() => setMobileRegisterSheet(false)}
                  className="flex min-h-[56px] items-center gap-3 rounded-lg bg-[#7A1B33] px-4 py-3 text-white"
                >
                  <Package size={22} weight="duotone" className="shrink-0" />
                  <div>
                    <div className="text-sm font-semibold">{t("我丢了东西（失物登记）", "I Lost Something")}</div>
                    <div className="text-xs text-white/80">
                      {t("发布遗失线索，自动比对相似拾物", "Post lost clues and find matches")}
                    </div>
                  </div>
                </Link>
                <Link
                  to="/?kind=found"
                  onClick={() => setMobileRegisterSheet(false)}
                  className="flex min-h-[56px] items-center gap-3 rounded-lg border border-[#E6E6E4] bg-white px-4 py-3 text-[#18181B]"
                >
                  <HandHeart size={22} weight="duotone" className="shrink-0 text-[#7A1B33]" />
                  <div>
                    <div className="text-sm font-semibold">{t("我捡到东西（拾物登记）", "I Found Something")}</div>
                    <div className="text-xs text-[#71717A]">
                      {t("登记物品特征和拾取地点", "Report the item and where you found it")}
                    </div>
                  </div>
                </Link>
              </div>
            </m.div>
          </div>
        )}
      </AnimatePresence>

      {/* 移动端底部导航 */}
      <nav
        aria-label={t("移动底部导航", "Mobile navigation")}
        className="pb-safe fixed bottom-0 left-0 right-0 z-30 grid grid-cols-5 border-t border-[#E6E6E4] bg-white/95 backdrop-blur-md md:hidden"
      >
        <Link
          to="/"
          aria-current={isHomeActive ? "page" : undefined}
          className={cn(
            "relative flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] transition-colors",
            isHomeActive ? "font-semibold text-[#7A1B33]" : "text-[#71717A]",
          )}
        >
          {isHomeActive && <span className="absolute top-0 h-[2px] w-6 rounded-full bg-[#7A1B33]" aria-hidden />}
          <Home className="h-[18px] w-[18px]" />
          <span>{t("首页", "Home")}</span>
        </Link>

        <NavLink
          to="/items"
          className={({ isActive }) =>
            cn(
              "relative flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] transition-colors",
              isActive ? "font-semibold text-[#7A1B33]" : "text-[#71717A]",
            )
          }
        >
          {({ isActive }) => (
            <>
              {isActive && <span className="absolute top-0 h-[2px] w-6 rounded-full bg-[#7A1B33]" aria-hidden />}
              <Search className="h-[18px] w-[18px]" />
              <span>{t("档案", "Archive")}</span>
            </>
          )}
        </NavLink>

        <button
          ref={mobileRegisterBtnRef}
          type="button"
          onClick={() => setMobileRegisterSheet(true)}
          aria-haspopup="dialog"
          aria-expanded={mobileRegisterSheet}
          className={cn(
            "relative flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] transition-colors",
            (isRegisterActive && !isHomeActive) || mobileRegisterSheet
              ? "font-semibold text-[#7A1B33]"
              : "text-[#71717A]",
          )}
        >
          {((isRegisterActive && !isHomeActive) || mobileRegisterSheet) && (
            <span className="absolute top-0 h-[2px] w-6 rounded-full bg-[#7A1B33]" aria-hidden />
          )}
          <PlusCircle className="h-[18px] w-[18px]" />
          <span>{t("登记", "Report")}</span>
        </button>

        {personalLinks.map(({ to, current, label, Icon }) => (
          <Link
            key={to}
            to={to}
            aria-current={current ? "page" : undefined}
            className={cn(
              "relative flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] transition-colors",
              current ? "font-semibold text-[#7A1B33]" : "text-[#71717A]",
            )}
          >
            {current && <span className="absolute top-0 h-[2px] w-6 rounded-full bg-[#7A1B33]" aria-hidden />}
            <Icon className="h-[18px] w-[18px]" />
            <span>{label}</span>
          </Link>
        ))}
      </nav>
    </div>
  );
}
