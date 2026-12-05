import { useEffect, useRef, useState } from "react";
import { AnimatePresence, m } from "motion/react";
import {
  X,
  MapPin,
  Clock,
  Tag,
  ArrowRight,
  ShieldCheck,
  Languages,
  AlertCircle,
} from "lucide-react";
import { Link } from "react-router-dom";
import type { PublicItem } from "@/shared/api/types";
import { CategoryPlaceholder } from "@/shared/components/CategoryPlaceholder";
import { EASE_OUT_EXPO } from "@/shared/components/MotionPrimitives";
import { useI18n } from "@/shared/i18n";
import { useItemTranslation } from "@/shared/i18n/useItemTranslation";
import { formatEventTime } from "@/shared/lib/format";

interface ItemDetailDrawerProps {
  item: PublicItem | null;
  onClose: () => void;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function ItemDetailDrawer({ item, onClose }: ItemDetailDrawerProps) {
  const {
    t,
    categoryLabel,
    subcategoryLabel,
    colorLabel,
    statusLabel,
    itemDisplayInfo,
    itemLocation,
  } = useI18n();
  const {
    canTranslate,
    isPending,
    showTranslated,
    translatedDescription,
    errorMsg,
    toggleTranslate,
  } = useItemTranslation(item);

  const [imgFailed, setImgFailed] = useState(false);
  const panelRef = useRef<HTMLElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setImgFailed(false);
  }, [item?.id]);

  // 无障碍焦点管理：打开时移入抽屉、Tab 限制在抽屉内、Esc 或关闭后归还触发元素焦点
  useEffect(() => {
    if (!item) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;

    const raf = window.requestAnimationFrame(() => {
      closeBtnRef.current?.focus();
    });

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === "Tab" && panelRef.current) {
        const focusables = Array.from(
          panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("keydown", onKeyDown);
      previousFocusRef.current?.focus?.();
    };
  }, [item, onClose]);

  const display = item
    ? itemDisplayInfo(item, showTranslated ? translatedDescription : "")
    : null;
  const placeText = itemLocation(item?.location);
  const typeLabel =
    item?.type === "lost" ? t("失物登记", "LOST REPORT") : t("拾物招领", "FOUND ITEM");
  const timeLabel = item?.type === "lost" ? t("丢失时间", "Time Lost") : t("拾到时间", "Time Found");
  const fullDesc = showTranslated ? translatedDescription : item?.description || "";
  const isOpen = item?.status === "open";
  const hasPhoto = Boolean((item?.image_url || item?.thumb_url) && !imgFailed);

  return (
    <AnimatePresence>
      {item && display && (
        <div
          className="fixed inset-0 z-50 flex justify-end"
          role="dialog"
          aria-modal="true"
          aria-labelledby="item-drawer-title"
        >
          <m.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#18181B]/35"
          />

          <m.aside
            ref={panelRef}
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ duration: 0.26, ease: EASE_OUT_EXPO }}
            className="relative z-10 flex h-full w-full max-w-[468px] flex-col border-l border-[#E6E6E4] bg-white shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-[#E6E6E4] px-6 py-4">
              <div className="flex items-center gap-2.5">
                <span className="text-[11px] font-semibold uppercase tracking-[0.1em] text-[#7A1B33]">
                  {typeLabel}
                </span>
                <span className="text-[#E6E6E4]">/</span>
                <span className="font-mono text-xs font-medium text-[#52525B] tabular-nums">
                  {item.id}
                </span>
              </div>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={onClose}
                aria-label={t("关闭详情", "Close details")}
                className="flex h-10 w-10 items-center justify-center rounded-md text-[#71717A] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
              <div className="h-48 overflow-hidden rounded-lg border border-[#E6E6E4] bg-[#F4F4F5]">
                {hasPhoto ? (
                  <img
                    src={item.image_url || item.thumb_url}
                    alt={display.headline}
                    onError={() => setImgFailed(true)}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <CategoryPlaceholder
                    category={item.category}
                    subcategory={item.subcategory}
                    size="lg"
                  />
                )}
              </div>

              <div>
                <div className="flex items-start justify-between gap-3">
                  <h2
                    id="item-drawer-title"
                    className="text-lg font-semibold leading-snug tracking-[-0.02em] text-[#18181B]"
                  >
                    {display.headline}
                  </h2>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      item.status === "returned"
                        ? "border-[#CBE4D6] bg-[#EDF5F0] text-[#266A4A]"
                        : item.status === "open"
                          ? "border-[#E6C7CF] bg-[#F9F0F2] text-[#7A1B33]"
                          : "border-[#E6E6E4] bg-[#F4F4F5] text-[#71717A]"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        item.status === "returned"
                          ? "bg-[#266A4A]"
                          : item.status === "open"
                            ? "bg-[#7A1B33]"
                            : "bg-[#A1A1AA]"
                      }`}
                    />
                    {statusLabel(item.status, item.type)}
                  </span>
                </div>

                {/* 原文与结构化信息存在明显差异时显式提醒人工核对 */}
                {(display.hasTagMismatch || display.locationNote) && (
                  <div className="mt-3 flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs leading-5 text-amber-900">
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                    <div className="space-y-0.5">
                      {display.hasTagMismatch && (
                        <div>
                          {t(
                            `请核对：系统自动归类为「${display.systemTag}」，请以登记原文为准。`,
                            `Note: System tagged as "${display.systemTag}". Please rely on the original description.`,
                          )}
                        </div>
                      )}
                      {display.locationNote && <div>{display.locationNote}</div>}
                    </div>
                  </div>
                )}

                {fullDesc && (
                  <div className="mt-4 space-y-2">
                    <div className="text-[11px] font-semibold uppercase tracking-[0.08em] text-[#71717A]">
                      {t("登记原文", "Original Description")}
                    </div>
                    <p className="rounded-md border border-[#EFEFEF] bg-[#FAFAFA] px-3.5 py-2.5 text-sm leading-[1.6] text-[#18181B]">
                      {fullDesc}
                    </p>
                    {canTranslate && (
                      <div className="flex items-center gap-3">
                        <button
                          type="button"
                          disabled={isPending}
                          onClick={toggleTranslate}
                          className="inline-flex min-h-[34px] items-center gap-1.5 rounded-md border border-[#E6E6E4] bg-[#F9F9F8] px-3 py-1 text-xs font-medium text-[#7A1B33] transition-colors hover:border-[#E6C6CF] hover:bg-[#FBF4F6] disabled:opacity-50"
                        >
                          <Languages className="h-3.5 w-3.5" />
                          {isPending
                            ? "Translating..."
                            : showTranslated
                              ? "Show original Chinese"
                              : "Translate description"}
                        </button>
                        {showTranslated && (
                          <span className="text-[11px] text-[#71717A]">AI translated</span>
                        )}
                      </div>
                    )}
                    {errorMsg && <p className="text-xs text-[#B42318]">{errorMsg}</p>}
                  </div>
                )}
              </div>

              <dl className="divide-y divide-[#EFEFEF] rounded-lg border border-[#E6E6E4] bg-[#FAFAFA] text-sm">
                <div className="flex items-start justify-between gap-4 px-4 py-3">
                  <dt className="flex shrink-0 items-center gap-2 text-xs text-[#71717A]">
                    <MapPin className="h-3.5 w-3.5" />
                    {t("登记地点", "Recorded Location")}
                  </dt>
                  <dd className="text-right text-[13px] font-medium text-[#18181B]">
                    {placeText}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-4 px-4 py-3">
                  <dt className="flex shrink-0 items-center gap-2 text-xs text-[#71717A]">
                    <Clock className="h-3.5 w-3.5" />
                    {timeLabel}
                  </dt>
                  <dd className="font-mono text-[13px] font-medium text-[#18181B] tabular-nums">
                    {formatEventTime(item.event_time)}
                  </dd>
                </div>
                <div className="flex items-start justify-between gap-4 px-4 py-3">
                  <dt className="flex shrink-0 items-center gap-2 text-xs text-[#71717A]">
                    <Tag className="h-3.5 w-3.5" />
                    {t("识别类别 / 特征", "Tagged Category / Details")}
                  </dt>
                  <dd className="text-right text-[13px] font-medium text-[#18181B]">
                    {[
                      categoryLabel(item.category),
                      subcategoryLabel(item.subcategory),
                      colorLabel(item.color),
                      item.brand,
                    ]
                      .filter(Boolean)
                      .join(" · ") || "—"}
                  </dd>
                </div>
              </dl>

              <div className="flex items-start gap-2.5 rounded-md border border-[#E6E6E4] bg-[#F9F9F8] px-3.5 py-3 text-xs leading-5 text-[#52525B]">
                <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#7A1B33]" />
                <span>
                  {t(
                    "联系方式与隐藏验证答案不对外展示。提交认领后需由校园工作人员线下核验归属并完成交接。",
                    "Contact details and verification answers are kept private. Ownership is confirmed in person by campus staff.",
                  )}
                </span>
              </div>
            </div>

            <div className="pb-safe flex items-center gap-2.5 border-t border-[#E6E6E4] bg-[#FAFAFA] px-6 py-4">
              {isOpen && item.type === "found" ? (
                <>
                  <Link
                    to={`/matching?type=found&itemId=${encodeURIComponent(item.id)}`}
                    onClick={onClose}
                    className="btn-secondary flex min-h-[44px] flex-1 items-center justify-center rounded-md text-xs font-medium"
                  >
                    {t("查找相似失物", "Find Lost Matches")}
                  </Link>
                  <Link
                    to={`/claim?itemId=${encodeURIComponent(item.id)}`}
                    onClick={onClose}
                    className="btn-primary flex min-h-[44px] flex-[1.4] items-center justify-center gap-1.5 rounded-md text-xs font-medium"
                  >
                    {t("这是我的物品，去核验", "This is Mine · Verify")}
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </>
              ) : isOpen && item.type === "lost" ? (
                <>
                  <Link
                    to="/items"
                    onClick={onClose}
                    className="btn-secondary flex min-h-[44px] flex-1 items-center justify-center rounded-md text-xs font-medium"
                  >
                    {t("浏览物品大厅", "Browse Hall")}
                  </Link>
                  <Link
                    to={`/matching?type=lost&itemId=${encodeURIComponent(item.id)}`}
                    onClick={onClose}
                    className="btn-primary flex min-h-[44px] flex-[1.4] items-center justify-center gap-1.5 rounded-md text-xs font-medium"
                  >
                    {t("查看相似拾物", "Find Similar Found Items")}
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </>
              ) : (
                <Link
                  to="/items"
                  onClick={onClose}
                  className="btn-obsidian flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-md text-xs font-medium"
                >
                  {t(
                    `该记录已${statusLabel(item.status, item.type)} · 返回物品大厅`,
                    `Record ${statusLabel(item.status, item.type)} · Back to Directory`,
                  )}
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              )}
            </div>
          </m.aside>
        </div>
      )}
    </AnimatePresence>
  );
}
