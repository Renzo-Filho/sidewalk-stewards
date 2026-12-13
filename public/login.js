// The login page: plain script, no build step. The API sets the session cookie.
const params = new URLSearchParams(location.search);

// Only a path on this site: never "//other.site" or a full URL.
function nextPage() {
  const next = params.get("next") || "/";
  return /^\/(?![/\\])/.test(next) && !next.startsWith("/login.html") ? next : "/";
}

function show(id) {
  for (const form of document.querySelectorAll("form")) form.hidden = form.id !== id;
  document.querySelector(`#${id} input`).focus();
}

function errors(form, list) {
  const ul = form.querySelector(".errors");
  ul.replaceChildren(...list.map((text) => Object.assign(document.createElement("li"), { textContent: text })));
}

async function send(form, url, body) {
  const button = form.querySelector("button");
  button.disabled = true;
  errors(form, []);
  try {
    const res = await fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (res.ok) {
      if (params.get("then") === "close") {
        form.hidden = true;
        document.getElementById("done").hidden = false;
      } else {
        location.replace(nextPage());
      }
      return;
    }
    const data = await res.json().catch(() => ({}));
    errors(form, data.reasons ?? [typeof data.detail === "string" ? data.detail : `The server answered ${res.status}.`]);
  } catch {
    errors(form, ["The server could not be reached. Check your connection and try again."]);
  } finally {
    button.disabled = false;
  }
}

document.getElementById("login").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target.elements;
  send(e.target, "/api/auth/login", { username: f.username.value.trim().toLowerCase(), password: f.password.value });
});

document.getElementById("signup").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target.elements;
  if (f.password.value !== f.repeat.value) {
    errors(e.target, ["The two passwords differ."]);
    return;
  }
  send(e.target, "/api/auth/signup", {
    code: f.code.value.trim(), username: f.username.value.trim().toLowerCase(), password: f.password.value,
  });
});

for (const link of document.querySelectorAll('a[href^="#"]')) {
  link.addEventListener("click", (e) => { e.preventDefault(); show(link.getAttribute("href").slice(1)); });
}

// An invite link (/login.html?code=...) opens the form with the code filled in.
if (params.get("code")) {
  document.querySelector("#signup [name=code]").value = params.get("code");
  history.replaceState(null, "", location.pathname + (params.get("next") ? `?next=${encodeURIComponent(params.get("next"))}` : ""));
  show("signup");
} else {
  show("login");
}
