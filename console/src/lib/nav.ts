export interface NavItem {
  slug: string;
  label: string;
  href: string;
  live: boolean;
  unlocksIn: string;
  description: string;
}

export const LIVE_NAV: NavItem[] = [
  {
    slug: "overview",
    label: "Overview",
    href: "/v2",
    live: true,
    unlocksIn: "Now",
    description: "Live service health, mode status and roadmap progress.",
  },
  {
    slug: "simulator",
    label: "Testing Simulator",
    href: "/v2/simulator",
    live: true,
    unlocksIn: "Phase 4",
    description: "Run policy-enforced conversation turns through the Agent Runtime and Gateway.",
  },
  {
    slug: "validators",
    label: "Contract Validators",
    href: "/v2/validators",
    live: true,
    unlocksIn: "Phase 1",
    description: "Validate AgentVersion and CampaignPolicy JSON against the runtime contracts.",
  },
  {
    slug: "infrastructure",
    label: "Infrastructure",
    href: "/v2/infrastructure",
    live: true,
    unlocksIn: "Now",
    description: "Service readiness, Gateway routes, audio ports and registered models.",
  },
];

export const PLANNED_NAV: NavItem[] = [
  { slug: "dashboard", label: "Call Dashboard", href: "/v2/modules/dashboard", live: false, unlocksIn: "Phase 4 / 6", description: "Live and historical call KPIs derived from persisted session_events." },
  { slug: "agent-studio", label: "Agent Studio", href: "/v2/modules/agent-studio", live: false, unlocksIn: "Phase 6", description: "Create, version, publish and roll back immutable agent versions." },
  { slug: "multi-agent", label: "Multi-Agent Management", href: "/v2/modules/multi-agent", live: false, unlocksIn: "Phase 6", description: "Weighted campaign_agent assignments across multiple agents." },
  { slug: "campaigns", label: "Campaign Management", href: "/v2/modules/campaigns", live: false, unlocksIn: "Phase 6", description: "Campaign policies, calling windows, disclosures and compliance sign-off." },
  { slug: "persona-studio", label: "Persona & Prompt Studio", href: "/v2/modules/persona-studio", live: false, unlocksIn: "Phase 6", description: "Edit persona prompts, openings and tool schemas with diff preview." },
  { slug: "models", label: "Model Management", href: "/v2/modules/models", live: false, unlocksIn: "Phase 5", description: "Approve pinned STT/LLM/TTS/VAD/clone revisions and licences." },
  { slug: "voices", label: "Voice Library", href: "/v2/modules/voices", live: false, unlocksIn: "Phase 5", description: "Stock Kokoro voices and consented cloned voices." },
  { slug: "cloning-lab", label: "Voice Cloning Laboratory", href: "/v2/modules/cloning-lab", live: false, unlocksIn: "Phase 5", description: "Consent upload, clone job tracking and watermark verification." },
  { slug: "audio-lab", label: "Real-Time Audio Laboratory", href: "/v2/modules/audio-lab", live: false, unlocksIn: "Phase 4 media", description: "Live mic → STT → Runtime → TTS loop with barge-in latency probes." },
  { slug: "sandbox", label: "Sandbox", href: "/v2/modules/sandbox", live: false, unlocksIn: "Phase 6", description: "Isolated workspace testing before publishing versions." },
  { slug: "deployments", label: "Deployment Manager", href: "/v2/modules/deployments", live: false, unlocksIn: "Phase 8", description: "AWS environment promotion, canary and rollback controls." },
  { slug: "telephony", label: "Telephony Integration", href: "/v2/modules/telephony", live: false, unlocksIn: "Phase 7", description: "ViciBox SIP/RTP and AudioSocket trunk configuration." },
  { slug: "sessions", label: "Session Monitoring", href: "/v2/modules/sessions", live: false, unlocksIn: "Phase 4 / 6", description: "Live call transcripts, policy decisions and audit timeline." },
  { slug: "security", label: "Security & Users", href: "/v2/modules/security", live: false, unlocksIn: "Phase 6", description: "Console users, roles, V1/V2 mode access and session revocation." },
  { slug: "settings", label: "System Administration", href: "/v2/modules/settings", live: false, unlocksIn: "Phase 6", description: "Workspace settings, secrets references and retention policy." },
];

export const ALL_NAV = [...LIVE_NAV, ...PLANNED_NAV];
