// Sessions: tell the page when the API stopped accepting its session, so it can
// ask for a new login without leaving (and losing unsaved work).
export const SESSION_LOST = "stewards:session-lost";

// A 401 from a data route (not from the login routes themselves) means the session ended.
export function isSessionLoss(url, status, base) {
  if (status !== 401) return false;
  const { origin, pathname: path } = new URL(url, base);
  return origin === new URL(base).origin && (path.startsWith("/api/") || path.startsWith("/tiles/")) && !path.startsWith("/api/auth/");
}

// Every fetch the page makes goes through here: one place, all callers.
export function watchSessions(win = window) {
  const nativeFetch = win.fetch.bind(win);
  win.fetch = async (input, init) => {
    const res = await nativeFetch(input, init);
    const url = typeof input === "string" || input instanceof URL ? String(input) : input.url;
    if (isSessionLoss(url, res.status, win.location.href)) win.dispatchEvent(new Event(SESSION_LOST));
    return res;
  };
}
