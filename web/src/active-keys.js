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
