export type ModeId = "v1" | "v2";
export type ModeStatus = "available" | "pending";

export interface ConsoleMode {
  id: ModeId;
  order: 1 | 2;
  title: string;
  tagline: string;
  description: string;
  status: ModeStatus;
  badge: string;
  href: string;
  external: boolean;
  highlights: string[];
}

export interface ModeEnv {
  v1Url?: string;
  v1Enabled?: boolean;
}

/**
 * The post-login mode selection list, in the required order:
 *   1. Voice Agents Console       (V1 — reference/fallback; details supplied by operator later)
 *   2. Voice Agents Console - V2  (MMA-VIE — current deployment & files)
 */
export function getModes(env: ModeEnv = {}): ConsoleMode[] {
  const v1Ready = Boolean(env.v1Url) && env.v1Enabled !== false;
  return [
    {
      id: "v1",
      order: 1,
      title: "Voice Agents Console",
      tagline: "Version 1 · Reference & fallback",
      description: v1Ready
        ? "Open the classic V1 console deployment."
        : "V1 stays untouched as the reference and fallback. It activates here as soon as the V1 deployment URL and sign-in handoff details are connected.",
      status: v1Ready ? "available" : "pending",
      badge: v1Ready ? "Available" : "Awaiting V1 details",
      href: v1Ready ? env.v1Url! : "",
      external: v1Ready ? /^https?:\/\//i.test(env.v1Url!) : false,
      highlights: ["Existing V1 workspace", "Untouched reference system", "Fallback console"],
    },
    {
      id: "v2",
      order: 2,
      title: "Voice Agents Console - V2",
      tagline: "MMA Voice Intelligence Engine",
      description:
        "Enter the current V2 workspace: self-hosted Gateway, Speech, Agent Runtime policy engine, Audio Engine and Model Registry.",
      status: "available",
      badge: "Current workspace",
      href: "/v2",
      external: false,
      highlights: ["Self-hosted AI inference", "Code-enforced campaign policy", "Current deployment & files"],
    },
  ];
}

export type ModeResolution =
  | { ok: true; mode: ModeId; href: string; external: boolean }
  | { ok: false; mode: ModeId; reason: string };

export function resolveModeTarget(mode: string, env: ModeEnv = {}): ModeResolution {
  if (mode !== "v1" && mode !== "v2") {
    return { ok: false, mode: "v2", reason: "Unknown mode" };
  }
  const selected = getModes(env).find((m) => m.id === mode)!;
  if (selected.status !== "available") {
    return {
      ok: false,
      mode,
      reason: "Voice Agents Console (V1) is not connected yet. V1 deployment details are pending.",
    };
  }
  return { ok: true, mode, href: selected.href, external: selected.external };
}
