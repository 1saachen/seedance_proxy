export function activeKeyList(keys = [], now = Date.now()) {
  let nextExpiry = null;
  const active = keys.filter((key) => {
    if (key.status !== 'active') return false;
    if (key.expiresAt == null) return true;
    const expiry = Date.parse(key.expiresAt);
    if (!Number.isFinite(expiry) || expiry <= now) return false;
    if (nextExpiry === null || expiry < nextExpiry) nextExpiry = expiry;
    return true;
  });
  return { keys: active, nextExpiry };
}

export function scheduleKeyExpiry(expiry, recheck, clock = globalThis) {
  let timer;
  function arm() {
    const remaining = expiry - clock.Date.now();
    if (remaining <= 0) recheck();
    else timer = clock.setTimeout(arm, Math.min(remaining, 2 ** 31 - 1));
  }
  arm();
  return () => clock.clearTimeout(timer);
}
