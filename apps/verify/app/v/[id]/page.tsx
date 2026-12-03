"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Camera } from "@/components/Camera";
import { Liveness } from "@/components/Liveness";
import { MrzStrip } from "@/components/MrzStrip";
import { ApiError, clientApi, safeRedirect, type SessionState } from "@/lib/api";
import { dictionaries, errorText, type DocType, type Lang } from "@/lib/i18n";

// Order agreed with Anjir Pay: phone first, then document, then face, then an immediate check.
type Step = "loading" | "intro" | "phone" | "code" | "doctype" | "front" | "back" | "face" | "processing" | "done" | "closed";

const MRZ_INDEX: Partial<Record<Step, number>> = {
  intro: 0, phone: 1, code: 1, doctype: 2, front: 2, back: 2, face: 3, processing: 4,
};
const DOC_TYPES: DocType[] = ["passport", "id_card", "driving_licence", "residence_permit"];
const BACK_REQUIRED: DocType[] = ["id_card", "driving_licence", "residence_permit"];
const REDIRECT_DELAY_MS = 3000;

function readToken(id: string): string | null {
  const key = `veriq:t:${id}`;
  const fromHash = new URLSearchParams(window.location.hash.slice(1)).get("t");
  if (fromHash) {
    try { sessionStorage.setItem(key, fromHash); } catch { /* storage may be blocked */ }
    // Drop the token from the address bar so it isn't shared by accident.
    history.replaceState(null, "", window.location.pathname);
    return fromHash;
  }
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function storedLang(): Lang {
  try {
    const v = localStorage.getItem("veriq:lang");
    if (v === "uz" || v === "ru" || v === "en") return v;
  } catch { /* ignore */ }
  const nav = typeof navigator !== "undefined" ? navigator.language.slice(0, 2) : "uz";
  return nav === "ru" ? "ru" : nav === "en" ? "en" : "uz";
}

const h1 = "text-[1.75rem] leading-tight font-semibold tracking-tight";
const primaryBtn =
  "h-14 w-full rounded-xl bg-guilloche text-lg font-medium text-white transition-colors hover:bg-guilloche-deep disabled:bg-rule disabled:text-ink-soft";

export default function VerifyPage({ params }: { params: Promise<{ id: string }> }) {
  const [id, setId] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [lang, setLang] = useState<Lang>("uz");
  const [step, setStep] = useState<Step>("loading");
  const [state, setState] = useState<SessionState | null>(null);
  const [docType, setDocType] = useState<DocType>("passport");
  const [consent, setConsent] = useState(false);
  const [phone, setPhone] = useState("+998 ");
  const [code, setCode] = useState("");
  const [sandbox, setSandbox] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  const t = dictionaries[lang];
  const api = useMemo(() => (token ? clientApi(token) : null), [token]);

  useEffect(() => {
    void params.then((p) => {
      setId(p.id);
      setToken(readToken(p.id));
      setLang(storedLang());
    });
  }, [params]);

  const routeFrom = useCallback((s: SessionState): Step => {
    if (s.status === "processing") return "processing";
    if (["approved", "declined", "review"].includes(s.status)) return "done";
    if (!["created", "in_progress"].includes(s.status)) return "closed";
    return "intro";
  }, []);

  useEffect(() => {
    if (!id) return;
    if (!api) { setStep("closed"); return; }
    api.state().then((s) => { setState(s); setStep(routeFrom(s)); }).catch(() => setStep("closed"));
  }, [id, api, routeFrom]);

  // Move focus to the new heading on each step, for keyboard and screen-reader users.
  useEffect(() => { heading.current?.focus(); setError(null); }, [step]);

  // Poll while the check runs.
  useEffect(() => {
    if (step !== "processing" || !api) return;
    const h = setInterval(() => {
      api.state().then((s) => { setState(s); if (s.status !== "processing") setStep("done"); }).catch(() => undefined);
    }, 2000);
    return () => clearInterval(h);
  }, [step, api]);

  // Verified: take the user back to their page in the app automatically.
  const redirect = safeRedirect(state?.redirect_url ?? null);
  useEffect(() => {
    if (step !== "done" || state?.status !== "approved" || !redirect) return;
    const h = setTimeout(() => window.location.assign(redirect), REDIRECT_DELAY_MS);
    return () => clearTimeout(h);
  }, [step, state?.status, redirect]);

  function changeLang(l: Lang) {
    setLang(l);
    document.documentElement.lang = l;
    try { localStorage.setItem("veriq:lang", l); } catch { /* ignore */ }
  }

  async function run<T>(fn: () => Promise<T>, then: (v: T) => void) {
    setBusy(true);
    setError(null);
    try {
      then(await fn());
    } catch (e) {
      if (e instanceof ApiError && e.code.startsWith("session_")) setStep("closed");
      setError(errorText(t, e instanceof ApiError ? e.code : undefined));
    } finally {
      setBusy(false);
    }
  }

  function chooseDocument(type: DocType) {
    run(() => api!.setDocumentType(type), () => { setDocType(type); setStep("front"); });
  }

  // Face photo uploaded -> start the check straight away (no extra review screen).
  function submitFace(blob: Blob) {
    run(async () => { await api!.uploadSelfie(blob); return api!.submit(); }, () => setStep("processing"));
  }

  const company = state?.company ?? "";
  const mrzIndex = MRZ_INDEX[step];
  const needsBack = BACK_REQUIRED.includes(docType);

  return (
    <main className="mx-auto flex min-h-dvh max-w-[440px] flex-col px-5 pt-5 pb-8">
      <header className="flex items-center justify-between">
        <span className="text-lg font-semibold tracking-tight">VERIQ</span>
        <div className="flex gap-1 text-sm" role="group" aria-label="Language">
          {(Object.keys(dictionaries) as Lang[]).map((l) => (
            <button
              key={l}
              type="button"
              onClick={() => changeLang(l)}
              aria-pressed={lang === l}
              className={`min-h-11 min-w-11 rounded-md px-2.5 ${lang === l ? "bg-ink text-white" : "text-ink-soft hover:text-ink"}`}
            >
              {l.toUpperCase()}
            </button>
          ))}
        </div>
      </header>

      {state?.env === "test" && (
        <p className="mt-4 rounded-lg border border-amber/40 bg-amber/10 px-3 py-2 text-sm text-amber">{t.sandbox}</p>
      )}

      <section className="mt-8 flex-1">
        {step === "loading" && <p className="text-ink-soft">…</p>}

        {step === "intro" && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.introTitle(company)}</h1>
            <p className="mt-4 text-ink-soft">{t.introBody}</p>
            <ol className="mt-6 space-y-3">
              {t.introList.map((item, i) => (
                <li key={item} className="flex gap-3">
                  <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full border border-guilloche text-sm text-guilloche">
                    {i + 1}
                  </span>
                  <span>{item}</span>
                </li>
              ))}
            </ol>
            <label className="mt-8 flex gap-3 rounded-xl border border-rule bg-sheet p-4 text-[0.95rem] text-ink-soft">
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => setConsent(e.target.checked)}
                className="mt-1 size-5 shrink-0 accent-guilloche"
              />
              <span>{t.consent}</span>
            </label>
            <button
              type="button"
              disabled={!consent}
              onClick={() => setStep(state?.require_phone && !state.steps.phone ? "phone" : "doctype")}
              className={`mt-6 ${primaryBtn}`}
            >
              {t.start}
            </button>
          </>
        )}

        {step === "phone" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              run(() => api!.sendCode(phone), (r) => { setSandbox(r.sandbox); setCode(""); setStep("code"); });
            }}
          >
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.phoneTitle}</h1>
            <p className="mt-3 text-ink-soft">{t.phoneHint}</p>
            <label htmlFor="phone" className="sr-only">{t.phoneTitle}</label>
            <input
              id="phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel"
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "flow-error" : undefined}
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              className="mt-6 h-14 w-full rounded-xl border border-rule bg-sheet px-4 text-xl tracking-wide"
            />
            <button type="submit" disabled={busy} className={`mt-6 ${primaryBtn}`}>
              {busy ? t.uploading : t.sendCode}
            </button>
          </form>
        )}

        {step === "code" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              run(() => api!.verifyCode(code), () => setStep("doctype"));
            }}
          >
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.codeTitle}</h1>
            <p className="mt-3 text-ink-soft">{t.codeHint(phone)}</p>
            {sandbox && <p className="mt-2 text-sm text-amber">{t.sandboxHint}</p>}
            <label htmlFor="otp" className="sr-only">{t.codeTitle}</label>
            <input
              id="otp"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="\d{6}"
              maxLength={6}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "flow-error" : undefined}
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              className="mt-6 h-16 w-full rounded-xl border border-rule bg-sheet text-center font-mrz text-3xl tracking-[0.5em]"
            />
            <button type="submit" disabled={busy || code.length !== 6} className={`mt-6 ${primaryBtn}`}>
              {busy ? t.uploading : t.confirm}
            </button>
            <div className="mt-2 flex justify-between text-[0.95rem]">
              <button type="button" className="min-h-11 text-guilloche underline-offset-4 hover:underline" onClick={() => setStep("phone")}>
                {t.changeNumber}
              </button>
              <button
                type="button"
                className="min-h-11 text-guilloche underline-offset-4 hover:underline"
                onClick={() => run(() => api!.sendCode(phone), (r) => setSandbox(r.sandbox))}
              >
                {t.resend}
              </button>
            </div>
          </form>
        )}

        {step === "doctype" && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.docTypeTitle}</h1>
            <div className="mt-6 divide-y divide-rule overflow-hidden rounded-xl border border-rule bg-sheet">
              {DOC_TYPES.map((type) => (
                <button
                  key={type}
                  type="button"
                  disabled={busy}
                  onClick={() => chooseDocument(type)}
                  className="flex w-full items-center justify-between px-5 py-5 text-left hover:bg-paper disabled:opacity-60"
                >
                  <span>
                    <span className="block text-lg font-medium">{t.docTypes[type].title}</span>
                    <span className="block text-[0.95rem] text-ink-soft">{t.docTypes[type].hint}</span>
                  </span>
                  <svg aria-hidden width="20" height="20" viewBox="0 0 20 20" className="shrink-0 text-ink-soft">
                    <path d="M7 4l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="2" />
                  </svg>
                </button>
              ))}
            </div>
          </>
        )}

        {(step === "front" || step === "back") && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>
              {step === "front" ? t.frontTitle(docType) : t.backTitle(docType)}
            </h1>
            <p className="mt-3 mb-5 text-ink-soft">{t.docHint}</p>
            <Camera
              key={step}
              mode="document"
              t={t}
              busy={busy}
              onConfirm={(blob) =>
                run(() => api!.uploadDocument(step, blob), () => setStep(step === "front" && needsBack ? "back" : "face"))
              }
            />
            <BackLink label={t.back} onClick={() => setStep(step === "back" ? "front" : "doctype")} />
          </>
        )}

        {step === "face" && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>{state?.liveness ? t.livenessTitle : t.faceTitle}</h1>
            <p className="mt-3 mb-5 text-ink-soft">{state?.liveness ? t.livenessHint : t.faceHint}</p>
            {state?.liveness ? (
              <Liveness
                t={t}
                start={() => api!.livenessStart()}
                submit={(id, frames) => api!.livenessSubmit(id, frames)}
                onPassed={() => run(() => api!.submit(), () => setStep("processing"))}
                onFinal={() => api!.state().then((s) => { setState(s); setStep(routeFrom(s)); }).catch(() => setStep("closed"))}
                onError={(e) => {
                  if (e instanceof ApiError && e.code.startsWith("session_")) setStep("closed");
                  setError(errorText(t, e instanceof ApiError ? e.code : undefined));
                }}
              />
            ) : (
              <Camera mode="selfie" t={{ ...t, usePhoto: t.useFace }} busy={busy} onConfirm={submitFace} />
            )}
            <BackLink label={t.back} onClick={() => setStep(needsBack ? "back" : "front")} />
          </>
        )}

        {step === "processing" && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.processingTitle}</h1>
            <p className="mt-3 text-ink-soft">{t.processingBody}</p>
            <div className="mt-8 h-1 overflow-hidden rounded-full bg-rule" role="progressbar" aria-label={t.processingTitle}>
              <div className="h-full w-1/3 animate-[scan_1.6s_ease-in-out_infinite] rounded-full bg-guilloche" />
            </div>
            <style>{`@keyframes scan{0%{transform:translateX(-100%)}100%{transform:translateX(300%)}}`}</style>
          </>
        )}

        {step === "done" && (
          <Result status={state?.status ?? "review"} company={company} redirect={redirect} t={t} headingRef={heading} />
        )}

        {step === "closed" && (
          <>
            <h1 ref={heading} tabIndex={-1} className={h1}>{t.closedTitle}</h1>
            <p className="mt-3 text-ink-soft">{t.closedBody}</p>
          </>
        )}

        {error && (
          <p id="flow-error" role="alert" className="mt-5 rounded-lg border border-seal/30 bg-seal/5 px-4 py-3 text-[0.95rem] text-seal">
            {error}
          </p>
        )}
      </section>

      {mrzIndex !== undefined && <MrzStrip label={t.mrzStep[mrzIndex]} step={mrzIndex + 1} total={5} />}
    </main>
  );
}

function Result({
  status, company, redirect, t, headingRef,
}: {
  status: string;
  company: string;
  redirect: string | null;
  t: (typeof dictionaries)[Lang];
  headingRef: React.RefObject<HTMLHeadingElement | null>;
}) {
  const view =
    status === "approved"
      ? { title: t.approvedTitle, body: t.approvedBody(company), tone: "text-guilloche", mark: "M5 12.5l4.5 4.5L19 7.5" }
      : status === "declined"
        ? { title: t.declinedTitle, body: t.declinedBody(company), tone: "text-seal", mark: "M7 7l10 10M17 7L7 17" }
        : { title: t.reviewTitle, body: t.reviewBody(company), tone: "text-amber", mark: "M12 7v6l3.5 2" };
  return (
    <>
      <svg aria-hidden width="56" height="56" viewBox="0 0 24 24" className={view.tone}>
        <circle cx="12" cy="12" r="10.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <path d={view.mark} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <h1 ref={headingRef} tabIndex={-1} className={`mt-5 ${h1}`}>{view.title}</h1>
      <p className="mt-3 text-ink-soft">{view.body}</p>
      {redirect ? (
        <>
          {status === "approved" && <p className="mt-6 text-sm text-ink-soft">{t.redirecting}</p>}
          <a href={redirect} className="mt-4 flex h-14 items-center justify-center rounded-xl bg-guilloche text-lg font-medium text-white">
            {t.backToApp}
          </a>
        </>
      ) : (
        <p className="mt-6 text-ink-soft">{t.closeTab}</p>
      )}
    </>
  );
}

function BackLink({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="mt-3 min-h-11 text-[0.95rem] text-ink-soft underline-offset-4 hover:underline">
      {label}
    </button>
  );
}
