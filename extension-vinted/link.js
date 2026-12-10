// Lit les cookies de vinted.fr de CE Chrome et les envoie au tracker local (localhost uniquement).
const TRACKER = "http://localhost:8765";
const LOGGED = ["refresh_token_web", "v_uid"];   // présents seulement quand on est connecté

async function vintedCookies() {
  const all = await chrome.cookies.getAll({domain: "vinted.fr"});
  return all.filter(c => c.domain.endsWith("vinted.fr"));
}

async function link(code) {
  if (!code) throw new Error("Colle d'abord le code de liaison affiché dans Réglages du tracker.");
  const cookies = await vintedCookies();
  if (!cookies.some(c => LOGGED.includes(c.name))) {
    throw new Error("Tu n'es pas connecté à Vinted dans ce Chrome : ouvre vinted.fr, connecte-toi, puis réessaie.");
  }
  const r = await fetch(TRACKER + "/api/vinted-link", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Link-Code": code},
    body: JSON.stringify({cookies, user_agent: navigator.userAgent})
  });
  let j = {};
  try { j = await r.json(); } catch (_) {}
  if (!r.ok) throw new Error(j.error || ("Tracker injoignable (" + r.status + "). Lance-le avec Lancer.command."));
  await chrome.storage.local.set({code, last: Date.now(), name: j.name || ""});
  return j;
}
