interface Bucket {
  failures: number;
  windowStart: number;
}

const buckets = new Map<string, Bucket>();
const WINDOW_MS = 5 * 60 * 1000;
const MAX_FAILURES = 10;

export function checkLoginAllowed(key: string, now = Date.now()): boolean {
  const b = buckets.get(key);
  if (!b || now - b.windowStart >= WINDOW_MS) return true;
  return b.failures < MAX_FAILURES;
}

export function recordLoginFailure(key: string, now = Date.now()): void {
  // Evict oldest entries instead of clearing everything: clear() would let
  // an attacker wipe all failure counters by flooding distinct keys.
  // NOTE: this limiter is per-process memory. On multi-instance/serverless
  // deployments (Vercel) it is best-effort only — put a shared store
  // (Redis/Upstash) in front when that topology goes live.
  while (buckets.size > 10_000) {
    const oldest = buckets.keys().next().value as string | undefined;
    if (oldest === undefined) break;
    buckets.delete(oldest);
  }
  const b = buckets.get(key);
  if (!b || now - b.windowStart >= WINDOW_MS) {
    buckets.set(key, { failures: 1, windowStart: now });
  } else {
    b.failures += 1;
  }
}

export function clearLoginFailures(key: string): void {
  buckets.delete(key);
}
