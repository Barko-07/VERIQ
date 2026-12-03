// The one decorative element: a machine-readable-zone style strip that carries real progress info.
export function MrzStrip({ label, step, total }: { label: string; step: number; total: number }) {
  const line1 = `VERIQ<<${label}`.padEnd(30, "<").slice(0, 30);
  const line2 = `${step}<${total}<<`.padEnd(30, "<").slice(0, 30);
  return (
    <div
      aria-label={`${step} / ${total}`}
      role="img"
      className="mt-10 select-none border-t border-rule pt-4 font-mrz text-[13px] leading-6 tracking-[0.18em] text-ink-soft/90"
    >
      <div className="overflow-hidden whitespace-nowrap">{line1}</div>
      <div className="overflow-hidden whitespace-nowrap">
        {line2.split("").map((ch, i) => (
          <span key={i} className={i === 0 ? "text-guilloche" : undefined}>
            {ch}
          </span>
        ))}
      </div>
    </div>
  );
}
