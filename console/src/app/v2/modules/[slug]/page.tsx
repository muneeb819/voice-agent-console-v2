import Link from "next/link";
import { notFound } from "next/navigation";
import { PLANNED_NAV } from "@/lib/nav";

export default async function PlannedModulePage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const mod = PLANNED_NAV.find((m) => m.slug === slug);
  if (!mod) notFound();

  return (
    <>
      <div className="page-head">
        <div>
          <h1>{mod.label}</h1>
          <p>{mod.description}</p>
        </div>
        <span className="badge badge-warn">Unlocks in {mod.unlocksIn}</span>
      </div>
      <div className="card" style={{ maxWidth: 760 }}>
        <h2 className="section-title">Wired after its backend phase</h2>
        <p className="muted">
          Per the Console V2 plan, screens are built against real service APIs rather than mock data.
          This module activates as its backing endpoints land.
        </p>
        <div style={{ display: "flex", gap: 10, marginTop: 18, flexWrap: "wrap" }}>
          <Link href="/v2/validators" className="btn btn-sm">Validate contracts now</Link>
          <Link href="/v2/simulator" className="btn btn-sm">Open Testing Simulator</Link>
          <Link href="/v2/infrastructure" className="btn btn-ghost btn-sm">View Infrastructure</Link>
        </div>
      </div>
    </>
  );
}
