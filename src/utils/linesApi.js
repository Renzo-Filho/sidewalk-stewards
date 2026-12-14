// Lines mode's API (docs/lines.md). Each call resolves to { ok, status, etag, data }.
async function call(method, url, { etag, body } = {}) {
  const headers = {};
  if (etag) headers["If-Match"] = etag;
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(url, { method, headers, body: body && JSON.stringify(body), cache: "no-store" });
  return { ok: res.ok, status: res.status, etag: res.headers.get("ETag"), data: await parse(res) };
}

async function parse(res) {
  const text = await res.text();
  try { return text ? JSON.parse(text) : null; } catch { return text; /* not JSON: keep the text */ }
}

const task = (id) => `/api/lines/task/${encodeURIComponent(id)}`;

export const linesApi = {
  tasks:   ()                 => call("GET",  "/api/lines/tasks"),
  open:    (id)               => call("GET",  task(id)),
  save:    (id, etag, body)   => call("PUT",  task(id), { etag, body }),
  submit:  (id, etag)         => call("POST", `${task(id)}/submit`, { etag }),
  history: (id)               => call("GET",  `${task(id)}/history`),
  restore: (id, version, etag) => call("POST", `${task(id)}/restore/${version}`, { etag }),
  export:  ()                 => call("GET",  "/api/lines/export"),
};

// The reasons the server gave for a refusal, as lines of text, worded as given:
// {"reasons": [...]} or FastAPI's {"detail": ...} (a string, a list of errors, or {"reasons": [...]}).
export function reasons({ status, data }) {
  const detail = data?.detail;
  const list = data?.reasons ?? detail?.reasons
    ?? (typeof detail === "string" ? [detail] : null)
    ?? (Array.isArray(detail) ? detail.map((d) => (d.loc ? `${d.loc.join(".")}: ${d.msg}` : d.msg ?? JSON.stringify(d))) : null)
    ?? (typeof data === "string" && data ? [data] : []);
  return list.length ? list.map(String) : [`The server answered ${status}.`];
}

// Why the server refused a request, in its own words, as one line (used by polygons mode too).
export async function refusal(res) {
  return reasons({ status: res.status, data: await parse(res) }).join(" ");
}

// The last line of a model script's output that says something: a Python traceback ends
// with the error itself. The server labels the two streams "STDOUT:" and "STDERR:".
export function lastLine(text) {
  const lines = String(text ?? "").split("\n").map((l) => l.trim())
    .filter((l) => l && !/^(STDOUT|STDERR):$/.test(l));
  return lines.pop() ?? "";
}
