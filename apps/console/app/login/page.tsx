"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", { method: "POST", json: { email, password } });
      window.location.href = "/";
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 429
          ? "Too many sign-in attempts. Wait 15 minutes and try again."
          : "Email or password is wrong.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-dvh md:grid-cols-[1fr_minmax(420px,520px)]">
      <div className="guilloche hidden bg-ink md:flex md:flex-col md:justify-end md:p-12">
        <p className="max-w-sm text-2xl leading-snug font-medium text-white">
          Review identity checks, manage API keys and see who was verified.
        </p>
        <p aria-hidden className="mt-10 font-mrz text-[13px] tracking-[0.18em] text-white/45">
          VERIQ&lt;&lt;CONSOLE&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;&lt;
        </p>
      </div>
      <div className="flex items-center px-6">
        <form onSubmit={submit} className="mx-auto w-full max-w-sm">
          <p className="text-xl font-semibold tracking-tight">VERIQ</p>
          <h1 className="mt-8 text-2xl font-semibold tracking-tight">Sign in to the console</h1>
          <label className="mt-8 block text-sm font-medium" htmlFor="email">Work email</label>
          <input
            id="email" type="email" autoComplete="username" required value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1.5 h-11 w-full rounded-lg border border-rule bg-sheet px-3"
          />
          <label className="mt-4 block text-sm font-medium" htmlFor="password">Password</label>
          <input
            id="password" type="password" autoComplete="current-password" required value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1.5 h-11 w-full rounded-lg border border-rule bg-sheet px-3"
          />
          {error && <p role="alert" className="mt-4 text-sm text-seal">{error}</p>}
          <button
            disabled={busy}
            className="mt-6 h-11 w-full rounded-lg bg-guilloche font-medium text-white hover:bg-guilloche-deep disabled:opacity-60"
          >
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </main>
  );
}
