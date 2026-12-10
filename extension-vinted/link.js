// Lit les cookies de vinted.fr de CE Chrome et les envoie au tracker local (localhost uniquement).
const TRACKER = "http://localhost:8765";
const LOGGED = ["refresh_token_web", "v_uid"];   // présents seulement quand on est connecté

async function vintedCookies() {
  const all = await chrome.cookies.getAll({domain: "vinted.fr"});
  return all.filter(c => c.domain.endsWith("vinted.fr"));
}

async function trackerCode() {
  // Le tracker donne son code à l'extension (localhost seulement) : rien à copier.
  const r = await fetch(TRACKER + "/api/vinted-link/code");
  if (!r.ok) throw new Error("Tracker injoignable : lance-le avec Lancer.command.");
  return (await r.json()).code;
}

async function link(code) {
  if (!code) code = (await chrome.storage.local.get("code")).code || await trackerCode();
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

// Liaison automatique : au démarrage, toutes les 6 h et dès que la connexion Vinted change.
async function autoLink() {
  try { await link(); await chrome.storage.local.set({error: ""}); }
  catch (e) { await chrome.storage.local.set({error: e.message}); }
}
