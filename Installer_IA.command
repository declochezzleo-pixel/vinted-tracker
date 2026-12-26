#!/bin/bash
# Double-clique une seule fois : installe l'IA locale du Copilote (environ 6,7 Go). Rien n'est envoyé en ligne.
set -u
VERSION="v0.40.26"
SOMME="9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c"
MODELE="${1:-gemma4:e4b-it-qat}"
DOSSIER="$HOME/Library/Application Support/VintedTracker/ollama"
echo "========= IA LOCALE DU COPILOTE ========="
fin() { echo; echo "$1"; read -r -p "Appuie sur Entrée pour fermer…" _; exit "$2"; }

[ "$(uname -m)" = "arm64" ] || fin "Il faut un Mac avec une puce Apple (M1 ou plus récent)." 1
LIBRE=$(df -g "$HOME" | awk 'NR==2 {print $4}')
[ "$LIBRE" -ge 12 ] || fin "Il faut 12 Go libres sur le disque. Il en reste $LIBRE." 1
mkdir -p "$DOSSIER"

if [ ! -x "$DOSSIER/bin/ollama" ]; then
  echo "1/2 · Téléchargement du moteur Ollama $VERSION…"
  TMP=$(mktemp -d)
  curl -fL --progress-bar -o "$TMP/ollama.tgz" "https://github.com/ollama/ollama/releases/download/$VERSION/ollama-darwin.tgz" || fin "Téléchargement impossible. Vérifie ta connexion." 1
  [ "$(shasum -a 256 "$TMP/ollama.tgz" | cut -d' ' -f1)" = "$SOMME" ] || fin "Le fichier reçu ne correspond pas à la version officielle. Installation arrêtée." 1
  mkdir -p "$TMP/bin" && tar -xzf "$TMP/ollama.tgz" -C "$TMP/bin" || fin "Extraction impossible." 1
  mv "$TMP/bin" "$DOSSIER/bin" || fin "Installation impossible dans $DOSSIER." 1
  rm -f "$TMP/ollama.tgz"; rmdir "$TMP" 2>/dev/null
fi

echo "2/2 · Téléchargement du modèle $MODELE…"
export OLLAMA_HOST="127.0.0.1:11435" OLLAMA_MODELS="$DOSSIER/models" OLLAMA_NO_CLOUD=1
LANCE=""
if ! curl -s -m 2 "http://$OLLAMA_HOST/api/version" >/dev/null; then
  "$DOSSIER/bin/ollama" serve >>"$DOSSIER/ollama.log" 2>&1 &
  LANCE=$!
  for _ in $(seq 1 40); do curl -s -m 1 "http://$OLLAMA_HOST/api/version" >/dev/null && break; sleep .5; done
fi
"$DOSSIER/bin/ollama" pull "$MODELE"; CODE=$?
[ -n "$LANCE" ] && kill "$LANCE" 2>/dev/null
[ "$CODE" -eq 0 ] || fin "Le modèle n'a pas été téléchargé. Relance ce fichier, le téléchargement reprendra." 1
fin "C'est prêt. Ouvre le tracker puis le Copilote." 0
