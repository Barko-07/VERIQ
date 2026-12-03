"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Me = { email: string; role: string; company: string };

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => { api<Me>("/me").then(setMe).catch(() => undefined); }, []);

  const nav = [
    { href: "/", label: "Verifications", active: path === "/" || path.startsWith("/sessions") },
    ...(me?.role === "owner" ? [{ href: "/developers", label: "API keys & webhooks", active: path.startsWith("/developers") }] : []),
  ];

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    window.location.href = "/login";
  }

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[240px_1fr]">
      <aside className="flex flex-col border-b border-rule bg-sheet px-4 py-4 md:min-h-dvh md:border-r md:border-b-0 md:py-6">
        <div className="px-2">
          <p className="text-lg font-semibold tracking-tight">VERIQ</p>
          <p className="text-sm text-ink-soft">{me?.company ?? " "}</p>
        </div>
        <nav className="mt-4 flex gap-1 md:mt-8 md:flex-col">
          {nav.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={n.active ? "page" : undefined}
              className={`rounded-lg px-3 py-2 ${n.active ? "bg-ink text-white" : "text-ink-soft hover:bg-paper hover:text-ink"}`}
            >
              {n.label}
            </Link>
          ))}
        </nav>
        <div className="mt-3 flex items-center justify-between gap-3 px-2 text-sm md:mt-auto md:block md:pt-6">
          <p className="truncate text-ink-soft">{me?.email}</p>
          <button onClick={logout} className="mt-1 text-guilloche hover:underline">Sign out</button>
        </div>
      </aside>
      <main className="min-w-0 px-4 py-6 md:px-10 md:py-8">{children}</main>
    </div>
  );
}
