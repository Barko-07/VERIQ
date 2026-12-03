export class ApiError extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const res = await fetch(`/api/console${path}`, {
    ...rest,
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      "X-Veriq-Console": "1",
      ...(json !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(rest.headers ?? {}),
    },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    window.location.href = "/login";
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, typeof body?.detail === "string" ? body.detail : "request_failed");
  return body as T;
}

export type Session = {
  id: string;
  status: string;
  env: "test" | "live";
  external_ref: string | null;
  document_type: string | null;
  decision: string | null;
  reasons: string[];
  scores: {
    face_match?: number | null;
    liveness?: string;
    liveness_provider?: string;
    liveness_reasons?: string[];
    fraud_reasons?: string[];
    mrz_valid?: boolean;
    selfie_faces?: number;
  };
  phone_verified: boolean;
  created_at: string;
  completed_at: string | null;
};

export type SessionDetail = Session & {
  document: null | {
    format: string;
    document_type: string;
    issuing_country: string;
    surname: string;
    given_names: string;
    document_number: string;
    nationality: string;
    birth_date: string | null;
    sex: string;
    expiry_date: string | null;
    personal_number: string;
    checks: Record<string, boolean>;
    valid: boolean;
  };
  phone: string | null;
  review_note: string | null;
  artifacts: { id: string; kind: string; created_at: string }[];
};

export const REASONS: Record<string, string> = {
  mrz_not_found: "Couldn't read the document's machine-readable zone",
  mrz_checksum_failed: "Document check digits don't match: possible misread or tampering",
  document_expired: "Document has expired",
  underage: "Person is under the minimum age",
  document_face_not_found: "No face found on the document",
  selfie_face_not_found: "No face found in the selfie",
  multiple_faces: "More than one face in the selfie",
  face_mismatch: "Selfie doesn't match the document photo",
  face_match_low_confidence: "Face match is uncertain",
  liveness_failed: "Liveness check failed",
  liveness_not_verified: "Liveness wasn't checked automatically",
  phone_not_verified: "Phone number wasn't confirmed",
  processing_error: "Automatic checks failed to run",
  manual_document_check: "This document type is checked by a reviewer (no machine-readable zone)",
  document_type_mismatch: "The document isn't the type the person selected",
  pinfl_birth_date_mismatch: "Birth date in the PINFL doesn't match the document's birth date: possible forgery",
  pinfl_sex_mismatch: "Sex in the PINFL doesn't match the document: possible forgery",
  pinfl_invalid: "The PINFL isn't valid (impossible century or date)",
  birth_date_in_future: "Birth date is in the future",
  birth_date_implausible: "Birth date is implausible (over 120 years ago)",
  expiry_implausible: "Expiry date is implausibly far in the future",
  document_number_format: "Document number doesn't follow the Uzbek format (2 letters + 7 digits)",
  document_used_by_other_user: "This document was already approved for a different user",
  country_not_accepted: "The document was issued by a country you don't accept",
  nationality_mismatch: "The ID card's nationality differs from the issuing country",
  document_sides_mismatch: "The number or PINFL from the back (MRZ) wasn't found on the front: the two sides may be from different cards",
  auto_approve_disabled:"All checks passed; automatic approval is off for this mode, so a reviewer confirms",
};

/** Why the liveness check didn't pass (scores.liveness_reasons). */
export const LIVENESS_REASONS: Record<string, string> = {
  face_not_found: "No face in some frames",
  multiple_faces: "More than one face in the frames",
  pose_center_not_met: "Didn't look straight at the camera",
  pose_left_not_met: "Head didn't turn left as asked",
  pose_right_not_met: "Head didn't turn right as asked",
  identity_changed: "A different person appeared during the check",
};

export function fmtDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export const DOC_TYPES: Record<string, string> = {
  passport: "Passport",
  id_card: "ID card",
  driving_licence: "Driver's licence",
  residence_permit: "Residence permit",
};
