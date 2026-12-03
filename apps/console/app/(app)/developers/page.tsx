"use client";

import { useEffect, useState } from "react";
import { api, ApiError, fmtDate } from "@/lib/api";

type Key = { id: string; name: string; env: string; prefix: string; created_at: string; last_used_at: string | null; revoked: boolean };
type Hook = { id: string; url: string; env: "test" | "live"; enabled: boolean };

export default function DevelopersPage() {
  const [keys, setKeys] = useState<Key[]>([]);
  const [hooks, setHooks] = useState<Hook[]>([]);
  const [secret, setSecret] = useState<{ label: string; value: string } | null>(null);
  const [keyName, setKeyName] = useState("");
  const [keyEnv, setKeyEnv] = useState<"test" | "live">("test");
  const [hookUrl, setHookUrl] = useState("");
  const [hookEnv, setHookEnv] = useState<"test" | "live">("test");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    api<Key[]>("/api-keys").then(setKeys).catch(() => undefined);
    api<Hook[]>("/webhooks").then(setHooks).catch(() => undefined);
  };
  useEffect(load, []);

  async function createKey(e: React.FormEvent) {
    e.preventDefault();
    const r = await api<{ key: string }>("/api-keys", { method: "POST", json: { name: keyName, env: keyEnv } });
    setSecret({ label: "New API key", value: r.key });
    setKeyName("");
    load();
  }

  async function revoke(k: Key) {
    if (!confirm(`Revoke "${k.name || k.prefix}"? Apps using it stop working immediately.`)) return;
    await api(`/api-keys/${k.id}`, { method: "DELETE" });
    load();
  }

  async function addHook(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await api<{ secret: string }>("/webhooks", { method: "POST", json: { url: hookUrl, env: hookEnv } });
      setSecret({ label: "Signing secret for this webhook", value: r.secret });
      setHookUrl("");
      load();
    } catch (err) {
      setError(err instanceof ApiError ? `This URL can't be used: ${err.code}` : "The webhook wasn't added.");
    }
  }

  async function removeHook(h: Hook) {
    if (!confirm(`Stop sending events to ${h.url}?`)) return;
    await api(`/webhooks/${h.id}`, { method: "DELETE" });
    load();
  }

  return (
    <div className="max-w-4xl">
      <h1 className="text-2xl font-semibold tracking-tight">API keys & webhooks</h1>

      {secret && (
        <div role="status" className="mt-6 rounded-xl border border-guilloche/40 bg-guilloche/8 px-5 py-4">
          <p className="font-medium">{secret.label}</p>
          <p className="mt-1 text-sm text-ink-soft">Copy it now. For your security it won't be shown again.</p>
          <div className="mt-3 flex gap-2">
            <code className="min-w-0 flex-1 truncate rounded-lg border border-rule bg-sheet px-3 py-2 text-sm">{secret.value}</code>
            <button
              onClick={() => navigator.clipboard.writeText(secret.value)}
              className="rounded-lg bg-ink px-4 text-sm font-medium text-white"
            >
              Copy
            </button>
            <button onClick={() => setSecret(null)} className="rounded-lg border border-rule px-4 text-sm">Done</button>
          </div>
        </div>
      )}

      <section className="mt-10">
        <h2 className="text-lg font-semibold">API keys</h2>
        <p className="mt-1 text-ink-soft">Your server uses these to start verifications. Test keys never run real SMS and accept code 000000.</p>
        <form onSubmit={createKey} className="mt-4 flex flex-wrap gap-2">
          <input
            aria-label="Key name" placeholder="Name, e.g. Production server" value={keyName}
            onChange={(e) => setKeyName(e.target.value)}
            className="h-10 min-w-56 flex-1 rounded-lg border border-rule bg-sheet px-3"
          />
          <select
            aria-label="Mode" value={keyEnv} onChange={(e) => setKeyEnv(e.target.value as "test" | "live")}
            className="h-10 rounded-lg border border-rule bg-sheet px-3"
          >
            <option value="test">Test</option>
            <option value="live">Live</option>
          </select>
          <button className="h-10 rounded-lg bg-guilloche px-4 font-medium text-white hover:bg-guilloche-deep">Create key</button>
        </form>
        <div className="mt-4 overflow-x-auto rounded-xl border border-rule bg-sheet">
          <table className="w-full min-w-[600px] text-left">
            <thead className="border-b border-rule text-sm text-ink-soft">
              <tr>
                <th className="px-4 py-2.5 font-medium">Name</th>
                <th className="px-4 py-2.5 font-medium">Key</th>
                <th className="px-4 py-2.5 font-medium">Last used</th>
                <th className="px-4 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-rule">
              {keys.map((k) => (
                <tr key={k.id} className={k.revoked ? "text-ink-soft" : undefined}>
                  <td className="px-4 py-2.5">{k.name || "Unnamed"} {k.env === "live" ? "" : <span className="text-xs text-amber">test</span>}</td>
                  <td className="px-4 py-2.5"><code className="text-sm">{k.prefix}…</code></td>
                  <td className="px-4 py-2.5 text-sm">{k.last_used_at ? fmtDate(k.last_used_at) : "Never"}</td>
                  <td className="px-4 py-2.5 text-right">
                    {k.revoked ? <span className="text-sm">Revoked</span> : (
                      <button onClick={() => revoke(k)} className="text-sm text-seal hover:underline">Revoke</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-12">
        <h2 className="text-lg font-semibold">Webhooks</h2>
        <p className="mt-1 text-ink-soft">
          We send an event to these URLs when a verification finishes or needs review. Test and live events go to
          separate URLs, so a test approval can never reach your live system. Each request carries a
          Veriq-Signature header that you check with the signing secret.
        </p>
        <form onSubmit={addHook} className="mt-4 flex flex-wrap gap-2">
          <input
            aria-label="Webhook URL" type="url" required placeholder="https://api.anjirpay.uz/veriq/events" value={hookUrl}
            onChange={(e) => setHookUrl(e.target.value)}
            className="h-10 min-w-72 flex-1 rounded-lg border border-rule bg-sheet px-3"
          />
          <select
            aria-label="Mode" value={hookEnv} onChange={(e) => setHookEnv(e.target.value as "test" | "live")}
            className="h-10 rounded-lg border border-rule bg-sheet px-3"
          >
            <option value="test">Test events</option>
            <option value="live">Live events</option>
          </select>
          <button className="h-10 rounded-lg bg-guilloche px-4 font-medium text-white hover:bg-guilloche-deep">Add webhook</button>
        </form>
        {error && <p role="alert" className="mt-2 text-sm text-seal">{error}</p>}
        <ul className="mt-4 divide-y divide-rule rounded-xl border border-rule bg-sheet">
          {hooks.map((h) => (
            <li key={h.id} className="flex items-center justify-between gap-4 px-4 py-3">
              <span className="truncate">
                {h.url} {h.env === "test" && <span className="ml-1 text-xs text-amber">test</span>}
              </span>
              <button onClick={() => removeHook(h)} className="shrink-0 text-sm text-seal hover:underline">Remove</button>
            </li>
          ))}
          {hooks.length === 0 && <li className="px-4 py-6 text-ink-soft">No webhooks yet. Add your server's URL above.</li>}
        </ul>
      </section>
    </div>
  );
}
