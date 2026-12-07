const STYLES: Record<string, string> = {
  approved: "text-guilloche bg-guilloche/10",
  declined: "text-seal bg-seal/10",
  review: "text-amber bg-amber/12",
  processing: "text-ink bg-ink/8",
  resubmission_required: "text-amber bg-amber/12",
};

const LABELS: Record<string, string> = {
  approved: "Approved",
  declined: "Declined",
  review: "Needs review",
  processing: "Checking",
  created: "Not started",
  in_progress: "In progress",
  canceled: "Canceled",
  expired: "Expired",
  resubmission_required: "Redo requested",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`inline-flex rounded-md px-2 py-0.5 text-sm font-medium ${STYLES[status] ?? "text-ink-soft bg-ink/5"}`}>
      {LABELS[status] ?? status}
    </span>
  );
}
