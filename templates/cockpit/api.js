// Strip the private link before any asynchronous work or page navigation.
const page = location.hash.startsWith("#/");
const [fromLink, first, initialMark] = page ? [""] : location.hash.slice(1).split(".");
if (!page) history.replaceState(null, "", "/");

// Only the non-exportable wrapping key is shared by tabs on this origin. The
// encrypted link stays in the tab that opened it, so a copied address stays locked.
function result(operation) {
  return new Promise((resolve, reject) => {
    operation.onsuccess = () => resolve(operation.result);
    operation.onerror = () => reject(operation.error);
  });
}
async function reloadKey() {
  const candidate = await crypto.subtle.generateKey({name:"AES-GCM", length:256}, false, ["encrypt", "decrypt"]);
  const open = indexedDB.open("wade-cockpit", 1);
  // The database upgrade is exclusive, even if two private links open together.
  open.onupgradeneeded = () => open.result.createObjectStore("keys").put(candidate, "reload");
  const db = await result(open);
  try {
    return await result(db.transaction("keys").objectStore("keys").get("reload"));
  } finally { db.close(); }
}
async function privateLink() {
  let key, previous;
  try {
    sessionStorage.removeItem("wade"); // Discard any old plaintext copy.
    const saved = sessionStorage.getItem("wade-link");
    if (!saved && !fromLink) return;
    key = await reloadKey();
    if (saved) {
      const bytes = Uint8Array.from(atob(saved), c => c.charCodeAt(0));
      const data = await crypto.subtle.decrypt({name:"AES-GCM", iv:bytes.slice(0, 12)}, key, bytes.slice(12));
      previous = new TextDecoder().decode(data);
    }
  } catch { /* Missing storage or a lost key requires the original link. */ }
  if (!fromLink || fromLink === previous) return previous;
  try {
    sessionStorage.removeItem("wade-link");
    sessionStorage.removeItem("wade-view");
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith("wade-feedback-") || key.startsWith("wade-setup-")) sessionStorage.removeItem(key);
    }
    if (key) {
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const data = await crypto.subtle.encrypt({name:"AES-GCM", iv}, key, new TextEncoder().encode(fromLink));
      sessionStorage.setItem("wade-link", btoa(String.fromCharCode(...iv, ...new Uint8Array(data))));
    }
  } catch { /* The current page can still use the link in memory. */ }
  return fromLink;
}
const secret = await privateLink();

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
