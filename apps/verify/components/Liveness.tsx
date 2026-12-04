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

type Phase = "idle" | "running" | "checking" | "retry" | "failed" | "nocamera";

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
    return () => { cancelled = true; stop(); };
  }, [stop]);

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
    try {
      const ch = await start();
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
      setPhase("checking");
      const out = await submit(ch.challenge_id, frames);
      if (out.status === "passed" || (out.status === "inconclusive" && !out.retry)) {
        // Inconclusive with no attempts left: the selfie was kept, a reviewer decides.
        stop();
        onPassed();
      } else if (out.retry) {
        setPhase("retry");
      } else {
        // Last attempt failed: the server has declined the session.
        stop();
        setPhase("failed");
        onFinal();
      }
    } catch (e) {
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
        <div aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="aspect-[3/4] w-[58%] rounded-[50%] border-[3px] border-white/90 shadow-[0_0_0_200vmax_rgb(20_33_61/0.55)]" />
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
