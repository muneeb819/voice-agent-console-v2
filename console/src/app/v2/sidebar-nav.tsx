"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LIVE_NAV, PLANNED_NAV } from "@/lib/nav";

export function SidebarNav() {
  const pathname = usePathname();
  return (
    <nav>
      <div className="nav-group-label">Workspace</div>
      <div className="nav-list">
        {LIVE_NAV.map((item) => {
          const active = item.href === "/v2" ? pathname === "/v2" : pathname.startsWith(item.href);
          return (
            <Link key={item.slug} href={item.href} className={`nav-link ${active ? "active" : ""}`}>
              <span>{item.label}</span>
              <span className="dot" style={{ color: "var(--ok)" }} />
            </Link>
          );
        })}
      </div>
      <div className="nav-group-label">Phase 6 Modules</div>
      <div className="nav-list">
        {PLANNED_NAV.map((item) => {
          const active = pathname.startsWith(item.href);
          return (
            <Link key={item.slug} href={item.href} className={`nav-link ${active ? "active" : ""}`}>
              <span>{item.label}</span>
              <span className="nav-tag">{item.unlocksIn}</span>
            </Link>
          );
        })}
      </div>
    </nav>
  );
}
