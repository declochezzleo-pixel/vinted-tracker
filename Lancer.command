#!/bin/bash
# Double-clique sur ce fichier : le site s'ouvre dans ton navigateur.
cd "$(dirname "$0")" || exit 1
clear
# Logo et nom en grand. Fenêtre trop étroite : version simple, pour ne pas casser le dessin.
echo
if [ "$(tput cols 2>/dev/null || echo 80)" -ge 79 ] && [ -f assets/banniere.txt ]; then
  cat assets/banniere.txt
else
  echo "=== VINTED TRACKER ==="
fi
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

(sleep 2 && open http://localhost:8765) &
echo "Le site s'ouvre dans ton navigateur : http://localhost:8765"
echo "Laisse cette fenêtre ouverte (tu peux la réduire)."
echo "Pour tout arrêter : ferme cette fenêtre."
echo
caffeinate -i python3 lancer_copilote.py
