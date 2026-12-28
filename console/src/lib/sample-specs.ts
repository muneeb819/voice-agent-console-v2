// Valid contract v1.0 examples used by the V2 validator and browser test-call simulator.
// Aliases match config/gateway.routes.dev.json / gateway.routes.local.json.

export const SAMPLE_AGENT = {
  agent_id: "fe_warm",
  version: 1,
  status: "published",
  name: "Final Expense — Warm Outreach",
  language: "en",
  persona_prompt:
    "You are Maya, a polite, concise final-expense specialist calling on behalf of MMA Digital Labs. " +
    "Speak in short sentences, one question at a time. Never invent caller answers; use record_caller_fact " +
    "with an exact quote from the caller. Only request transfer once required facts and consent are recorded.",
  opening: "Hi, this is Maya calling back about the final expense information you requested. Is now a quick moment?",
  models: {
    stt: { alias: "whisper-large-v3-turbo" },
    llm: { alias: "qwen3-voice" },
    tts: { alias: "kokoro-82m" },
    voice: { voice: "af_heart", speed: 1.0 },
    llm_fallbacks: [],
  },
  functions: [
    {
      name: "record_caller_fact",
      description: "Record a fact only with an exact verbatim quote spoken by the caller.",
      builtin: true,
      parameters: {
        type: "object",
        properties: {
          name: { type: "string" },
          value: { type: "string" },
          quote: { type: "string" },
        },
        required: ["name", "value", "quote"],
      },
    },
    {
      name: "transfer_to_live_agent",
      description: "Transfer to a licensed agent after required facts and consent are verified.",
      builtin: true,
      parameters: { type: "object", properties: { reason: { type: "string" } } },
    },
    {
      name: "set_disposition",
      description: "Set the campaign disposition code.",
      builtin: true,
      parameters: {
        type: "object",
        properties: { disposition: { type: "string" } },
        required: ["disposition"],
      },
    },
    {
      name: "end_call",
      description: "Politely end the call.",
      builtin: true,
      parameters: { type: "object", properties: { reason: { type: "string" } } },
    },
  ],
};

export const SAMPLE_POLICY = {
  campaign_id: "fe_outbound",
  version: 1,
  max_concurrent_calls: 10,
  max_call_seconds: 600,
  calling_window: { start: "08:00:00", end: "21:00:00", days: [0, 1, 2, 3, 4, 5] },
  stop_phrases: ["stop calling", "do not call", "don't call", "remove me", "take me off"],
  disclosures: [
    {
      id: "call-recording",
      when: "opening",
      text: "This call may be recorded for quality and training purposes.",
    },
    {
      id: "transfer-notice",
      when: "before_transfer",
      text: "I'm connecting you with a licensed agent now; please hold for a moment.",
    },
  ],
  output_rules: [
    {
      id: "no-gov-affiliation",
      pattern: "\\b(medicare|government) (approved|official|endorsed)\\b",
      reason: "no government affiliation claims",
    },
    {
      id: "no-guaranteed-approval",
      pattern: "\\bguaranteed (approval|acceptance|coverage)\\b",
      reason: "no guaranteed underwriting claims",
    },
  ],
  transfer: { required_caller_facts: ["age_band"], require_caller_consent: true },
  allowed_dispositions: ["XFER", "NI", "DNC", "DQ", "CALLBK", "LANG"],
};
