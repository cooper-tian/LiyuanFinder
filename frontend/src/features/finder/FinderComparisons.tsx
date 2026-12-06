import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useI18n } from "@/shared/i18n";
import type { BoardItem } from "./FinderBoard";
import { finder, type Task } from "./finder";

interface Comparison extends BoardItem {
  score: number;
  coverage: number;
  matched: boolean;
  recommended: boolean;
  evidence: string[];
  conflicts: string[];
}

const pageSize = 12;
const button = "btn-secondary rounded-lg px-3 py-1.5 text-xs disabled:opacity-40";

export function FinderComparisons({ task, demo }: { task: Task; demo: boolean }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const { id, match_count: matchCount } = task;
  const previousMatchCount = useRef(matchCount);
  const query = useQuery({
    queryKey: ["finder-comparisons", demo, id, page],
    queryFn: () => finder<{ items: Comparison[]; total: number }>(
      `/tasks/${encodeURIComponent(id)}/comparisons?demo=${demo}&offset=${page * pageSize}&limit=${pageSize}`,
    ),
    refetchOnMount: "always",
    refetchOnWindowFocus: true,
  });

  useEffect(() => {
    if (previousMatchCount.current === matchCount) return;
    previousMatchCount.current = matchCount;
    void queryClient.invalidateQueries({ queryKey: ["finder-comparisons", demo, id] });
  }, [demo, id, matchCount, queryClient]);

  return (
    <section id="finder-comparisons" tabIndex={-1} className="scroll-mt-16 space-y-3 border-t border-border px-5 py-4 md:px-6" data-testid="finder-comparisons">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">{t("全部拾物对比", "Compare All Found Items")}</h3>
        <button type="button" className={button} disabled={query.isFetching} onClick={() => void query.refetch()}>
          {query.isFetching ? t("更新中…", "Refreshing…") : t("刷新对比", "Refresh Scores")}
        </button>
      </div>
      <p className="text-xs text-ink-secondary">{t("按这条寻物任务的相似度排序。低分和有冲突的记录也会列出，分数仅供核对。", "Sorted by similarity to this task. Low scores and conflicts are included for review.")}</p>
      {query.isPending && <p role="status" className="text-sm">{t("正在对比登记…", "Comparing reports…")}</p>}
      {query.isError && <p role="alert" className="text-sm text-danger">{t("对比加载失败，请重试。", "Comparison failed to load. Try again.")}</p>}
      {query.data && (
        <>
          <p className="text-xs text-ink-muted">{t(`共 ${query.data.total} 条`, `${query.data.total} report(s)`)}</p>
          <ul className="divide-y divide-border">
            {query.data.items.map((item) => {
              const candidate = task.candidates.some(({ found_id }) => found_id === item.id);
              return (
                <li key={item.id} className="flex items-start justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="break-words text-sm font-medium text-ink">{item.title}</p>
                    <p className="mt-1 text-xs text-ink-secondary">{[item.category, item.campus].filter(Boolean).join(" · ")}</p>
                    <p className="mt-1 text-xs leading-5 text-ink-secondary">{[...item.conflicts, ...item.evidence].slice(0, 2).join(" · ") || t("线索较少，暂无法判断。", "Too little information to compare.")}</p>
                    {candidate ? (
                      <a className="mt-1 inline-block text-xs text-primary underline" href={"#finder-candidate-" + item.id}>{t("查看候选详情", "View candidate")}</a>
                    ) : (
                      <p className="mt-1 text-xs text-ink-muted">{item.matched
                        ? t("已自动列为候选", "Automatic candidate")
                        : item.recommended ? t("可优先核对", "Worth checking")
                        : t("未纳入自动候选", "Outside automatic candidates")}</p>
                    )}
                  </div>
                  <div className="shrink-0 text-right tabular-nums">
                    <p className="text-sm font-semibold text-primary">{Math.round(item.score)} / 100</p>
                    <p className="mt-1 text-xs text-ink-muted">{t("证据", "Evidence")} {Math.round(item.coverage * 100)}%</p>
                  </div>
                </li>
              );
            })}
          </ul>
          {(page > 0 || query.data.total > pageSize) && (
            <div className="flex gap-2">
              <button type="button" className={button} disabled={page === 0} onClick={() => setPage(page - 1)}>{t("上一页", "Previous")}</button>
              <button type="button" className={button} disabled={(page + 1) * pageSize >= query.data.total} onClick={() => setPage(page + 1)}>{t("下一页", "Next")}</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
