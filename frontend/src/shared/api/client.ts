export class ApiError extends Error {
  code: string;
  status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const isFormData = options.body instanceof FormData;
  const headers: Record<string, string> = isFormData
    ? {}
    : { "Content-Type": "application/json" };

  const res = await fetch(path, {
    credentials: "include",
    ...options,
    headers: {
      ...headers,
      ...(options.headers as Record<string, string> | undefined),
    },
  });

  if (!res.ok) {
    let code = "http_error";
    let message = `请求失败（HTTP ${res.status}）`;
    try {
      const payload = await res.json();
      const err = payload?.error ?? payload?.detail;
      if (err && typeof err === "object") {
        code = String(err.code || code);
        message = String(err.message || message);
      } else if (typeof err === "string") {
        message = err;
      }
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(code, message, res.status);
  }

  return (await res.json()) as T;
}
