import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { useI18n } from "@/shared/i18n";
import { finder, formatTime, type Kind } from "./finder";

export interface BoardItem {
  id: string;
  title: string;
  category: string;
  campus: string;
  created_at: string;
}

const pageSize = 12;
const button = "btn-secondary rounded-lg px-3 py-2 text-sm disabled:opacity-40";

export function FinderBoard() {
  const { t } = useI18n();
  const [kind, setKind] = useState<Kind>("found");
  const [page, setPage] = useState(0);
  const query = useQuery({
    queryKey: ["finder-board", kind, page],
    queryFn: () => finder<{ items: BoardItem[]; has_more: boolean }>(
      `/board?kind=${kind}&offset=${page * pageSize}&limit=${pageSize}`,
    ),
  });

  function selectKind(next: Kind) {
    setKind(next);
    setPage(0);
  }

  return (
    <div className="space-y-5" data-testid="finder-board">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl font-semibold text-ink">{t("物品广场", "Item Board")}</h1>
          <p className="mt-2 text-sm text-ink-secondary">{t("浏览同学的新登记，或在「我的寻物」查看与你物品的相似度。", "Browse new reports or compare them with your item in My Searches.")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link className={button} to="/?kind=lost">{t("登记失物", "Report Lost")}</Link>
          <Link className={button} to="/?kind=found">{t("登记拾物", "Report Found")}</Link>
          <Link className={button} to="/?view=tasks">{t("我的寻物", "My Searches")}</Link>
        </div>
      </header>
      <section className="lf-card space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex gap-2" role="group" aria-label={t("广场分类", "Board category")}>
            <button type="button" className={button} aria-pressed={kind === "found"} onClick={() => selectKind("found")}>{t("拾物", "Found")}</button>
            <button type="button" className={button} aria-pressed={kind === "lost"} onClick={() => selectKind("lost")}>{t("失物", "Lost")}</button>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={button} disabled={query.isFetching} onClick={() => void query.refetch()}>
              {query.isFetching ? t("更新中…", "Refreshing…") : t("刷新广场", "Refresh Board")}
            </button>
            <Link to="/items" className="text-sm text-primary underline-offset-4 hover:underline">{t("历史物品档案", "Item Archive")}</Link>
          </div>
        </div>
        {query.isPending && <p role="status">{t("正在加载登记…", "Loading reports…")}</p>}
        {query.isError && <p role="alert">{t("广场加载失败，请刷新重试。", "Could not load the board. Refresh to try again.")}</p>}
        {query.data?.items.length === 0 && <p className="py-6 text-sm text-ink-secondary">{t("暂时没有登记。", "No reports yet.")}</p>}
        {query.data && (
          <>
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {query.data.items.map((item) => (
                <li key={item.id} className="min-w-0 rounded-xl border border-border p-4">
                  <h2 className="break-words text-base font-semibold text-ink">{item.title}</h2>
                  <p className="mt-2 text-sm text-ink-secondary">{[item.category, item.campus, formatTime(item.created_at)].filter(Boolean).join(" · ")}</p>
                </li>
              ))}
            </ul>
            {(page > 0 || query.data.has_more) && (
              <div className="flex items-center gap-2">
                <button className={button} type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>{t("上一页", "Previous")}</button>
                <button className={button} type="button" disabled={!query.data.has_more} onClick={() => setPage(page + 1)}>{t("下一页", "Next")}</button>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
