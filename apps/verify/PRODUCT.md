# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

People in Uzbekistan who are asked to verify their identity by a company that uses VERIQ. The first company is Anjir Pay. They open a one-time link on their own phone, often a budget Android on mobile data, sometimes a desktop browser. They range from young, app-fluent users to older people who rarely do anything like this. They want to get through the check quickly and go back to the service that sent them.

## Product Purpose

The VERIQ verify app is the hosted end-user part of a KYC service. It guides the person through:
1. consent;
2. phone confirmation by SMS code (when the company requires it);
3. choosing a document type and photographing the document (front, and back for two-sided cards);
4. a face check with active liveness: look straight, then head moves in random order (left, right, up);
5. a result screen, then a return to the company's redirect URL.

Success means a genuine person finishes on the first try, in about two minutes, and trusts that their data was handled properly.

## Positioning

VERIQ is a KYC service built for Uzbekistan: Uzbek passports and ID cards (including PINFL checks), data stored encrypted on servers in Uzbekistan, and Uzbek, Russian and English. It is sold to several companies, so the page carries VERIQ's brand and names the requesting company in its copy ("Anjir Pay asked you to verify your identity"). It is not white-labelled.

## Operating Context

- Opened from a link or a QR code, with a session token in the URL fragment. The session expires after about an hour.
- The camera needs HTTPS. Over plain HTTP the page falls back to the phone's own camera app for documents. Liveness has no upload fallback on purpose.
- Test mode shows a banner, and the SMS code is always 000000.
- The page talks only to `/api/client/*` through the app's own proxy. A strict Content Security Policy applies, so assets and models must be self-hosted.
- Scope of this record: the verify app only. The staff console (apps/console) is a separate surface and is out of scope for the current redesign.

## Capabilities and Constraints

- Languages: Uzbek (default), Russian, English. All copy is in `lib/i18n.ts`, and every string must exist in all three.
- Steps and errors are driven by the API (`lib/api.ts`). Error codes map to localised messages.
- Liveness: the server issues the challenge and judges the frames. Client-side signals are guidance only and never decide the outcome.
- Planned (backend later): live checks for eyes open/blink, image sharpness, a single face and head movement, shown to the user while they do the face step.
- Undecided: the visual identity of VERIQ beyond its name.

## Brand Commitments

- Name: VERIQ. The requesting company's name appears in copy, not as the page's brand.
- No existing logo file. The current look (paper/ink/teal "guilloche" palette, MRZ-style footer) is the incumbent, and a redesign may replace it.

## Evidence on Hand

- There are no real user testimonials, certification badges or usage numbers. Do not invent any.
- The liveness check is NOT certified (no iBeta / ISO 30107-3). Never claim certification or "bank-grade" security.
- Truthful claims available: data is encrypted and stored on servers in Uzbekistan; photos are used only for verification.

## Product Principles

1. **First try, under two minutes.** Every screen has one clear action. Retries come with a specific reason and a fix, never a generic "try again".
2. **Anyone can finish.** Plain words in three languages, large touch targets, works on low-end phones and slow networks.
3. **Earned trust.** Calm, serious and precise. Say exactly what happens to the person's data, and nothing more.
4. **Show progress honestly.** Indicators reflect what was actually done, not a timer.
5. **The server decides.** The UI guides; it never presents a client-side guess as a verdict.

## Accessibility & Inclusion

WCAG 2.2 AA. Large text and touch targets (at least 44px). Every camera instruction has a text equivalent and is announced to screen readers (aria-live). Respect reduced motion. Must work for older and less tech-confident users.
