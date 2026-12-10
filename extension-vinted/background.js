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
