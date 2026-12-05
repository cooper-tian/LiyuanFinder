import { useState } from "react";
import { MapPin, Clock, ArrowRight, Languages } from "lucide-react";
import { Link } from "react-router-dom";
import type { PublicItem } from "@/shared/api/types";
import { CategoryPlaceholder } from "@/shared/components/CategoryPlaceholder";
import { useI18n } from "@/shared/i18n";
import { useItemTranslation } from "@/shared/i18n/useItemTranslation";
import { formatEventTime } from "@/shared/lib/format";

interface ItemCardProps {
  item: PublicItem;
  relevance?: number | null;
  /** 仅在明确关键词检索时展示匹配提示，普通浏览不展示无意义的「相关度 1」 */
  showRelevance?: boolean;
  onSelect?: (item: PublicItem) => void;
}

function statusDotClass(
  status?: string,
  itemType?: string,
): { dotClass: string; textClass: string } {
  switch (status) {
    case "returned":
      return { dotClass: "bg-[#266A4A]", textClass: "text-[#266A4A]" };
    case "revoked":
    case "merged":
      return { dotClass: "bg-[#A1A1AA]", textClass: "text-[#71717A]" };
    default:
      return itemType === "lost"
        ? { dotClass: "bg-[#B45309]", textClass: "text-[#92400E]" }
        : { dotClass: "bg-[#7A1B33]", textClass: "text-[#52525B]" };
  }
}

export function ItemCard({
  item,
  relevance,
  showRelevance = false,
  onSelect,
}: ItemCardProps) {
  const { t, statusLabel, itemDisplayInfo, itemLocation } = useI18n();
  const [imgFailed, setImgFailed] = useState(false);

  const {
    canTranslate,
    isPending,
    showTranslated,
    translatedDescription,
    toggleTranslate,
  } = useItemTranslation(item);

  const display = itemDisplayInfo(item, showTranslated ? translatedDescription : "");
  const statusStyle = statusDotClass(item.status, item.type);
  const placeText = itemLocation(item.location);
  const typeLabel = item.type === "lost" ? t("失物", "Lost") : t("拾物", "Found");
  const timeLabel = item.type === "lost" ? t("丢失", "Lost") : t("拾到", "Found");
  const hasPhoto = Boolean(item.thumb_url && !imgFailed);

  return (
    <article className="surface-card-hover flex flex-col overflow-hidden rounded-lg border border-[#E6E6E4] bg-white">
      <div
        role={onSelect ? "button" : undefined}
        tabIndex={onSelect ? 0 : undefined}
        aria-label={onSelect ? `${typeLabel} ${item.id} ${display.headline}` : undefined}
        onClick={() => onSelect?.(item)}
        onKeyDown={(e) => {
          if (onSelect && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            onSelect(item);
          }
        }}
        className={`grid flex-1 ${
          hasPhoto ? "grid-cols-[96px_1fr]" : "grid-cols-[74px_1fr]"
        } ${onSelect ? "cursor-pointer text-left" : ""}`}
      >
        <div className="min-h-[144px] border-r border-[#EFEFEF] bg-[#F4F4F5]">
          {hasPhoto ? (
            <img
              src={item.thumb_url}
              alt={display.headline}
              loading="lazy"
              onError={() => setImgFailed(true)}
              className="h-full w-full object-cover"
            />
          ) : (
            <CategoryPlaceholder
              category={item.category}
              subcategory={item.subcategory}
              size="sm"
            />
          )}
        </div>

        <div className="flex min-w-0 flex-col justify-between p-3.5">
          <div>
            <div className="flex items-start justify-between gap-2">
              <h3 className="line-clamp-1 text-[15px] font-semibold leading-snug tracking-[-0.01em] text-[#18181B]">
                {display.headline}
              </h3>
              <span
                className={`mt-0.5 inline-flex shrink-0 items-center gap-1.5 text-[11px] font-medium ${statusStyle.textClass}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${statusStyle.dotClass}`} />
                {statusLabel(item.status, item.type)}
              </span>
            </div>

            {display.hasTagMismatch && display.systemTag && (
              <div className="mt-1">
                <span className="inline-block rounded border border-[#E6E6E4] bg-[#F9F9F8] px-1.5 py-0.5 text-[11px] text-[#71717A]">
                  {t(`识别类别：${display.systemTag}`, `Tagged: ${display.systemTag}`)}
                </span>
              </div>
            )}

            {display.summary && (
              <p className="mt-1.5 line-clamp-2 text-[13px] leading-[1.45] text-[#52525B]">
                {display.summary}
              </p>
            )}
          </div>

          <div className="mt-2.5 space-y-1 text-[12.5px] text-[#71717A]">
            <div className="flex items-center gap-1.5 truncate">
              <MapPin className="h-3.5 w-3.5 shrink-0 text-[#A1A1AA]" />
              <span className="truncate">{placeText}</span>
            </div>
            <div className="flex items-center gap-1.5 truncate tabular-nums">
              <Clock className="h-3.5 w-3.5 shrink-0 text-[#A1A1AA]" />
              <span className="truncate">
                {timeLabel} {formatEventTime(item.event_time)}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* 底部独立操作栏（避免与上方卡片点击区产生嵌套交互） */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#F0F0EE] bg-[#FAFAFA] px-3.5 py-2 text-xs">
        <span className="font-mono text-[12px] text-[#71717A] tabular-nums">
          <span
            className={
              item.type === "lost"
                ? "font-sans font-medium text-[#7A1B33]"
                : "font-sans font-medium text-[#52525B]"
            }
          >
            {typeLabel}
          </span>
          {" · "}
          {item.id}
          {showRelevance && typeof relevance === "number" && relevance > 1 && (
            <span className="ml-1.5 font-sans text-[11px] text-[#52525B]">
              · {t("关键词命中", "Keyword match")}
            </span>
          )}
        </span>

        <div className="flex items-center gap-3">
          {canTranslate && (
            <button
              type="button"
              disabled={isPending}
              onClick={toggleTranslate}
              className="inline-flex min-h-[28px] items-center gap-1 text-[11.5px] font-medium text-[#52525B] transition-colors hover:text-[#7A1B33] disabled:opacity-50"
            >
              <Languages className="h-3 w-3" />
              {isPending ? "..." : showTranslated ? "Original" : "Translate"}
            </button>
          )}

          {item.type === "found" && item.status === "open" ? (
            <>
              <Link
                to={`/matching?type=found&itemId=${encodeURIComponent(item.id)}`}
                className="text-xs text-[#52525B] transition-colors hover:text-[#18181B]"
              >
                {t("匹配", "Match")}
              </Link>
              <Link
                to={`/claim?itemId=${encodeURIComponent(item.id)}`}
                className="group/link inline-flex items-center gap-1 font-medium text-[#7A1B33] transition-colors hover:text-[#611327]"
              >
                {t("去认领", "Claim")}
                <ArrowRight className="h-3 w-3 transition-transform duration-150 group-hover/link:translate-x-0.5" />
              </Link>
            </>
          ) : item.type === "lost" && item.status === "open" ? (
            <Link
              to={`/matching?type=lost&itemId=${encodeURIComponent(item.id)}`}
              className="group/link inline-flex items-center gap-1 font-medium text-[#7A1B33] transition-colors hover:text-[#611327]"
            >
              {t("找相似拾物", "Find Matches")}
              <ArrowRight className="h-3 w-3 transition-transform duration-150 group-hover/link:translate-x-0.5" />
            </Link>
          ) : (
            <button
              type="button"
              onClick={() => onSelect?.(item)}
              className="text-xs text-[#52525B] transition-colors hover:text-[#18181B]"
            >
              {t("查看详情", "Details")}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
