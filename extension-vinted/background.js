importScripts("link.js");
function schedule() { chrome.alarms.create("resync", {periodInMinutes: 360}); autoLink(); }
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener(a => { if (a.name === "resync") autoLink(); });
// Dès que tu te connectes sur vinted.fr (ou que la session est renouvelée), on relie.
let pending = null;
chrome.cookies.onChanged.addListener(({cookie, removed}) => {
  if (removed || !cookie.domain.endsWith("vinted.fr") || !LOGGED.includes(cookie.name)) return;
  clearTimeout(pending);
  pending = setTimeout(autoLink, 3000);
});

// Only return listing analytics to the matching item page. No session data.
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message?.type !== "listing" || sender.id !== chrome.runtime.id || sender.frameId !== 0) return;
  const match = /^https:\/\/(?:www\.)?vinted\.fr\/items\/([1-9]\d{0,17})(?:[-/?#]|$)/.exec(sender.url || "");
  if (!match || match[1] !== message.id) return;
  fetch("http://localhost:8765/api/listing-insight?id=" + match[1],
        {cache:"no-store", signal:AbortSignal.timeout(8000), redirect:"error"})
    .then(r => { if (!r.ok) throw Error(); return r.json(); })
    .then(reply).catch(() => reply({unavailable:true}));
  return true;
});
