(() => {
  const $ = id => document.getElementById(id);
  const go = $("go");
  let revision = 0;

  function show(state, title, detail, action) {
    $("panel").dataset.state = state;
    $("state").textContent = title;
    $("out").textContent = detail;
    $("action").textContent = action;
    go.disabled = state === "pending";
  }

  function failure(message) {
    let detail = message || "Vérifie que le tracker est ouvert et que tu es connecté à Vinted.";
    if (/failed to fetch|networkerror|tracker injoignable/i.test(detail)) {
      detail = "Lance le tracker avec Lancer.command sur ton Mac, puis réessaie.";
    } else if (detail.includes("pas connecté à Vinted")) {
      detail = "Ouvre Vinted dans ce navigateur et connecte-toi, puis relance la liaison.";
    }
    show("error", "Liaison non confirmée", detail, "Réessayer");
  }

  function success(name, last) {
    const date = new Date(last);
    const time = Number.isFinite(date.getTime())
      ? date.toLocaleString("fr-FR", {dateStyle: "medium", timeStyle: "short"}) : "";
    const detail = [name ? "Profil du tracker · " + name : "", time].filter(Boolean).join("\n");
    show("ok", "Dernière liaison réussie", detail, "Actualiser la liaison");
  }

  async function refresh() {
    if (go.disabled) return;
    const current = ++revision;
    try {
      const {last, name, error} = await chrome.storage.local.get(["last", "name", "error"]);
      if (current !== revision) return;
      if (error) failure(error);
      else if (last) success(name, last);
      else show("idle", "Liaison automatique", "Ouvre Vinted dans ce navigateur et connecte-toi. Garde le tracker ouvert sur ton Mac.", "Relier mon compte Vinted");
    } catch {
      if (current === revision) failure("Impossible de lire la dernière liaison. Relance-la pour vérifier ton compte.");
    }
  }

  go.onclick = async () => {
    if (go.disabled) return;
    ++revision;
    show("pending", "Liaison en cours", "Vérification de la connexion au tracker local…", "Connexion en cours…");
    try {
      const result = await link();
      await chrome.storage.local.set({error: ""});
      success(result.name, Date.now());
    } catch (e) {
      failure(e.message);
    }
  };
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && ["last", "name", "error"].some(key => key in changes)) refresh();
  });
  refresh();
})();
