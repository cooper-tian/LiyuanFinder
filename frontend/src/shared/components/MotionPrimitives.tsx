import type { PointerEvent, ReactNode } from "react";
import { m } from "motion/react";
import { Link, type LinkProps } from "react-router-dom";

export const EASE_OUT_EXPO = [0.22, 1, 0.36, 1] as const;

export const SPRING_INDICATOR = {
  type: "spring" as const,
  stiffness: 440,
  damping: 34,
  mass: 0.85,
};

/** 路由级页面入场过渡：轻量 6px 上浮 + 淡入，不阻塞交互 */
export function PageTransition({
  routeKey,
  children,
}: {
  routeKey: string;
  children: ReactNode;
}) {
  return (
    <m.div
      key={routeKey}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: EASE_OUT_EXPO }}
    >
      {children}
    </m.div>
  );
}

/** 鼠标跟随环境微光卡片链接（直接更新 CSS 变量，零 React 重渲染） */
export function SpotlightLink({
  className = "",
  onPointerMove,
  children,
  ...rest
}: LinkProps) {
  function handlePointerMove(e: PointerEvent<HTMLAnchorElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty("--mx", `${e.clientX - rect.left}px`);
    e.currentTarget.style.setProperty("--my", `${e.clientY - rect.top}px`);
    onPointerMove?.(e);
  }

  return (
    <Link
      {...rest}
      onPointerMove={handlePointerMove}
      className={`spotlight-card ${className}`}
    >
      {children}
    </Link>
  );
}

/** 列表卡片轻盈梯次入场（上限 180ms，避免拖沓） */
export function StaggerCard({
  index,
  children,
}: {
  index: number;
  children: ReactNode;
}) {
  return (
    <m.div
      initial={{ opacity: 0, y: 7 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: 0.22,
        delay: Math.min(index * 0.03, 0.18),
        ease: EASE_OUT_EXPO,
      }}
    >
      {children}
    </m.div>
  );
}

/** 折叠面板平滑展开/收起（CSS Grid 0fr -> 1fr，零布局抖动且绝对稳定） */
export function SmoothCollapse({
  open,
  children,
}: {
  open: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={`grid transition-[grid-template-rows,opacity] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] ${
        open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
      }`}
    >
      <div className="overflow-hidden">{children}</div>
    </div>
  );
}
