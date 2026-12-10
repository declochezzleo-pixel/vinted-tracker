const $ = id => document.getElementById(id);
chrome.storage.local.get(["code", "last"]).then(({code, last}) => {
  if (code) $("code").value = code;
  if (last) $("out").textContent = "Dernière liaison : " + new Date(last).toLocaleString("fr-FR");
});
$("go").onclick = async () => {
  $("out").className = ""; $("out").textContent = "Liaison…";
  try {
    const j = await link($("code").value.trim());
    $("out").className = "ok";
    $("out").textContent = "Compte Vinted relié" + (j.name ? " à « " + j.name + " »" : "") + ". Tu peux fermer.";
  } catch (e) { $("out").className = "err"; $("out").textContent = e.message; }
};
