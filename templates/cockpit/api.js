// Keep the private link out of history, page links, requests and local storage.
const page = location.hash.startsWith("#/");
const [fromLink, first, initialMark] = page ? [""] : location.hash.slice(1).split(".");
if (!page) history.replaceState(null, "", "/");
let secret = fromLink;
try {
  // A new link belongs to a new `wade ui`, which starts with everything.
  if (secret && secret !== sessionStorage.getItem("wade")) sessionStorage.removeItem("wade-view");
  if (secret) sessionStorage.setItem("wade", secret);
  else secret = sessionStorage.getItem("wade");
} catch { /* Private browsing may disable storage. The current tab still works. */ }

// `wade ui --project` starts there. Only the first page of that link does.
export const firstProject = first;
export const firstMark = initialMark;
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
