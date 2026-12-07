"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Camera } from "@/components/Camera";
import { Liveness } from "@/components/Liveness";
import { btnLink, btnPrimary, h1, Icon, lead, StepRail } from "@/components/ui";
import { ApiError, clientApi, safeRedirect, type SessionState } from "@/lib/api";
import { dictionaries, errorText, type DocType, type Lang } from "@/lib/i18n";

// Order agreed with Anjir Pay: phone first, then document, then face, then an immediate check.
const NETWORK_RETRY_MS = 3000;

type Step = "loading" | "intro" | "phone" | "code" | "doctype" | "front" | "back" | "face" | "processing" | "done" | "closed";

const STEP_INDEX: Partial<Record<Step, number>> = {
  intro: 0, phone: 1, code: 1, doctype: 2, front: 2, back: 2, face: 3, processing: 4, done: 4,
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
  // The integrator's choice (?lang= in the link, from the app's own language setting) comes first.
  try {
    const q = new URLSearchParams(window.location.search).get("lang");
    if (q === "uz" || q === "ru" || q === "en") return q;
  } catch { /* ignore */ }
  try {
    const v = localStorage.getItem("veriq:lang");
    if (v === "uz" || v === "ru" || v === "en") return v;
  } catch { /* ignore */ }
  const nav = typeof navigator !== "undefined" ? navigator.language.slice(0, 2) : "uz";
  return nav === "ru" ? "ru" : nav === "en" ? "en" : "uz";
}

const primaryBtn = btnPrimary;
const field =
  "mt-5 h-14 w-full rounded-lg border border-line bg-panel px-4 text-xl tracking-wide tabular-nums transition-colors focus:border-signal focus:outline-none focus-visible:outline-none focus:ring-3 focus:ring-signal/25";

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
    if (["approved", "declined", "review", "resubmission_required"].includes(s.status)) return "done";
    if (!["created", "in_progress"].includes(s.status)) return "closed";
    return "intro";
  }, []);

  useEffect(() => {
    if (!id) return;
    if (!api) { setStep("closed"); return; }
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () =>
      api.state().then((s) => { setError(null); setState(s); setStep(routeFrom(s)); }).catch((e) => {
        // No connection is not a dead link: say so and try again by itself.
        if (e instanceof ApiError && e.code === "network") {
          setError(errorText(t, "network"));
          timer = setTimeout(load, NETWORK_RETRY_MS);
        } else {
          setStep("closed");
        }
      });
    void load();
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- t only changes the message text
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
      if (e instanceof ApiError && (e.status === 401 || e.code.startsWith("session_"))) setStep("closed");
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
  const stepIndex = STEP_INDEX[step];
  const needsBack = BACK_REQUIRED.includes(docType);
  const introIcons = ["phone", "doc", "face"] as const;

  return (
    <div className="min-h-dvh">
      <header className="bg-graphite text-white">
        <div className="mx-auto flex h-14 max-w-[440px] items-center justify-between px-5">
          <span className="text-[1.0625rem] font-bold tracking-[0.08em]">VERIQ</span>
          <div className="flex rounded-md bg-white/8 p-0.5 text-sm" role="group" aria-label="Language">
            {(Object.keys(dictionaries) as Lang[]).map((l) => (
              <button
                key={l}
                type="button"
                onClick={() => changeLang(l)}
                aria-pressed={lang === l}
                className={`min-h-10 min-w-11 rounded-[5px] px-2.5 font-medium transition-colors ${lang === l ? "bg-white text-graphite" : "text-white/75 hover:text-white"}`}
              >
                {l.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
      </header>

      <main className="mx-auto flex max-w-[440px] flex-col px-5 pt-4 pb-10">
        {stepIndex !== undefined && (
          <div>
            <p className="mb-2 text-sm text-muted tabular-nums">{t.stepOf(stepIndex + 1, 5, t.stepNames[stepIndex])}</p>
            <StepRail current={step === "done" ? 5 : stepIndex} total={5} />
          </div>
        )}

        {state?.env === "test" && (
          <p className="mt-4 flex items-center gap-2 rounded-lg border border-amber/50 bg-amber/12 px-3 py-2 text-sm font-medium text-amber-ink">
            <span className="lamp-dot" data-state="busy" />
            {t.sandbox}
          </p>
        )}

        <section className="mt-6 flex-1">
          {step === "loading" && (error ? <p role="alert" className="text-amber-ink">{error}</p> : <p className="text-muted">…</p>)}

          {step === "intro" && (
            <>
              <h1 ref={heading} tabIndex={-1} className={h1}>{t.introTitle(company)}</h1>
              <p className={lead}>{t.introBody}</p>
              <ol className="mt-6 divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel">
                {t.introList.map((item, i) => (
                  <li key={item} className="flex items-center gap-3 px-4 py-3.5">
                    <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-steel text-graphite">
                      <Icon name={introIcons[i] ?? "check"} size={20} />
                    </span>
                    <span className="leading-snug">{item}</span>
                  </li>
                ))}
              </ol>
              <label className="mt-4 flex cursor-pointer gap-3 rounded-lg border border-line bg-panel p-4 text-[0.95rem] text-muted has-checked:border-signal">
                <input
                  type="checkbox"
                  checked={consent}
                  onChange={(e) => setConsent(e.target.checked)}
                  className="mt-0.5 size-5 shrink-0"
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
              <p className={lead}>{t.phoneHint}</p>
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
                className={field}
              />
              <button type="submit" disabled={busy} className={`mt-5 ${primaryBtn}`}>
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
              <p className={lead}>{t.codeHint(phone)}</p>
              {sandbox && <p className="mt-2 text-sm font-medium text-amber-ink">{t.sandboxHint}</p>}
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
                className={`${field} h-16 text-center text-3xl font-semibold tracking-[0.45em]`}
              />
              <button type="submit" disabled={busy || code.length !== 6} className={`mt-5 ${primaryBtn}`}>
                {busy ? t.uploading : t.confirm}
              </button>
              <div className="mt-2 flex justify-between">
                <button type="button" className={btnLink} onClick={() => setStep("phone")}>{t.changeNumber}</button>
                <button type="button" className={btnLink} onClick={() => run(() => api!.sendCode(phone), (r) => setSandbox(r.sandbox))}>
                  {t.resend}
                </button>
              </div>
            </form>
          )}

          {step === "doctype" && (
            <>
              <h1 ref={heading} tabIndex={-1} className={h1}>{t.docTypeTitle}</h1>
              <div className="mt-5 divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel">
                {DOC_TYPES.map((type) => (
                  <button
                    key={type}
                    type="button"
                    disabled={busy}
                    onClick={() => chooseDocument(type)}
                    className="flex w-full items-center gap-3 px-4 py-4 text-left transition-colors hover:bg-steel disabled:opacity-60"
                  >
                    <span className="flex size-10 shrink-0 items-center justify-center rounded-md bg-steel text-graphite">
                      <Icon name="doc" size={22} />
                    </span>
                    <span className="flex-1">
                      <span className="block text-[1.0625rem] font-semibold">{t.docTypes[type].title}</span>
                      <span className="block text-[0.95rem] text-muted">{t.docTypes[type].hint}</span>
                    </span>
                    <Icon name="chevron" size={20} className="shrink-0 text-muted" />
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
              <p className={`${lead} mb-5`}>{t.docHint}</p>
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
              <p className={`${lead} mb-4`}>{state?.liveness ? t.livenessHint : t.faceHint}</p>
              {state?.liveness ? (
                <Liveness
                  t={t}
                  start={() => api!.livenessStart()}
                  submit={(id, frames) => api!.livenessSubmit(id, frames)}
                  onPassed={() => run(() => api!.submit(), () => setStep("processing"))}
                  onFinal={() => api!.state().then((s) => { setState(s); setStep(routeFrom(s)); }).catch(() => setStep("closed"))}
                  onError={(e) => {
                    if (e instanceof ApiError && (e.status === 401 || e.code.startsWith("session_"))) setStep("closed");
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
              <p className={lead}>{t.processingBody}</p>
              <div className="mt-8 h-1.5 overflow-hidden rounded-full bg-line" role="progressbar" aria-label={t.processingTitle}>
                <div className="h-full w-1/3 animate-[scan_1.6s_ease-in-out_infinite] rounded-full bg-signal" />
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
              <p className={lead}>{t.closedBody}</p>
            </>
          )}

          {error && (
            <p id="flow-error" role="alert" className="mt-5 rounded-lg border border-alert/30 bg-alert/5 px-4 py-3 text-[0.95rem] text-alert">
              {error}
            </p>
          )}
        </section>
      </main>
    </div>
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
      ? { title: t.approvedTitle, body: t.approvedBody(company), tone: "bg-signal", icon: "check" as const }
      : status === "declined"
        ? { title: t.declinedTitle, body: t.declinedBody(company), tone: "bg-alert", icon: "cross" as const }
        : status === "resubmission_required"
          ? { title: t.redoTitle, body: t.redoBody(company), tone: "bg-amber", icon: "camera" as const }
          : { title: t.reviewTitle, body: t.reviewBody(company), tone: "bg-amber", icon: "clock" as const };
  return (
    <>
      <span className={`flex size-14 items-center justify-center rounded-lg text-white ${view.tone}`}>
        <Icon name={view.icon} size={30} />
      </span>
      <h1 ref={headingRef} tabIndex={-1} className={`mt-5 ${h1}`}>{view.title}</h1>
      <p className={lead}>{view.body}</p>
      {redirect ? (
        <>
          {status === "approved" && <p className="mt-6 text-sm text-muted">{t.redirecting}</p>}
          <a href={redirect} className={`mt-4 ${btnPrimary}`}>{t.backToApp}</a>
        </>
      ) : (
        <p className="mt-6 text-muted">{t.closeTab}</p>
      )}
    </>
  );
}

function BackLink({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="mt-3 inline-flex min-h-11 items-center gap-1.5 text-[0.95rem] text-muted underline-offset-4 hover:underline">
      <Icon name="arrow-left" size={16} />
      {label}
    </button>
  );
}
