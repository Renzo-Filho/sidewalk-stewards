import { useEffect, useState } from "react";
import { SESSION_LOST } from "../utils/session";

// Who is logged in, a way out, and a notice when the session ends. The notice
// opens the login page in a new tab, so unsaved work on this page is kept.
export function AccountBar() {
  const [user, setUser] = useState(null);
  const [lost, setLost] = useState(false);

  useEffect(() => {
    fetch("/api/auth/me").then((r) => (r.ok ? r.json() : null)).then((d) => d && setUser(d.user)).catch(() => {});
    const onLost = () => setLost(true);
    window.addEventListener(SESSION_LOST, onLost);
    return () => window.removeEventListener(SESSION_LOST, onLost);
  }, []);

  // Back from the login tab: check the session again.
  useEffect(() => {
    if (!lost) return;
    const recheck = () => {
      fetch("/api/auth/me").then((r) => r.ok && r.json()).then((d) => {
        if (d?.user) { setUser(d.user); setLost(false); }
      }).catch(() => {});
    };
    window.addEventListener("focus", recheck);
    return () => window.removeEventListener("focus", recheck);
  }, [lost]);

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    location.assign("/login.html");
  }

  return (
    <>
      {lost && (
        <div className="sessionLost" role="alert">
          Your session has ended, so the last action was not saved. Your work is still on this page:{" "}
          <a href="/login.html?then=close" target="_blank" rel="noopener">log in again in a new tab</a>,
          then come back and repeat it.
        </div>
      )}
      {user && (
        <div className="accountBar">
          <span title="Logged in as">{user}</span>
          <button type="button" onClick={logout}>Log out</button>
        </div>
      )}
    </>
  );
}
