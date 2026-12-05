import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest, ApiError } from "@/shared/api/client";
import { fetchBootstrap, itemsKeys } from "@/shared/api/queries";
import type { PublicItem } from "@/shared/api/types";
import { hasCJK, useI18n } from "@/shared/i18n";

export interface ItemTranslationData {
  item_id: string;
  target_lang: "en" | "zh";
  description: string;
  handover_location: string;
  cached: boolean;
}

/**
 * 按物品 type:id 严格隔离的按需翻译 Hook：
 * 持续挂载的抽屉切换物品时，绝不会把上一条记录的译文或加载态串显到新记录。
 */
export function useItemTranslation(item: PublicItem | null | undefined) {
  const { locale } = useI18n();
  const queryClient = useQueryClient();
  const itemKey = item ? `${item.type}:${item.id}` : "";

  const [shownByKey, setShownByKey] = useState<Record<string, boolean>>({});
  const [errorByKey, setErrorByKey] = useState<Record<string, string>>({});
  const [pendingKey, setPendingKey] = useState<string>("");

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
    staleTime: 60_000,
  });

  // 订阅当前物品的翻译缓存条目（enabled: false 仅做响应式读取，不自动发起网络请求）
  const { data: cached } = useQuery<ItemTranslationData | undefined>({
    queryKey: itemsKeys.translation(item?.type ?? "", item?.id ?? "", "en"),
    queryFn: () => Promise.resolve(undefined),
    enabled: false,
  });

  const llmConfigured = Boolean(bootstrap?.capabilities?.llm?.configured);

  const mutation = useMutation({
    mutationFn: async (target: { type: "lost" | "found"; id: string }) => {
      return apiRequest<ItemTranslationData>(
        `/api/items/${encodeURIComponent(target.type)}/${encodeURIComponent(target.id)}/translate?target_lang=en`,
        { method: "POST" },
      );
    },
    onSuccess: (data, target) => {
      if (data.item_id !== target.id) return;
      const targetKey = `${target.type}:${target.id}`;
      queryClient.setQueryData(itemsKeys.translation(target.type, target.id, "en"), data);
      setShownByKey((prev) => ({ ...prev, [targetKey]: true }));
      setErrorByKey((prev) => ({ ...prev, [targetKey]: "" }));
    },
    onError: (err, target) => {
      const targetKey = `${target.type}:${target.id}`;
      setErrorByKey((prev) => ({
        ...prev,
        [targetKey]:
          err instanceof ApiError ? err.message : "Translation unavailable right now.",
      }));
    },
    onSettled: (_data, _err, target) => {
      const targetKey = `${target.type}:${target.id}`;
      setPendingKey((curr) => (curr === targetKey ? "" : curr));
    },
  });

  const validCached = cached && item && cached.item_id === item.id ? cached : null;
  const canTranslate =
    locale === "en" &&
    Boolean(item?.id) &&
    hasCJK(item?.description) &&
    (llmConfigured || Boolean(validCached));

  const isPending = Boolean(itemKey && pendingKey === itemKey && mutation.isPending);
  const showTranslated =
    locale === "en" &&
    Boolean(itemKey && shownByKey[itemKey] && validCached?.description);

  function toggleTranslate() {
    if (!item || !canTranslate || isPending) return;
    if (validCached?.description) {
      setShownByKey((prev) => ({ ...prev, [itemKey]: !prev[itemKey] }));
      setErrorByKey((prev) => ({ ...prev, [itemKey]: "" }));
      return;
    }
    setPendingKey(itemKey);
    mutation.mutate({ type: item.type, id: item.id });
  }

  return {
    canTranslate,
    isPending,
    showTranslated,
    translatedDescription: showTranslated ? validCached?.description || "" : "",
    errorMsg: itemKey ? errorByKey[itemKey] || "" : "",
    toggleTranslate,
  };
}
