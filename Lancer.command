#!/bin/bash
# Double-clique sur ce fichier : le site s'ouvre dans ton navigateur.
cd "$(dirname "$0")" || exit 1
clear
echo "=========== VINTED TRACKER ==========="
echo

pause_and_exit() { echo; read -r -p "Appuie sur Entrée pour fermer…" _; exit 1; }

# Une ancienne version tourne encore ? On l'arrête pour lancer la nouvelle.
# Ne jamais arrêter les clients connectés (notamment Chrome) ni un autre serveur.
OLD=$(lsof -nP -t -iTCP:8765 -sTCP:LISTEN 2>/dev/null | head -n 1)
if [ -n "$OLD" ]; then
  if ! lsof -a -p "$OLD" -d cwd -Fn | grep -Fxq "n$(pwd -P)" || ! ps -p "$OLD" -o command= | grep -q 'server[.]py'; then
    echo "Le port 8765 est déjà utilisé par une autre application."
    pause_and_exit
  fi
  kill "$OLD" 2>/dev/null
  sleep 1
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
    || { echo "L'installation a échoué. Envoie une capture de cette fenêtre à Claude."; pause_and_exit; }
fi

(sleep 2 && open http://localhost:8765) &
echo "Le site s'ouvre dans ton navigateur : http://localhost:8765"
echo "Laisse cette fenêtre ouverte (tu peux la réduire)."
echo "Pour tout arrêter : ferme cette fenêtre."
echo
caffeinate -i python3 server.py
