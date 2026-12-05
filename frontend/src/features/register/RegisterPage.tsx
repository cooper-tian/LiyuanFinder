import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Upload, X, ChevronDown, ChevronUp, Sparkles, RefreshCw } from "lucide-react";
import { CheckCircle } from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import { apiRequest, ApiError } from "@/shared/api/client";
import {
  fetchBootstrap,
  fetchItemDetail,
  invalidateAllItemQueries,
} from "@/shared/api/queries";
import type { PublicItem } from "@/shared/api/types";
import { useI18n } from "@/shared/i18n";
import { formatEventTime } from "@/shared/lib/format";
import { validateImageFile, validateVerificationPair } from "@/shared/lib/validation";

interface RegisterResponse {
  status: "registered" | "needs_more_info" | "duplicate_suspected";
  item?: PublicItem;
  questions?: string[];
  message?: string;
  duplicate_check?: {
    level?: string;
    top_score?: number;
    candidate_ids?: string[];
    candidates?: Array<{ item_id: string; score: number }>;
  };
}

interface UploadResponse {
  image_path: string;
  url: string;
  thumb_url: string;
}

export function RegisterPage({ kind }: { kind: "lost" | "found" }) {
  const queryClient = useQueryClient();
  const {
    locale,
    t,
    campusLabel,
    categoryLabel,
    subcategoryLabel,
    colorLabel,
    itemDisplayInfo,
    itemLocation,
  } = useI18n();
  const isEn = locale === "en";
  const isLost = kind === "lost";
  const label = isLost ? t("失物", "Lost Item") : t("拾物", "Found Item");

  const { data: bootstrap } = useQuery({
    queryKey: ["bootstrap"],
    queryFn: ({ signal }) => fetchBootstrap(signal),
  });

  const [text, setText] = useState("");
  const [handoverNote, setHandoverNote] = useState("");
  const [contactAlias, setContactAlias] = useState("");
  const [showStructured, setShowStructured] = useState(false);
  const [campus, setCampus] = useState("");
  const [category, setCategory] = useState("");
  const [place, setPlace] = useState("");
  const [eventTime, setEventTime] = useState("");

  const [verifyQuestion, setVerifyQuestion] = useState("");
  const [verifyAnswer, setVerifyAnswer] = useState("");

  const [uploadedImage, setUploadedImage] = useState<
    (UploadResponse & { fileName: string }) | null
  >(null);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [errorMsg, setErrorMsg] = useState("");
  const [followUpQuestions, setFollowUpQuestions] = useState<string[]>([]);
  const [duplicateState, setDuplicateState] = useState<RegisterResponse["duplicate_check"] | null>(
    null,
  );
  const [duplicateDetails, setDuplicateDetails] = useState<PublicItem[]>([]);
  const [loadingDupDetails, setLoadingDupDetails] = useState(false);
  const [registeredItem, setRegisteredItem] = useState<PublicItem | null>(null);

  const campusRef = useRef<HTMLSelectElement>(null);
  const categoryRef = useRef<HTMLSelectElement>(null);
  const placeRef = useRef<HTMLInputElement>(null);
  const eventTimeRef = useRef<HTMLInputElement>(null);

  // 切换失物 / 拾物页面时清理上次提交回执与提示
  useEffect(() => {
    setRegisteredItem(null);
    setDuplicateState(null);
    setDuplicateDetails([]);
    setFollowUpQuestions([]);
    setErrorMsg("");
  }, [kind]);

  const combinedPublicText =
    !isLost && handoverNote.trim() && !text.includes(handoverNote.trim())
      ? `${text.trim()}；现存：${handoverNote.trim()}`
      : text.trim();

  const verifyProblems = !isLost
    ? validateVerificationPair(verifyQuestion, verifyAnswer, combinedPublicText, isEn)
    : [];

  const exampleSentence = isLost
    ? t(
        "周一下午在粤海校区图书馆丢了黑色无线耳机，带透明保护壳。",
        "Lost black wireless earbuds with a clear case at Yuehai Library on Monday afternoon.",
      )
    : t(
        "今天上午在丽湖校区启明楼一楼捡到一个蓝色双肩背包。",
        "Found a blue backpack on 1F of Qiming Building, Lihu Campus this morning.",
      );

  async function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setErrorMsg("");

    const clientErr = validateImageFile(file, isEn);
    if (clientErr) {
      setErrorMsg(clientErr);
      e.target.value = "";
      return;
    }

    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await apiRequest<UploadResponse>("/api/media/upload", {
        method: "POST",
        body: form,
      });
      setUploadedImage({ ...res, fileName: file.name });
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : t("图片上传失败，请重试。", "Image upload failed."),
      );
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  }

  /** 同页展开查重候选记录详情，避免跳转大厅导致当前草稿丢失 */
  async function loadDuplicateCandidateDetails(ids: string[]) {
    const uniqueIds = Array.from(new Set(ids.filter(Boolean))).slice(0, 3);
    if (uniqueIds.length === 0) {
      setDuplicateDetails([]);
      return;
    }
    setLoadingDupDetails(true);
    try {
      const settled = await Promise.allSettled(
        uniqueIds.map((id) => fetchItemDetail(kind, id)),
      );
      const loaded = settled
        .filter((r): r is PromiseFulfilledResult<{ item: PublicItem }> => r.status === "fulfilled")
        .map((r) => r.value.item);
      setDuplicateDetails(loaded);
    } finally {
      setLoadingDupDetails(false);
    }
  }

  function focusFirstMissingStructuredField() {
    setShowStructured(true);
    window.requestAnimationFrame(() => {
      if (!campus) campusRef.current?.focus();
      else if (!category) categoryRef.current?.focus();
      else if (!place.trim()) placeRef.current?.focus();
      else if (!eventTime) eventTimeRef.current?.focus();
    });
  }

  async function submitRegistration(duplicateAcknowledged = false) {
    setErrorMsg("");
    setFollowUpQuestions([]);
    if (!text.trim()) {
      setErrorMsg(
        t(
          "请填写物品文字描述（包含物品特征、地点与大概时间）。",
          "Please describe the item, including appearance, location, and approximate time.",
        ),
      );
      return;
    }
    if (!isLost && verifyProblems.length > 0) {
      setErrorMsg(verifyProblems.join(" "));
      return;
    }

    setSubmitting(true);
    try {
      const body: Record<string, unknown> = {
        text: combinedPublicText,
        contact_alias: contactAlias.trim(),
        image_path: uploadedImage?.image_path || "",
        duplicate_acknowledged: duplicateAcknowledged,
      };
      if (campus) body.campus = campus;
      if (category) body.category = category;
      if (place.trim()) body.place = place.trim();
      if (eventTime) body.event_time = `${eventTime}:00+08:00`;
      if (!isLost && verifyQuestion.trim() && verifyAnswer.trim()) {
        body.verification_features = [
          { question: verifyQuestion.trim(), answer: verifyAnswer.trim() },
        ];
      }

      const res = await apiRequest<RegisterResponse>(`/api/items/${kind}`, {
        method: "POST",
        body: JSON.stringify(body),
      });

      if (res.status === "needs_more_info") {
        setFollowUpQuestions(
          res.questions || [
            t("请补充更完整的物品类别、地点与时间信息。", "Please add category, location, and time."),
          ],
        );
        setDuplicateState(null);
        setDuplicateDetails([]);
        focusFirstMissingStructuredField();
      } else if (res.status === "duplicate_suspected") {
        const dup = res.duplicate_check || {};
        setDuplicateState(dup);
        const ids =
          dup.candidate_ids && dup.candidate_ids.length > 0
            ? dup.candidate_ids
            : (dup.candidates || []).map((c) => c.item_id);
        void loadDuplicateCandidateDetails(ids);
      } else if (res.status === "registered" && res.item) {
        setRegisteredItem(res.item);
        setDuplicateState(null);
        setDuplicateDetails([]);
        setFollowUpQuestions([]);
        invalidateAllItemQueries(queryClient);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : t("提交失败，请稍后重试。", "Submission failed."),
      );
    } finally {
      setSubmitting(false);
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void submitRegistration(false);
  }

  function resetForm() {
    setText("");
    setHandoverNote("");
    setContactAlias("");
    setCampus("");
    setCategory("");
    setPlace("");
    setEventTime("");
    setVerifyQuestion("");
    setVerifyAnswer("");
    setUploadedImage(null);
    setRegisteredItem(null);
    setDuplicateState(null);
    setDuplicateDetails([]);
    setFollowUpQuestions([]);
    setErrorMsg("");
  }

  if (registeredItem) {
    const regDisplay = itemDisplayInfo(registeredItem);
    return (
      <div className="mx-auto max-w-2xl">
        <div className="rounded-xl border border-[#E6E6E4] bg-white p-6">
          <div className="flex items-center justify-between border-b border-[#E6E6E4] pb-4">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#EDF5F0]">
                <CheckCircle size={24} weight="duotone" className="text-[#266A4A]" />
              </div>
              <div>
                <h1 className="text-base font-semibold text-[#18181B]">
                  {t(`${label}登记回执`, `${label} Receipt`)}
                </h1>
                <p className="mt-0.5 text-xs text-[#71717A]">
                  {t("公开记录已保存，请记住下方编号便于后续查询或核验", "Saved. Keep this ID for matching or handover.")}
                </p>
              </div>
            </div>
            <span className="rounded border border-[#E6C7CF] bg-[#F9F0F2] px-2.5 py-1 font-mono text-xs font-semibold text-[#7A1B33] tabular-nums">
              {registeredItem.id}
            </span>
          </div>

          <dl className="mt-4 grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
            <div className="sm:col-span-2">
              <dt className="text-xs text-[#71717A]">{t("公开登记原文", "Public Description")}</dt>
              <dd className="mt-1 rounded-md border border-[#EFEFEF] bg-[#FAFAFA] px-3 py-2 text-[#18181B]">
                {registeredItem.description || "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-[#71717A]">{t("系统识别类别", "Recognized Category")}</dt>
              <dd className="mt-0.5 font-medium text-[#18181B]">
                {[
                  categoryLabel(registeredItem.category),
                  subcategoryLabel(registeredItem.subcategory),
                ]
                  .filter(Boolean)
                  .join(" · ") || "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-[#71717A]">{t("颜色与品牌", "Color & Brand")}</dt>
              <dd className="mt-0.5 font-medium text-[#18181B]">
                {[colorLabel(registeredItem.color), registeredItem.brand]
                  .filter(Boolean)
                  .join(" · ") || "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-[#71717A]">{t("登记地点", "Recorded Location")}</dt>
              <dd className="mt-0.5 font-medium text-[#18181B]">
                {itemLocation(registeredItem.location)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-[#71717A]">{t("发生时间", "Event Time")}</dt>
              <dd className="mt-0.5 font-mono font-medium text-[#18181B] tabular-nums">
                {formatEventTime(registeredItem.event_time)}
              </dd>
            </div>
          </dl>

          {regDisplay.hasTagMismatch && (
            <div className="mt-4 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900">
              {t(
                `提示：系统归类为「${regDisplay.systemTag}」，列表与匹配将同时展示你的登记原文供人工核对。`,
                `Note: System tagged as "${regDisplay.systemTag}". Listings will highlight your original text.`,
              )}
            </div>
          )}

          <div className="mt-6 flex flex-wrap gap-2.5 border-t border-[#E6E6E4] pt-4">
            <Link
              to={`/matching?type=${kind}&itemId=${encodeURIComponent(registeredItem.id)}`}
              className="btn-primary inline-flex min-h-[42px] items-center rounded-md px-4 text-xs font-medium"
            >
              {isLost
                ? t("立即查找相似拾物", "Find Matching Found Items")
                : t("立即查找相似失物", "Find Matching Lost Items")}
            </Link>
            <Link
              to="/items"
              className="btn-secondary inline-flex min-h-[42px] items-center rounded-md px-4 text-xs font-medium"
            >
              {t("返回物品大厅", "Back to Directory")}
            </Link>
            <button
              type="button"
              onClick={resetForm}
              className="min-h-[42px] rounded-md px-3 text-xs text-[#71717A] hover:text-[#18181B]"
            >
              {t("继续登记一件", "Report Another")}
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <div>
        <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] md:text-[24px]">
          {isLost ? t("失物登记", "Report Lost Item") : t("拾物登记", "Report Found Item")}
        </h1>
        <p className="mt-1 text-[13.5px] text-[#52525B]">
          {isLost
            ? t(
                "先用一句话描述遗失物品的公开特征，提交后可直接比对相似拾物。",
                "Describe the lost item in plain text to register it and match against found items.",
              )
            : t(
                "填写公开特征、拾到地点与目前保管线索；可留一道不公开的防冒领验证题。",
                "Log public details, where you found it, and where it is kept; optionally add a private quiz.",
              )}
        </p>
      </div>

      <form
        onSubmit={handleFormSubmit}
        className="divide-y divide-[#E6E6E4] rounded-xl border border-[#E6E6E4] bg-white"
      >
        <div className="space-y-3.5 p-5">
          <div className="space-y-1.5">
            <label htmlFor="register-desc" className="block text-sm font-medium text-[#18181B]">
              {isLost
                ? t("遗失物品描述（公开展示）", "Lost Item Description (Public)")
                : t("拾到物品描述（公开展示）", "Found Item Description (Public)")}{" "}
              <span className="text-[#B42318]">*</span>
            </label>
            <textarea
              id="register-desc"
              rows={4}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={exampleSentence}
              className="w-full rounded-md border border-[#E6E6E4] bg-white p-3 text-sm leading-6 text-[#18181B] outline-none transition-colors focus:border-[#7A1B33]"
            />
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#71717A]">
              <span>
                {t(
                  "建议写清颜色、品牌、在哪里及大概时间；隐蔽特征不要写进这里。",
                  "Include color, brand, spot, and approximate time; keep private clues out.",
                )}
              </span>
              <button
                type="button"
                onClick={() => setText(exampleSentence)}
                className="inline-flex items-center gap-1 font-medium text-[#7A1B33] hover:underline"
              >
                <Sparkles className="h-3 w-3" />
                {t("填入示例参考", "Use example")}
              </button>
            </div>
          </div>

          {/* 拾物专属：将「在哪里捡到」与「目前物品放在哪里」清楚分开 */}
          {!isLost && (
            <div className="space-y-1.5 rounded-lg border border-[#EFEFEF] bg-[#FAFAFA] p-3.5">
              <label htmlFor="handover-note" className="block text-xs font-semibold text-[#18181B]">
                {t(
                  "物品目前存放 / 交接位置（选填，将公开展示便于失主前往）",
                  "Current Storage / Handover Desk (Optional, public)",
                )}
              </label>
              <input
                id="handover-note"
                type="text"
                value={handoverNote}
                onChange={(e) => setHandoverNote(e.target.value)}
                placeholder={t(
                  "如：已交汇典楼一楼服务台 / 暂放启明楼物业前台",
                  "e.g. Left at Huidian Bldg 1F service desk",
                )}
                className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm text-[#18181B] outline-none focus:border-[#7A1B33]"
              />
              <p className="text-[11px] text-[#71717A]">
                {t(
                  "仅填写公共服务台或物业点，切勿留下私人宿舍门牌号或手机号。",
                  "List a public campus desk only; never enter personal dorm numbers or phone numbers.",
                )}
              </p>
            </div>
          )}

          <div>
            <button
              type="button"
              aria-expanded={showStructured}
              onClick={() => setShowStructured((v) => !v)}
              className="inline-flex min-h-[34px] items-center gap-1 text-xs font-medium text-[#7A1B33] hover:underline"
            >
              <span>
                {isLost
                  ? t("补充/核对结构化字段（校区、类别、丢失地点与时间）", "Specify structured fields (campus, category, spot, time)")
                  : t("补充/核对结构化字段（校区、类别、在哪里捡到、时间）", "Specify structured fields (campus, category, found spot, time)")}
              </span>
              {showStructured ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>

            {showStructured && (
              <div className="mt-3 grid grid-cols-1 gap-3 rounded-lg border border-[#E6E6E4] bg-[#F9F9F8] p-3.5 sm:grid-cols-2">
                <label className="space-y-1 text-xs text-[#52525B]">
                  <span>{t("校区", "Campus")}</span>
                  <select
                    ref={campusRef}
                    value={campus}
                    onChange={(e) => setCampus(e.target.value)}
                    className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                  >
                    <option value="">{t("自动从描述识别", "Auto-detect")}</option>
                    {(bootstrap?.campuses ?? []).map((c) => (
                      <option key={c} value={c}>
                        {campusLabel(c)}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1 text-xs text-[#52525B]">
                  <span>{t("物品类别", "Category")}</span>
                  <select
                    ref={categoryRef}
                    value={category}
                    onChange={(e) => setCategory(e.target.value)}
                    className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                  >
                    <option value="">{t("自动从描述识别", "Auto-detect")}</option>
                    {(bootstrap?.categories ?? []).map((c) => (
                      <option key={c} value={c}>
                        {categoryLabel(c)}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1 text-xs text-[#52525B]">
                  <span>
                    {isLost
                      ? t("在哪里丢失（楼宇 / 地点）", "Where lost (Building / Spot)")
                      : t("在哪里捡到（楼宇 / 地点）", "Where found (Building / Spot)")}
                  </span>
                  <input
                    ref={placeRef}
                    type="text"
                    value={place}
                    onChange={(e) => setPlace(e.target.value)}
                    placeholder={t("如：汇典楼 / 启明楼 / 致理楼", "e.g. Huidian Bldg / Qiming Bldg")}
                    className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                  />
                </label>

                <label className="space-y-1 text-xs text-[#52525B]">
                  <span>{isLost ? t("丢失时间", "Time Lost") : t("拾到时间", "Time Found")}</span>
                  <input
                    ref={eventTimeRef}
                    type="datetime-local"
                    value={eventTime}
                    onChange={(e) => setEventTime(e.target.value)}
                    className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-2.5 text-sm text-[#18181B]"
                  />
                </label>
              </div>
            )}
          </div>
        </div>

        <div className="space-y-4 p-5">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <label className="block text-sm font-medium text-[#18181B]">
                {t("实物照片（选填，将公开展示）", "Item Photo (Optional, public)")}
              </label>
              <span className="text-[11px] text-[#71717A]">
                {t("选图后立即上传生成缩略图 · JPG/PNG/WebP ≤ 10MB", "Uploads immediately on select · ≤ 10MB")}
              </span>
            </div>
            {uploadedImage ? (
              <div className="flex items-center gap-3 rounded-lg border border-[#E6E6E4] bg-[#FAFAFA] p-2.5">
                <img
                  src={uploadedImage.thumb_url}
                  alt={t("上传预览", "Upload preview")}
                  className="h-14 w-16 rounded object-cover"
                />
                <div className="min-w-0 flex-1 text-xs">
                  <div className="font-medium text-[#18181B]">{t("照片已就绪", "Photo ready")}</div>
                  <div className="truncate text-[#71717A]">{uploadedImage.fileName}</div>
                </div>
                <label className="btn-secondary inline-flex min-h-[34px] cursor-pointer items-center gap-1 rounded px-2.5 text-xs">
                  <RefreshCw className="h-3 w-3" />
                  <span>{t("更换", "Replace")}</span>
                  <input
                    type="file"
                    accept=".jpg,.jpeg,.png,.webp"
                    onChange={handleFileChange}
                    disabled={uploading}
                    className="hidden"
                  />
                </label>
                <button
                  type="button"
                  aria-label={t("移除照片", "Remove photo")}
                  onClick={() => setUploadedImage(null)}
                  className="flex h-9 w-9 items-center justify-center rounded text-[#71717A] hover:bg-[#EFEFEF] hover:text-[#18181B]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            ) : (
              <label className="flex min-h-[46px] cursor-pointer items-center justify-between rounded-lg border border-dashed border-[#D1D1CE] bg-[#FAFAFA] px-3.5 py-2.5 text-xs text-[#52525B] transition-colors hover:border-[#7A1B33]">
                <span>
                  {uploading
                    ? t("正在上传并生成缩略图...", "Uploading thumbnail...")
                    : t(
                        "点击选择实物照片（请遮挡证件号、学号等隐私画面）",
                        "Choose a photo (mask ID numbers or sensitive details)",
                      )}
                </span>
                <Upload className="h-4 w-4 text-[#71717A]" />
                <input
                  type="file"
                  accept=".jpg,.jpeg,.png,.webp"
                  onChange={handleFileChange}
                  disabled={uploading}
                  className="hidden"
                />
              </label>
            )}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="contact-alias" className="block text-sm font-medium text-[#18181B]">
              {t("联系人称呼（选填，仅内部工作人员可见）", "Contact Name (Optional, staff only)")}
            </label>
            <input
              id="contact-alias"
              type="text"
              value={contactAlias}
              onChange={(e) => setContactAlias(e.target.value)}
              placeholder={isLost ? t("如：王同学", "e.g. Alex") : t("如：李同学", "e.g. Sam")}
              className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm text-[#18181B] outline-none focus:border-[#7A1B33]"
            />
          </div>
        </div>

        {/* 拾物验证题：常驻标签 + 明确公开/私密范围 */}
        {!isLost && (
          <div className="space-y-3 p-5">
            <div>
              <div className="text-sm font-medium text-[#18181B]">
                {t("防冒领验证问题（选填）", "Private Verification Question (Optional)")}
              </div>
              <p className="mt-0.5 text-xs text-[#71717A]">
                {t(
                  "留空则直接走线下工作人员核验；如填写，请提问开放式隐蔽细节（勿问“是/否”题）。",
                  "Leave blank for in-person staff review, or ask an open-ended private detail (avoid yes/no questions).",
                )}
              </p>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor="verify-q" className="block text-xs font-medium text-[#52525B]">
                  {t("验证问题（仅认领时展示）", "Question (shown only during claim)")}
                </label>
                <input
                  id="verify-q"
                  type="text"
                  value={verifyQuestion}
                  onChange={(e) => setVerifyQuestion(e.target.value)}
                  placeholder={t("如：挂绳上是什么图案？", "e.g. What charm is attached?")}
                  className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm outline-none focus:border-[#7A1B33]"
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="verify-a" className="block text-xs font-medium text-[#52525B]">
                  {t("参考答案（仅用于核验，永不公开）", "Expected Answer (private, never public)")}
                </label>
                <input
                  id="verify-a"
                  type="text"
                  value={verifyAnswer}
                  onChange={(e) => setVerifyAnswer(e.target.value)}
                  placeholder={t("如：蓝色小海豚", "e.g. Blue dolphin")}
                  className="h-10 w-full rounded-md border border-[#E6E6E4] bg-white px-3 text-sm outline-none focus:border-[#7A1B33]"
                />
              </div>
            </div>
            {verifyProblems.length > 0 && (
              <ul className="list-disc space-y-1 pl-5 text-xs text-[#B42318]">
                {verifyProblems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="space-y-3 p-5">
          {followUpQuestions.length > 0 && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950">
              <div className="font-semibold">
                {t(
                  "还缺少几项关键线索，已为你展开上方结构化栏位，补充后重新提交即可：",
                  "A few key details are missing. The structured fields above have been opened for you:",
                )}
              </div>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {followUpQuestions.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ul>
            </div>
          )}

          {/* 查重候选同页核对（绝不跳页丢草稿） */}
          {duplicateState && (
            <div className="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
              <div className="font-semibold">
                {t(
                  `检测到高度相似的已有${label}记录（尚未写入），请先核对以下记录：`,
                  `Possible duplicate ${label.toLowerCase()} detected (not saved yet). Please review below:`,
                )}
              </div>

              {loadingDupDetails ? (
                <div className="text-[#52525B]">
                  {t("正在加载相似记录详情...", "Loading similar record details...")}
                </div>
              ) : duplicateDetails.length > 0 ? (
                <div className="space-y-2">
                  {duplicateDetails.map((cand) => {
                    const d = itemDisplayInfo(cand);
                    return (
                      <div
                        key={cand.id}
                        className="rounded-md border border-amber-200 bg-white p-3 text-[#18181B]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold">{d.headline}</span>
                          <span className="font-mono text-[11px] text-[#7A1B33]">{cand.id}</span>
                        </div>
                        {cand.description && (
                          <p className="mt-1 text-[#52525B]">{cand.description}</p>
                        )}
                        <div className="mt-1 text-[11px] text-[#71717A] tabular-nums">
                          {itemLocation(cand.location)} · {formatEventTime(cand.event_time)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p>
                  {t("相似编号：", "Similar IDs: ")}
                  {(duplicateState.candidate_ids || []).join("、") || "—"}
                </p>
              )}

              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => void submitRegistration(true)}
                  className="btn-primary min-h-[38px] rounded-md px-4 text-xs font-medium"
                >
                  {t("确认为另一件，继续提交登记", "Confirm Distinct Item & Submit")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setDuplicateState(null);
                    setDuplicateDetails([]);
                  }}
                  className="btn-secondary min-h-[38px] rounded-md px-3.5 text-xs font-medium"
                >
                  {t("返回修改当前草稿", "Keep Editing Draft")}
                </button>
              </div>
            </div>
          )}

          {errorMsg && (
            <div className="rounded-md border border-[#F2C6C2] bg-[#FEF3F2] px-3.5 py-2.5 text-xs text-[#B42318]">
              {errorMsg}
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={submitting || uploading || verifyProblems.length > 0}
              className="btn-primary min-h-[44px] rounded-md px-6 text-sm font-medium disabled:opacity-50"
            >
              {submitting
                ? t("提交中...", "Submitting...")
                : isLost
                  ? t("提交失物登记", "Submit Lost Report")
                  : t("提交拾物登记", "Submit Found Report")}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
