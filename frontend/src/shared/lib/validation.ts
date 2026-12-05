const ALLOWED_IMAGE_EXTS = [".jpg", ".jpeg", ".png", ".webp"];
const MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024;

export function validateImageFile(file: File, isEn: boolean): string | null {
  const lower = file.name.toLowerCase();
  if (!ALLOWED_IMAGE_EXTS.some((ext) => lower.endsWith(ext))) {
    return isEn
      ? "Only JPG, JPEG, PNG, or WEBP images are supported."
      : "仅支持 jpg、jpeg、png、webp 格式的图片。";
  }
  if (file.size > MAX_IMAGE_SIZE_BYTES) {
    return isEn
      ? "Image size must be 10 MB or smaller."
      : "图片大小不能超过 10 MB。";
  }
  return null;
}

export function validateVerificationPair(
  question: string,
  answer: string,
  publicText: string,
  isEn: boolean,
): string[] {
  const q = question.trim();
  const a = answer.trim();
  const problems: string[] = [];
  if (!q && !a) return problems;
  if (!q || !a) {
    problems.push(
      isEn
        ? "Please fill in both question and answer, or leave both blank."
        : "验证问题与答案需同时填写，或同时留空。",
    );
    return problems;
  }
  const qNorm = q.toLowerCase();
  const aNorm = a.toLowerCase();
  if (
    ["是不是", "是否", "有没有", "有无"].some((m) => qNorm.includes(m)) ||
    q.replace(/[？?]+$/, "").endsWith("吗")
  ) {
    problems.push(
      isEn
        ? "Avoid yes/no questions; ask for a specific private detail."
        : "问题不能是“是/否”类问法，请询问具体且未公开的细节。",
    );
  }
  if (["是", "否", "有", "没有", "无", "对", "错", "yes", "no"].includes(aNorm)) {
    problems.push(
      isEn ? "Answer cannot be simply Yes/No." : "答案不能仅为“是/否/有/没有”。",
    );
  }
  if (aNorm.length >= 2 && publicText.toLowerCase().includes(aNorm)) {
    problems.push(
      isEn
        ? "The answer already appears in the public description."
        : "答案已出现在上方公开描述中，请更换未公开特征。",
    );
  }
  return problems;
}
