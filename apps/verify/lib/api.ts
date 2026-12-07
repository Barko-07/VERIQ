export class ApiError extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}

export type SessionState = {
  id: string;
  status: string;
  env: "test" | "live";
  company: string;
  require_phone: boolean;
  document_type: string | null;
  back_required: boolean;
  liveness: boolean;
  steps: { document_front: boolean; document_back: boolean; selfie: boolean; liveness: boolean; phone: boolean };
  redirect_url: string | null;
};

export type LivenessStep = "center" | "left" | "right" | "up";
export type LivenessChallenge = { challenge_id: string; steps: LivenessStep[]; expires_in: number };
export type LivenessOutcome = { status: "passed" | "failed" | "inconclusive"; reasons: string[]; retry: boolean };

export function clientApi(token: string) {
  async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
    let res: Response;
    try {
      res = await fetch(`/api/client${path}`, {
        ...init,
        headers: { Authorization: `Bearer ${token}`, ...(init.headers ?? {}) },
        cache: "no-store",
      });
    } catch {
      // Offline, or the connection dropped (common inside a mobile app's WebView).
      throw new ApiError(0, "network");
    }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const d = body?.detail;
      const code = typeof d === "string" ? d : Array.isArray(d) ? "phone_invalid" : d?.error ?? "generic";
      throw new ApiError(res.status, code);
    }
    return body as T;
  }
  const json = (method: string, data: unknown): RequestInit => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const upload = (path: string, blob: Blob) => {
    const fd = new FormData();
    fd.append("file", blob, "capture.jpg");
    return req<{ id: string }>(path, { method: "POST", body: fd });
  };
  return {
    state: () => req<SessionState>("/session"),
    setDocumentType: (type: string) =>
      req<{ document_type: string; back_required: boolean }>("/document-type", json("POST", { type })),
    uploadDocument: (side: "front" | "back", blob: Blob) => upload(`/document?side=${side}`, blob),
    uploadSelfie: (blob: Blob) => upload("/selfie", blob),
    livenessStart: () =>
      req<LivenessChallenge>("/liveness/start", { method: "POST" }),
    livenessSubmit: (challengeId: string, frames: { label: string; blob: Blob }[]) => {
      const fd = new FormData();
      fd.append("challenge_id", challengeId);
      fd.append("labels", JSON.stringify(frames.map((f) => f.label)));
      frames.forEach((f, i) => fd.append("frames", f.blob, `frame-${i}.jpg`));
      return req<LivenessOutcome>("/liveness", { method: "POST", body: fd });
    },
    sendCode: (phone: string) => req<{ sandbox: boolean }>("/phone/send", json("POST", { phone })),
    verifyCode: (code: string) => req<{ verified: boolean }>("/phone/verify", json("POST", { code })),
    submit: () => req<{ status: string }>("/submit", { method: "POST" }),
  };
}

export function safeRedirect(url: string | null): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : null;
  } catch {
    return null;
  }
}
