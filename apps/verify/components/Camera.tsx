"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Dict } from "@/lib/i18n";

type Props = {
  mode: "document" | "selfie";
  t: Dict;
  busy: boolean;
  onConfirm: (blob: Blob) => void;
};

const MAX_SIDE = 2400; // same limit the server applies; keeps uploads well under 10 MB

/** Downscale and re-encode on the phone: a 12 MP photo can exceed the upload limit. */
async function shrink(blob: Blob): Promise<Blob> {
  try {
    const bmp = await createImageBitmap(blob, { imageOrientation: "from-image" });
    const s = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * s);
    c.height = Math.round(bmp.height * s);
    c.getContext("2d")!.drawImage(bmp, 0, 0, c.width, c.height);
    bmp.close();
    return await new Promise((res) => c.toBlob((b) => res(b ?? blob), "image/jpeg", 0.9));
  } catch {
    return blob; // let the server validate it
  }
}

/**
 * Live preview needs a secure context (HTTPS or localhost). Over plain HTTP on a local
 * network, or when camera permission is refused, fall back to the phone's own camera app
 * through <input capture>, which works everywhere.
 */
export function Camera({ mode, t, busy, onConfirm }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const cameraInput = useRef<HTMLInputElement>(null);
  const galleryInput = useRef<HTMLInputElement>(null);
  const [live, setLive] = useState<boolean | null>(null);
  const [shot, setShot] = useState<{ blob: Blob; url: string } | null>(null);

  const stop = useCallback(() => {
    stream.current?.getTracks().forEach((tr) => tr.stop());
    stream.current = null;
  }, []);

  const start = useCallback(async () => {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      setLive(false);
      return;
    }
    try {
      const s = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: mode === "selfie" ? "user" : { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
      });
      stream.current = s;
      setLive(true);
      if (video.current) {
        video.current.srcObject = s;
        await video.current.play().catch(() => undefined);
      }
    } catch {
      setLive(false);
    }
  }, [mode]);

  useEffect(() => {
    if (!shot) void start();
    return stop;
  }, [shot, start, stop]);

  useEffect(() => () => { if (shot) URL.revokeObjectURL(shot.url); }, [shot]);

  async function keep(blob: Blob) {
    stop();
    const small = await shrink(blob);
    setShot({ blob: small, url: URL.createObjectURL(small) });
  }

  function captureFrame() {
    const v = video.current;
    if (!v || !v.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    c.getContext("2d")!.drawImage(v, 0, 0);
    c.toBlob((b) => b && void keep(b), "image/jpeg", 0.92);
  }

  function fromFile(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) void keep(f);
  }

  const frame =
    mode === "document"
      ? "aspect-[85.6/54] w-[86%] rounded-[14px]"
      : "aspect-[3/4] w-[58%] rounded-[50%]";
  const primary =
    "h-14 rounded-xl bg-guilloche text-lg font-medium text-white transition-colors hover:bg-guilloche-deep disabled:opacity-60";
  const secondary = "h-12 rounded-xl border border-rule bg-sheet font-medium disabled:opacity-60";

  return (
    <div>
      <div className="guilloche relative overflow-hidden rounded-2xl bg-ink">
        <div className={mode === "document" ? "aspect-[4/3]" : "aspect-[3/4]"}>
          {shot ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={shot.url} alt="" className="h-full w-full bg-ink object-contain" />
          ) : live ? (
            <video
              ref={video}
              playsInline
              muted
              className={`h-full w-full object-cover ${mode === "selfie" ? "-scale-x-100" : ""}`}
            />
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-4 p-6 text-center text-white/90">
              <svg aria-hidden width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
                <path d="M4 8h3l2-3h6l2 3h3v11H4z" strokeLinejoin="round" />
                <circle cx="12" cy="13" r="3.5" />
              </svg>
              <p className="max-w-[16rem] text-base">{live === false ? t.nativeHint : ""}</p>
            </div>
          )}
        </div>
        {!shot && live && (
          <div aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className={`${frame} border-[3px] border-white/90 shadow-[0_0_0_200vmax_rgb(20_33_61/0.55)]`} />
          </div>
        )}
      </div>

      <div className="mt-5 flex flex-col gap-3">
        {shot ? (
          <>
            <button type="button" disabled={busy} onClick={() => onConfirm(shot.blob)} className={primary}>
              {busy ? t.uploading : t.usePhoto}
            </button>
            <button type="button" disabled={busy} onClick={() => setShot(null)} className={secondary}>
              {t.retake}
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => (live ? captureFrame() : cameraInput.current?.click())}
              className={primary}
            >
              {t.capture}
            </button>
            {/* No gallery for the face: a saved photo could be anyone's. */}
            {mode === "document" && (
              <button type="button" onClick={() => galleryInput.current?.click()} className={secondary}>
                {t.uploadInstead}
              </button>
            )}
          </>
        )}
        {/* Opens the phone's camera app directly. */}
        <input
          ref={cameraInput}
          type="file"
          accept="image/jpeg,image/png,image/webp"
          capture={mode === "selfie" ? "user" : "environment"}
          className="hidden"
          onChange={fromFile}
        />
        {/* Gallery / files, for people who already took the photo. */}
        <input ref={galleryInput} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={fromFile} />
      </div>
    </div>
  );
}
