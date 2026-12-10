importScripts("link.js");
// Resynchronise la session toutes les 6 h pour qu'elle n'expire pas côté tracker.
chrome.runtime.onInstalled.addListener(() => chrome.alarms.create("resync", {periodInMinutes: 360}));
chrome.runtime.onStartup.addListener(() => chrome.alarms.create("resync", {periodInMinutes: 360}));
chrome.alarms.onAlarm.addListener(async a => {
  if (a.name !== "resync") return;
  const {code} = await chrome.storage.local.get("code");
  if (code) { try { await link(code); } catch (_) { /* tracker éteint ou déconnecté : on réessaiera */ } }
});
