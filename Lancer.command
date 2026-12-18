#!/bin/bash
# Double-clique sur ce fichier : le site s'ouvre dans ton navigateur.
cd "$(dirname "$0")" || exit 1
clear
echo "=========== VINTED TRACKER ==========="
echo

pause_and_exit() { echo; read -r -p "Appuie sur Entrée pour fermer…" _; exit 1; }

# Réutiliser la fenêtre sans tuer un processus et sans interrompre une opération.
if lsof -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Le port 8765 est déjà utilisé. Ferme l’ancienne version avant de relancer."
  pause_and_exit
fi

if ! python3 --version >/dev/null 2>&1; then
  echo "Python n'est pas installé. Accepte l'installation proposée par le Mac,"
  echo "puis double-clique à nouveau sur Lancer.command."
  xcode-select --install >/dev/null 2>&1
  pause_and_exit
fi

if ! python3 -c "import curl_cffi, cryptography, playwright" >/dev/null 2>&1; then
  echo "Installation des composants (une seule fois)…"
  python3 -m pip install --user -q -r requirements.txt 2>/dev/null \
    || python3 -m pip install --user -q --break-system-packages -r requirements.txt \
    || { echo "L'installation a échoué. Vérifie Python et ta connexion."; pause_and_exit; }
fi

# Le service privé est lancé seulement après activation sur ce Mac.
unset VT_QWEN_LOCAL VT_VISION_READY
vt_ollama_pid=""
vt_stop_ollama() {
  if [ -n "$vt_ollama_pid" ]; then
    kill "$vt_ollama_pid" 2>/dev/null
    wait "$vt_ollama_pid" 2>/dev/null
    vt_ollama_pid=""
  fi
}
trap vt_stop_ollama EXIT
trap 'exit 130' INT TERM HUP

vt_start_ollama() {
  local bin choice state ready n
  state="$HOME/Library/Application Support/Vinted Tracker"
  [ "${VT_SANS_IA:-0}" != 1 ] || return 1
  if [ ! -f "$state/qwen3-4b" ]; then
    case "$(sysctl -n machdep.cpu.brand_string 2>/dev/null)" in
      *"Apple M5"*) ;;
      *) [ "${VT_ACTIVER_IA:-0}" = 1 ] || return 1 ;;
    esac
    echo "Copilote Qwen3 sur ce Mac · environ 2,5 Go à télécharger une fois."
    read -r -p "Activer la compréhension du français avec Ollama ? [o/N] " choice
    case "$choice" in o|O|oui|Oui|OUI) ;; *) return 1 ;; esac
  fi
  bin="$(command -v ollama)"
  if [ ! -x "$bin" ]; then bin="/Applications/Ollama.app/Contents/Resources/ollama"; fi
  if [ ! -x "$bin" ]; then
    echo "Glisse Ollama dans Applications depuis le site officiel."
    open "https://ollama.com/download/mac"
    read -r -p "Entrée après installation, ou c pour continuer sans IA. " choice
    [ -z "$choice" ] || return 1
    if [ ! -x "$bin" ]; then bin="$(command -v ollama)"; fi
    [ -x "$bin" ] || { echo "Ollama introuvable."; return 1; }
  fi
  if lsof -nP -iTCP:11435 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Le port local 11435 est occupé, aucun autre service ne sera utilisé."
    return 1
  fi
  export OLLAMA_HOST=127.0.0.1:11435 OLLAMA_NO_CLOUD=1
  unset OLLAMA_ORIGINS OLLAMA_DEBUG
  "$bin" serve >/dev/null 2>&1 &
  vt_ollama_pid=$!
  ready=0
  for ((n=0; n<30; n++)); do
    sleep 0.3
    kill -0 "$vt_ollama_pid" 2>/dev/null || break
    if "$bin" list >/dev/null 2>&1; then ready=1; break; fi
  done
  [ "$ready" = 1 ] || { echo "Impossible de démarrer Ollama."; return 1; }
  if ! "$bin" show qwen3:4b >/dev/null 2>&1; then
    if [ -f "$state/qwen3-4b" ]; then
      read -r -p "Modèle absent. Télécharger à nouveau les 2,5 Go ? [o/N] " choice
      case "$choice" in o|O|oui|Oui|OUI) ;; *) return 1 ;; esac
    fi
    "$bin" pull qwen3:4b || return 1
  fi
  kill -0 "$vt_ollama_pid" 2>/dev/null || return 1
  echo "Vérification du modèle sur une question fictive…"
  python3 ia_locale.py || return 1
  mkdir -p "$state" && touch "$state/qwen3-4b"
  if [ ! -f "$state/verification-fr-v1" ]; then
    echo "Essai de cinq questions en français sans données du carnet…"
    python3 ia_locale.py --verifier
    local result=$?
    if [ "$result" -lt 2 ]; then touch "$state/verification-fr-v1"; fi
    if [ "$result" -ne 0 ]; then
      echo "Certaines formulations restent incertaines. Vérifie la période et le chiffre affichés."
    fi
  fi
  export VT_QWEN_LOCAL=1
  echo "Copilote Qwen3 prêt · modifications locales sur confirmation."
  if "$bin" show gemma3:4b >/dev/null 2>&1; then
    export VT_VISION_READY=1
  elif [ "${VT_VISION:-0}" = 1 ]; then
    read -r -p "Télécharger Gemma 3 pour les photos (environ 3,4 Go) ? [o/N] " choice
    case "$choice" in
      o|O|oui|Oui|OUI)
        if "$bin" pull gemma3:4b; then export VT_VISION_READY=1
        else echo "Vision indisponible. Le dialogue reste utilisable."; fi ;;
    esac
  fi
  return 0
}
if ! vt_start_ollama; then
  vt_stop_ollama
  echo "Copilote classique · les calculs du carnet restent disponibles."
fi

(sleep 2 && open http://localhost:8765) &
echo "Le site s'ouvre dans ton navigateur : http://localhost:8765"
echo "Laisse cette fenêtre ouverte (tu peux la réduire)."
echo "Pour tout arrêter : ferme cette fenêtre."
echo
caffeinate -i python3 lancer_copilote.py
