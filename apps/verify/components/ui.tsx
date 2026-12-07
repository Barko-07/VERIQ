/** Shared pieces of the e-gate world: buttons, the step rail, lamps and a small icon set. */

export const btnPrimary =
  "inline-flex h-14 w-full items-center justify-center gap-2 rounded-lg bg-graphite text-lg font-semibold text-white transition-colors hover:bg-graphite-2 disabled:bg-steel-deep disabled:text-muted";
export const btnSecondary =
  "inline-flex h-12 w-full items-center justify-center gap-2 rounded-lg border border-line bg-panel font-medium text-graphite transition-colors hover:bg-steel disabled:opacity-60";
export const btnLink = "min-h-11 text-[0.95rem] font-medium text-signal-ink underline-offset-4 hover:underline";
export const h1 = "text-[1.625rem] leading-tight font-bold tracking-[-0.01em] text-balance";
export const lead = "mt-2 text-muted";

type IconName = "arrow-left" | "arrow-right" | "arrow-up" | "target" | "check" | "cross" | "clock" | "lock" | "camera" | "chevron" | "phone" | "doc" | "face";

const PATHS: Record<IconName, string> = {
  "arrow-left": "M19 12H5m6-6-6 6 6 6",
  "arrow-right": "M5 12h14m-6-6 6 6-6 6",
  "arrow-up": "M12 19V5m-6 6 6-6 6 6",
  target: "M12 3v3m0 12v3M3 12h3m12 0h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z",
  check: "m5 12.5 4.5 4.5L19 7.5",
  cross: "M7 7l10 10M17 7 7 17",
  clock: "M12 7v5l3 2M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5z",
  camera: "M4 8h3l2-3h6l2 3h3v11H4zM12 9.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z",
  chevron: "m9 5 7 7-7 7",
  phone: "M8 3h8a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm3 15h2",
  doc: "M4 6h16v12H4zM7 10h4v5H7zM14 10h3M14 13h3",
  face: "M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3m-8 0H5a1 1 0 0 1-1-1v-3M9 10h.01M15 10h.01M9.5 15a3.5 3.5 0 0 0 5 0",
};

export function Icon({ name, size = 20, className }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" className={className}>
      <path d={PATHS[name]} />
    </svg>
  );
}

/** Five segments under the shell bar: done segments are green, the current one half-lit. */
export function StepRail({ current, total }: { current: number; total: number }) {
  return (
    <div className="flex gap-1" aria-hidden>
      {Array.from({ length: total }, (_, i) => (
        <span key={i} className="h-1 flex-1 overflow-hidden rounded-full bg-line">
          <span
            className="block h-full rounded-full bg-signal transition-[width] duration-500 ease-out"
            style={{ width: i < current ? "100%" : i === current ? "50%" : "0%" }}
          />
        </span>
      ))}
    </div>
  );
}

export type LampState = "idle" | "busy" | "ok" | "fail";

export function Lamp({ label, state, value }: { label: string; state: LampState; value: string }) {
  return (
    <div className="flex min-w-0 items-center gap-3 rounded-lg border border-line bg-panel px-3 py-2.5">
      <span className="lamp-dot" data-state={state} />
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-[0.95rem] leading-tight font-medium">{label}</span>
        <span
          className={`truncate text-sm leading-tight whitespace-nowrap tabular-nums ${state === "fail" ? "font-semibold text-alert" : state === "ok" ? "text-signal-ink" : "text-muted"}`}
        >
          {value}
        </span>
      </span>
    </div>
  );
}
