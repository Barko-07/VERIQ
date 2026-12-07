"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Dict } from "@/lib/i18n";
import type { LivenessChallenge, LivenessOutcome, LivenessStep } from "@/lib/api";
import { btnPrimary, Icon, Lamp, type LampState } from "@/components/ui";

type Props = {
  t: Dict;
  start: () => Promise<LivenessChallenge>;
  submit: (challengeId: string, frames: { label: string; blob: Blob }[]) => Promise<LivenessOutcome>;
  onPassed: () => void;
  /** The session was finished by the server (declined after the last failed attempt). */
  onFinal: () => void;
  onError: (e: unknown) => void;
};

const SETTLE_MS = 1200;      // time to move after the prompt appears
const FRAME_GAP_MS = 300;
const FRAMES_PER_STEP = 3;
const MAX_SIDE = 960;
const STEP_MS = SETTLE_MS + FRAMES_PER_STEP * FRAME_GAP_MS;
const CAPTURE_SHARE = 90;    // % reached when every frame is taken; the server's verdict fills the rest
const DONE_PAUSE_MS = 700;   // let the user see 100% before moving on
// Rounded-rectangle outline starting at the top centre, clockwise (viewBox 300x400 = the frame's 3:4 box).
const FRAME_PATH = "M150 3H285A12 12 0 0 1 297 15V385A12 12 0 0 1 285 397H15A12 12 0 0 1 3 385V15A12 12 0 0 1 15 3Z";

type Phase = "idle" | "running" | "checking" | "done" | "retry" | "failed" | "nocamera";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const FACE_REASONS = ["multiple_faces", "identity_changed"];

/**
 * Active liveness. The server picks a random order of head moves; we show each prompt and
 * grab a few frames from the live camera. There is no file upload here on purpose: a photo
 * from the gallery could be anyone's. The lamps only show what is actually known: frames
 * taken while running, then the server's verdict.
 */
export function Liveness({ t, start, submit, onPassed, onFinal, onError }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [prompt, setPrompt] = useState<LivenessStep | null>(null);
  const [steps, setSteps] = useState<LivenessStep[]>([]);
  const [captured, setCaptured] = useState(0);   // frames taken in this attempt
  const [stepsDone, setStepsDone] = useState(0);
  const [reasons, setReasons] = useState<string[]>([]);
  const [progress, setProgress] = useState(0);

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
    setReasons([]);
    setCaptured(0);
    setStepsDone(0);
    setProgress(0);
    try {
      const ch = await start();
      setSteps(ch.steps);
      const total = ch.steps.length * FRAMES_PER_STEP;
      const frames: { label: string; blob: Blob }[] = [];
      for (const [i, step] of ch.steps.entries()) {
        setPrompt(step);
        await sleep(SETTLE_MS);
        for (let k = 0; k < FRAMES_PER_STEP; k++) {
          const b = await grab();
          if (b) frames.push({ label: step, blob: b });
          setCaptured(i * FRAMES_PER_STEP + k + 1);
          setProgress(((i * FRAMES_PER_STEP + k + 1) / total) * CAPTURE_SHARE);
          await sleep(FRAME_GAP_MS);
        }
        setStepsDone(i + 1);
      }
      setPrompt(null);
      setPhase("checking");
      const out = await submit(ch.challenge_id, frames);
      if (out.status === "passed" || (out.status === "inconclusive" && !out.retry)) {
        // Inconclusive with no attempts left: the selfie was kept, a reviewer decides.
        setProgress(100);
        setPhase("done");
        await sleep(DONE_PAUSE_MS);
        stop();
        onPassed();
      } else {
        setReasons(out.reasons ?? []);
        setProgress(0);
        if (out.retry) {
          setPhase("retry");
        } else {
          // Last attempt failed: the server has declined the session.
          stop();
          setPhase("failed");
          onFinal();
        }
      }
    } catch (e) {
      setProgress(0);
      setPrompt(null);
      setPhase("retry");
      onError(e);
    }
  }

  if (phase === "nocamera") {
    return <p role="alert" className="rounded-lg border border-alert/30 bg-alert/5 px-4 py-3 text-alert">{t.livenessNeedsHttps}</p>;
  }

  const PROMPTS: Record<LivenessStep, string> = { left: t.turnLeft, right: t.turnRight, up: t.lookUp, center: t.lookStraight };
  const KEYS = { left: "arrow-left", right: "arrow-right", up: "arrow-up", center: "target" } as const;
  const active = phase === "running" || phase === "checking";
  const passed = phase === "done";
  const failedHead = reasons.some((r) => r.startsWith("pose_"));
  const failedFace = reasons.some((r) => FACE_REASONS.includes(r));
  const noFace = reasons.includes("face_not_found");
  const headTotal = steps.length || 4;
  const totalFrames = headTotal * FRAMES_PER_STEP;
  const secondsLeft = Math.max(1, Math.ceil(((totalFrames - captured) / FRAMES_PER_STEP) * (STEP_MS / 1000)));

  const lamp = (ok: boolean, fail: boolean): LampState => (fail ? "fail" : passed || ok ? "ok" : active ? "busy" : "idle");
  const word = (s: LampState) => (s === "ok" ? t.lampOk : s === "fail" ? t.lampFail : s === "busy" ? t.lampWaiting : "—");
  const faceState = lamp(false, failedFace);
  const sharpState = lamp(false, noFace);
  // With no face in view the pose misses are a consequence, not the cause: only the sharpness lamp goes red.
  const headState: LampState = failedHead && !noFace ? "fail" : passed ? "ok" : active ? "busy" : "idle";
  const reasonText = reasons.map((r) => t.livenessReasons[r]).find(Boolean);

  return (
    <div>
      <div className="relative overflow-hidden rounded-xl bg-graphite-2">
        <div className="aspect-[3/4]">
          <video ref={video} playsInline muted className="h-full w-full -scale-x-100 object-cover" />
        </div>

        {/* The gate frame: fixed size and place for every step, so the face never has to chase it. */}
        <div className="pointer-events-none absolute inset-x-[13%] top-[7%] aspect-[3/4]">
          <svg viewBox="0 0 300 400" className="absolute inset-0 h-full w-full overflow-visible" aria-hidden>
            <path d={FRAME_PATH} fill="none" stroke="rgb(255 255 255 / 0.55)" strokeWidth="3" />
            <path
              d={FRAME_PATH} fill="none" pathLength={100} strokeDasharray="100" strokeDashoffset={100 - progress}
              stroke="var(--color-signal)" strokeWidth="9" strokeLinecap="round"
              style={{ transition: "stroke-dashoffset 300ms cubic-bezier(0.16, 1, 0.3, 1)" }}
            />
          </svg>
        </div>

        <div
          role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress)} aria-label={t.livenessTitle}
          className={`absolute top-3 right-3 min-w-[4.5rem] rounded-md px-2.5 py-1.5 text-center text-[1.375rem] leading-none font-bold tabular-nums transition-colors ${progress > 0 ? "bg-signal text-white" : "bg-graphite/80 text-white/80"}`}
        >
          {Math.round(progress)}%
        </div>

        {(prompt || phase === "checking") && (
          <div className="absolute inset-x-3 bottom-3 flex items-center gap-3 rounded-lg bg-panel/95 px-3 py-2.5 shadow-[0_6px_20px_rgb(27_34_40/0.25)]">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-md bg-graphite text-white">
              {prompt ? <Icon name={KEYS[prompt]} size={22} /> : <Icon name="clock" size={22} />}
            </span>
            <p aria-live="assertive" className="text-[1.125rem] leading-snug font-semibold">
              {prompt ? PROMPTS[prompt] : t.livenessChecking}
            </p>
          </div>
        )}
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <Lamp label={t.lampEyes} state="idle" value="—" />
        <Lamp label={t.lampSharp} state={sharpState} value={word(sharpState)} />
        <Lamp label={t.lampFace} state={faceState} value={word(faceState)} />
        <Lamp label={t.lampHead} state={headState} value={`${passed ? headTotal : stepsDone} / ${headTotal}`} />
      </div>

      <div className="mt-3 flex flex-col gap-1.5 text-sm text-muted">
        <span className="inline-flex items-center gap-2">
          <Icon name="clock" size={16} className="shrink-0" />
          {active ? t.secondsLeft(phase === "checking" ? 1 : secondsLeft) : t.secondsLeft(Math.round((headTotal * STEP_MS) / 1000))}
        </span>
        <span className="inline-flex items-center gap-2">
          <Icon name="lock" size={16} className="shrink-0" />
          {t.privacyNote}
        </span>
      </div>

      {phase === "retry" && (
        <p role="alert" className="mt-4 rounded-lg border border-amber/50 bg-amber/12 px-4 py-3 text-[0.95rem] text-amber-ink">
          {reasonText ?? t.livenessRetry}
        </p>
      )}
      {phase === "failed" && (
        <p role="alert" className="mt-4 rounded-lg border border-alert/30 bg-alert/5 px-4 py-3 text-[0.95rem] text-alert">
          {reasonText ? `${reasonText} ${t.livenessFailed}` : t.livenessFailed}
        </p>
      )}

      {(phase === "idle" || phase === "retry") && (
        <button type="button" onClick={() => void runChallenge()} className={`mt-4 ${btnPrimary}`}>
          <Icon name="face" size={22} />
          {phase === "retry" ? t.tryAgain : t.livenessStart}
        </button>
      )}
    </div>
  );
}
