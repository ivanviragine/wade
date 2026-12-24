// Keep the private link out of history, page links, requests and local storage.
const page = location.hash.startsWith("#/");
const fromLink = page ? "" : location.hash.slice(1);
if (!page) history.replaceState(null, "", "/");
let secret = fromLink;
try {
  if (secret) sessionStorage.setItem("wade", secret);
  else secret = sessionStorage.getItem("wade");
} catch { /* Private browsing may disable storage. The current tab still works. */ }

export const linked = () => Boolean(secret);

export async function request(route, params, {keepalive = false} = {}) {
  const res = await fetch("/api/" + route, {
    method: "POST", headers: {"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
    body: JSON.stringify(params || {}), credentials: "omit", redirect: "error", keepalive,
  });
  if (res.status === 403) throw new Error("link");
  if (res.status === 400 && res.headers.get("content-type")?.includes("json")) {
    throw new Error((await res.json()).message, {cause:"workflow"});
  }
  if (!res.ok) throw new Error("unavailable");
  return res.json();
}
