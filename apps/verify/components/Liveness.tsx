"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Dict } from "@/lib/i18n";
import type { LivenessChallenge, LivenessOutcome, LivenessStep } from "@/lib/api";

type Props = {
  t: Dict;
  start: () => Promise<LivenessChallenge>;
  submit: (challengeId: string, frames: { label: string; blob: Blob }[]) => Promise<LivenessOutcome>;
  onPassed: () => void;
  /** The session was finished by the server (declined after the last failed attempt). */
  onFinal: () => void;
  onError: (e: unknown) => void;
};

const SETTLE_MS = 1200;      // time to turn after the prompt appears
const FRAME_GAP_MS = 300;
const FRAMES_PER_STEP = 3;
const MAX_SIDE = 960;
const STEP_MS = SETTLE_MS + FRAMES_PER_STEP * FRAME_GAP_MS;
const CAPTURE_SHARE = 90;  // % reached when all frames are taken; the server check fills the rest
const DONE_PAUSE_MS = 700; // let the user see 100% before moving on
// Oval outline starting at the top, clockwise (viewBox 300x400, same 3:4 box as the oval).
const OVAL = "M150,3 A147,197 0 1,1 150,397 A147,197 0 1,1 150,3";

type Phase = "idle" | "running" | "checking" | "done" | "retry" | "failed" | "nocamera";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * Active liveness: the server picks a random order of head moves (left, right, up); we show each prompt and
 * grab a few frames from the live camera. There is no file upload here on purpose: a photo
 * from the gallery could be anyone's.
 */
export function Liveness({ t, start, submit, onPassed, onFinal, onError }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [prompt, setPrompt] = useState<LivenessStep | null>(null);
  const [progress, setProgress] = useState(0);
  const raf = useRef<number | null>(null);

  const stopProgress = useCallback(() => {
    if (raf.current !== null) cancelAnimationFrame(raf.current);
    raf.current = null;
  }, []);

  /** Fill the ring smoothly over the expected capture time, up to CAPTURE_SHARE. */
  const runProgress = useCallback((steps: number) => {
    stopProgress();
    const t0 = performance.now();
    const total = steps * STEP_MS;
    const tick = () => {
      const pct = Math.min(CAPTURE_SHARE, ((performance.now() - t0) / total) * CAPTURE_SHARE);
      setProgress(pct);
      if (pct < CAPTURE_SHARE) raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
  }, [stopProgress]);

  const stop = useCallback(() => {
    stream.current?.getTracks().forEach((tr) => tr.stop());
    stream.current = null;
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        setPhase("nocamera");
        return;
      }
      try {
        const s = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 720 } },
        });
        if (cancelled) { s.getTracks().forEach((tr) => tr.stop()); return; }
        stream.current = s;
        if (video.current) {
          video.current.srcObject = s;
          await video.current.play().catch(() => undefined);
        }
      } catch {
        setPhase("nocamera");
      }
    })();
    return () => { cancelled = true; stop(); stopProgress(); };
  }, [stop, stopProgress]);

  function grab(): Promise<Blob | null> {
    const v = video.current;
    if (!v || !v.videoWidth) return Promise.resolve(null);
    const s = Math.min(1, MAX_SIDE / Math.max(v.videoWidth, v.videoHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(v.videoWidth * s);
    c.height = Math.round(v.videoHeight * s);
    c.getContext("2d")!.drawImage(v, 0, 0, c.width, c.height);  // not mirrored: the server expects camera orientation
    return new Promise((res) => c.toBlob((b) => res(b), "image/jpeg", 0.85));
  }

  async function runChallenge() {
    setPhase("running");
    setProgress(0);
    try {
      const ch = await start();
      runProgress(ch.steps.length);
      const frames: { label: string; blob: Blob }[] = [];
      for (const step of ch.steps) {
        setPrompt(step);
        await sleep(SETTLE_MS);
        for (let i = 0; i < FRAMES_PER_STEP; i++) {
          const b = await grab();
          if (b) frames.push({ label: step, blob: b });
          await sleep(FRAME_GAP_MS);
        }
      }
      setPrompt(null);
      stopProgress();
      setProgress(CAPTURE_SHARE);
      setPhase("checking");
      const out = await submit(ch.challenge_id, frames);
      if (out.status === "passed" || (out.status === "inconclusive" && !out.retry)) {
        // Inconclusive with no attempts left: the selfie was kept, a reviewer decides.
        setProgress(100);
        setPhase("done");
        await sleep(DONE_PAUSE_MS);
        stop();
        onPassed();
      } else if (out.retry) {
        setProgress(0);
        setPhase("retry");
      } else {
        // Last attempt failed: the server has declined the session.
        stop();
        setPhase("failed");
        onFinal();
      }
    } catch (e) {
      stopProgress();
      setProgress(0);
      setPrompt(null);
      setPhase("retry");
      onError(e);
    }
  }

  const PROMPTS: Record<LivenessStep, string> = { left: t.turnLeft, right: t.turnRight, up: t.lookUp, center: t.lookStraight };
  const ARROWS: Partial<Record<LivenessStep, string>> = { left: "M15 6l-6 6 6 6", right: "M9 6l6 6-6 6", up: "M6 15l6-6 6 6" };
  const promptText = prompt ? PROMPTS[prompt] : null;
  // The preview is mirrored, so "turn left" points left on screen too.
  const arrow = prompt ? ARROWS[prompt] ?? null : null;
  const showPct = phase === "running" || phase === "checking" || phase === "done";
  const primary =
    "h-14 w-full rounded-xl bg-guilloche text-lg font-medium text-white transition-colors hover:bg-guilloche-deep disabled:opacity-60";

  if (phase === "nocamera") {
    return <p role="alert" className="rounded-xl border border-seal/30 bg-seal/5 px-4 py-3 text-seal">{t.livenessNeedsHttps}</p>;
  }

  return (
    <div>
      <div className="guilloche relative overflow-hidden rounded-2xl bg-ink">
        <div className="aspect-[3/4]">
          <video ref={video} playsInline muted className="h-full w-full -scale-x-100 object-cover" />
        </div>
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="relative aspect-[3/4] w-[58%] rounded-[50%] shadow-[0_0_0_200vmax_rgb(20_33_61/0.55)]">
            <svg viewBox="0 0 300 400" className="absolute inset-0 h-full w-full overflow-visible" aria-hidden>
              {/* No vector-effect here: browsers ignore pathLength with non-scaling-stroke. The box is
                  always 3:4 like the viewBox, so the stroke scales evenly anyway. */}
              <path d={OVAL} fill="none" stroke="rgb(255 255 255 / 0.9)" strokeWidth="4" />
              <path
                d={OVAL} fill="none" pathLength={100} strokeDasharray="100" strokeDashoffset={100 - progress}
                stroke="var(--color-live)" strokeWidth="10" strokeLinecap="round"
                style={{ opacity: progress > 0 ? 1 : 0, transition: "opacity 200ms ease-out" }}
              />
            </svg>
            {showPct && (
              <div
                role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress)}
                aria-label={t.livenessTitle}
                className="absolute -top-3 left-1/2 -translate-x-1/2 -translate-y-full rounded-full bg-ink/80 px-3.5 py-1 text-lg font-semibold tabular-nums text-live-text"
              >
                {Math.round(progress)}%
              </div>
            )}
          </div>
        </div>
        {arrow && (
          <svg aria-hidden width="72" height="72" viewBox="0 0 24 24" className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 text-white drop-shadow">
            <path d={arrow} fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
      </div>

      <p aria-live="assertive" className="mt-5 min-h-7 text-center text-xl font-medium">
        {promptText ?? (phase === "checking" ? t.livenessChecking : "")}
      </p>
      {phase === "retry" && <p className="mt-2 text-center text-[0.95rem] text-amber">{t.livenessRetry}</p>}
      {phase === "failed" && <p role="alert" className="mt-2 text-center text-[0.95rem] text-seal">{t.livenessFailed}</p>}

      {(phase === "idle" || phase === "retry") && (
        <button type="button" onClick={() => void runChallenge()} className={`mt-5 ${primary}`}>
          {phase === "retry" ? t.tryAgain : t.livenessStart}
        </button>
      )}
    </div>
  );
}
