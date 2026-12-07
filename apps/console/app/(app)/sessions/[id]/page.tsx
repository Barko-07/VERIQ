"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError, DOC_TYPES, fmtDate, LIVENESS_REASONS, REASONS, type SessionDetail } from "@/lib/api";

const KIND_LABEL: Record<string, string> = {
  document_front: "Document, front",
  document_back: "Document, back",
  selfie: "Selfie",
};

const CHECK_LABEL: Record<string, string> = {
  document_number: "Document number",
  birth_date: "Date of birth",
  expiry_date: "Expiry date",
  personal_number: "Personal number",
  composite: "Whole zone",
};

export default function SessionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [s, setS] = useState<SessionDetail | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<SessionDetail>(`/sessions/${id}`).then(setS).catch(() => setError("This verification doesn't exist or you can't see it."));
  }, [id]);

  async function decide(decision: "approved" | "declined" | "resubmission_required") {
    setBusy(true);
    setError(null);
    try {
      await api(`/sessions/${id}/review`, { method: "POST", json: { decision, note } });
      setS(await api<SessionDetail>(`/sessions/${id}`));
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? "Someone already decided this case." : "The decision wasn't saved. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (!s) {
    return <p className={error ? "text-seal" : "text-ink-soft"}>{error ?? "Loading…"}</p>;
  }

  const d = s.document;
  const face = s.scores.face_match;

  return (
    <div className="pb-28">
      <Link href="/" className="text-sm text-ink-soft hover:text-ink hover:underline">Verifications</Link>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">
          {d ? `${d.given_names} ${d.surname}`.trim() : "Unreadable document"}
        </h1>
        <StatusBadge status={s.status} />
        {s.env === "test" && <span className="text-sm text-amber">Test mode</span>}
      </div>
      <p className="mt-1 text-sm text-ink-soft">
        Started {fmtDate(s.created_at)}{s.external_ref ? `, your user ID ${s.external_ref}` : ""}
        {s.document_type ? `. Chose: ${DOC_TYPES[s.document_type] ?? s.document_type}` : ""}
      </p>

      {s.reasons.length > 0 && (
        <ul className="mt-6 space-y-1.5 rounded-xl border border-amber/30 bg-amber/8 px-5 py-4">
          {s.reasons.map((r) => (
            <li key={r} className="text-[0.95rem]">{REASONS[r] ?? r}</li>
          ))}
        </ul>
      )}

      <div className="mt-8 grid gap-8 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <section aria-label="Photos" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-2">
          {s.artifacts.map((a) => (
            <figure key={a.id} className={a.kind === "document_front" ? "sm:col-span-2" : undefined}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={`/api/console/sessions/${s.id}/artifacts/${a.id}`}
                alt={KIND_LABEL[a.kind] ?? a.kind}
                className="w-full rounded-xl border border-rule bg-ink/5 object-contain"
              />
              <figcaption className="mt-1.5 text-sm text-ink-soft">{KIND_LABEL[a.kind] ?? a.kind}</figcaption>
            </figure>
          ))}
          {s.artifacts.length === 0 && (
            <p className="text-ink-soft sm:col-span-2">Photos were deleted after the retention period.</p>
          )}
        </section>

        <section aria-label="Extracted data" className="space-y-6">
          <div className="rounded-xl border border-rule bg-sheet">
            <h2 className="border-b border-rule px-5 py-3 font-semibold">Document</h2>
            {d ? (
              <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2.5 px-5 py-4">
                <Field k="Type" v={d.document_type === "P" ? "Passport" : `ID card (${d.document_type})`} />
                <Field k="Issued by" v={d.issuing_country} />
                <Field k="Number" v={d.document_number} />
                <Field k="Personal number" v={d.personal_number || "—"} />
                <Field k="Nationality" v={d.nationality} />
                <Field k="Date of birth" v={d.birth_date ?? "—"} />
                <Field k="Sex" v={d.sex} />
                <Field k="Expires" v={d.expiry_date ?? "—"} />
              </dl>
            ) : (
              <p className="px-5 py-4 text-ink-soft">The machine-readable zone couldn't be read. Compare the photo by eye.</p>
            )}
            {d && (
              <div className="border-t border-rule px-5 py-4">
                <h3 className="text-sm font-medium text-ink-soft">Check digits</h3>
                <ul className="mt-2 grid grid-cols-2 gap-1.5 text-sm">
                  {Object.entries(d.checks).map(([k, ok]) => (
                    <li key={k} className={ok ? "text-guilloche" : "text-seal"}>
                      {ok ? "Matches" : "Doesn't match"}: {CHECK_LABEL[k] ?? k}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="rounded-xl border border-rule bg-sheet">
            <h2 className="border-b border-rule px-5 py-3 font-semibold">Person</h2>
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2.5 px-5 py-4">
              <Field k="Face match" v={face != null ? `${Math.round(face * 100)}% similarity` : "Not available"} />
              <Field k="Faces in selfie" v={String(s.scores.selfie_faces ?? "—")} />
              <Field
                k="Liveness"
                v={
                  s.scores.liveness === "not_configured"
                    ? "Not checked"
                    : s.scores.liveness === "superseded"
                      ? "Passed, but the selfie was replaced afterwards: the pass doesn't count"
                      : `${s.scores.liveness ?? "—"}${s.scores.liveness_provider === "veriq_basic" ? " (VERIQ basic head-turn check, not certified)" : ""}`
                }
              />
              {s.scores.liveness_reasons && s.scores.liveness_reasons.length > 0 && (
                <Field k="Liveness details" v={s.scores.liveness_reasons.map((r) => LIVENESS_REASONS[r] ?? r).join("; ")} />
              )}
              <Field k="Phone" v={s.phone ? `${s.phone}${s.phone_verified ? ", confirmed by SMS" : ", not confirmed"}` : "—"} />
            </dl>
          </div>

          {s.review_note && (
            <div className="rounded-xl border border-rule bg-sheet px-5 py-4">
              <h2 className="font-semibold">Reviewer note</h2>
              <p className="mt-1 text-ink-soft">{s.review_note}</p>
            </div>
          )}
        </section>
      </div>

      {s.status === "review" && (
        <div className="fixed inset-x-0 bottom-0 border-t border-rule bg-sheet/95 backdrop-blur md:left-[240px]">
          <div className="flex flex-col gap-3 px-4 py-4 md:flex-row md:items-center md:px-10">
            <label htmlFor="note" className="sr-only">Note for the audit trail</label>
            <input
              id="note"
              placeholder="Note for the audit trail (optional)"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="h-11 flex-1 rounded-lg border border-rule bg-paper px-3"
            />
            <div className="flex gap-2">
              <button
                disabled={busy}
                onClick={() => decide("resubmission_required")}
                title="The photos are unusable (blur, glare, wrong document). The company starts a new verification."
                className="h-11 flex-1 rounded-lg border border-rule px-5 font-medium text-ink hover:bg-ink/5 disabled:opacity-60 md:flex-none"
              >
                Ask to redo
              </button>
              <button
                disabled={busy}
                onClick={() => decide("declined")}
                className="h-11 flex-1 rounded-lg border border-seal/40 px-5 font-medium text-seal hover:bg-seal/5 disabled:opacity-60 md:flex-none"
              >
                Decline
              </button>
              <button
                disabled={busy}
                onClick={() => decide("approved")}
                className="h-11 flex-1 rounded-lg bg-guilloche px-5 font-medium text-white hover:bg-guilloche-deep disabled:opacity-60 md:flex-none"
              >
                Approve
              </button>
            </div>
          </div>
          {error && <p role="alert" className="px-4 pb-3 text-sm text-seal md:px-10">{error}</p>}
        </div>
      )}
    </div>
  );
}

function Field({ k, v }: { k: string; v: string }) {
  return (
    <>
      <dt className="text-ink-soft">{k}</dt>
      <dd className="font-medium break-words">{v}</dd>
    </>
  );
}
