const $ = id => document.getElementById(id);
chrome.storage.local.get(["last", "name", "error"]).then(({last, name, error}) => {
  if (error) { $("out").className = "err"; $("out").textContent = error; }
  else if (last) { $("out").className = "ok"; $("out").textContent = "Relié" + (name ? " (" + name + ")" : "") + " le " + new Date(last).toLocaleString("fr-FR"); }
});
$("go").onclick = async () => {
  $("out").className = ""; $("out").textContent = "Liaison…";
  try {
    const j = await link();
    $("out").className = "ok";
    $("out").textContent = "Compte Vinted relié" + (j.name ? " à « " + j.name + " »" : "") + ".";
  } catch (e) { $("out").className = "err"; $("out").textContent = e.message; }
};
