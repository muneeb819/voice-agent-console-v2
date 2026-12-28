import { redirect } from "next/navigation";
import { currentSession } from "@/lib/auth-server";

export const dynamic = "force-dynamic";

export default async function Home() {
  const session = await currentSession();
  if (!session) redirect("/login");
  // A signed-in user with no mode chosen for this login always picks a mode first.
  if (session.mode === "v2") redirect("/v2");
  redirect("/select-mode");
}
