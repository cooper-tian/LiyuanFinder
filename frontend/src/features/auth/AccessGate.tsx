import brandLogo from "@/shared/assets/liyuan-logo.png?inline";
import { useState, type FormEvent } from "react";
import { Globe } from "lucide-react";
import { apiRequest, ApiError } from "@/shared/api/client";
import { useI18n } from "@/shared/i18n";

interface AccessGateProps {
  onSuccess: () => void;
}

export function AccessGate({ onSuccess }: AccessGateProps) {
  const { locale, toggleLocale, t } = useI18n();
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (!password.trim()) {
      setError(t("请输入测试口令。", "Please enter the access passcode."));
      return;
    }
    setLoading(true);
    try {
      await apiRequest("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      onSuccess();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : t("验证失败，请重试。", "Verification failed. Please try again."),
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F9F9F8] px-4">
      <div className="surface-elevated w-full max-w-sm rounded-lg border border-[#E6E6E4] bg-white p-6">
        <div className="mb-5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <img
              src={brandLogo}
              alt={t("荔园寻物通", "LiyuanFinder")}
              className="h-7 w-7 rounded object-contain"
            />
            <span className="text-base font-semibold text-[#18181B]">
              {t("荔园寻物通", "LiyuanFinder")}
            </span>
          </div>
          <button
            type="button"
            onClick={toggleLocale}
            className="btn-secondary flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium"
          >
            <Globe className="h-3.5 w-3.5 text-[#7A1B33]" />
            <span>{locale === "zh" ? "EN" : "中文"}</span>
          </button>
        </div>

        <h1 className="text-sm font-semibold text-[#18181B]">
          {t("访问验证", "Access Verification")}
        </h1>
        <p className="mt-1 text-xs text-[#71717A]">
          {t(
            "当前处于受限测试环境，请输入共享口令后继续。",
            "This test environment is passcode protected. Please enter the shared passcode.",
          )}
        </p>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder={t("输入测试口令", "Enter passcode")}
            autoFocus
            className="w-full rounded-md border border-[#E6E6E4] bg-white px-3 py-2 text-sm text-[#18181B] outline-none transition-colors focus:border-[#7A1B33]"
          />
          {error && <p className="text-xs text-[#B42318]">{error}</p>}
          <button
            type="submit"
            disabled={loading}
            className="btn-primary w-full rounded-md py-2 text-sm font-medium disabled:opacity-50"
          >
            {loading ? t("验证中...", "Verifying...") : t("进入系统", "Continue")}
          </button>
        </form>
      </div>
    </div>
  );
}
