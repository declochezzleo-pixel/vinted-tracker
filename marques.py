"""Catalogue des marques Vinted : importe toutes les marques listées sur /brands/by_letter/A…Z
dans ref_labels (kind='brand'), pour que le champ « Marques » des filtres les propose toutes.

Les marques apprises en cours de route (annonces, filtres importés) gardent leur fréquence et restent
en tête des suggestions ; celles du catalogue arrivent avec n=0 et ne modifient jamais un libellé appris.
"""
import re
import string
import threading
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

import tracker as T

LETTRES = list(string.ascii_uppercase)
DOMAINE = "www.vinted.fr"
VALIDITE_JOURS = 7
_BRAND_HREF = re.compile(r"^/brand/(\d+)-")
_COMPTEUR = re.compile(r"^[\d\s .,]+(articles?|items?)?$", re.I)
_verrou = threading.Lock()


class _Liens(HTMLParser):
    """Récupère (identifiant, nom) de chaque lien /brand/<id>-<slug> ; le nom est le premier texte du lien."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = {}
        self._vid = None
        self._textes = []
        self._prof = 0

    def handle_starttag(self, tag, attrs):
        if self._vid is not None:
            if tag == "a":
                self._prof += 1
            return
        if tag != "a":
            return
        m = _BRAND_HREF.match(dict(attrs).get("href") or "")
        if m:
            self._vid, self._textes, self._prof = m.group(1), [], 1

    def handle_endtag(self, tag):
        if self._vid is None or tag != "a":
            return
        self._prof -= 1
        if self._prof > 0:
            return
        nom = next((t for t in self._textes if not _COMPTEUR.match(t) and t.casefold() != "suivre"), None)
        if nom and self._vid not in self.out:
            self.out[self._vid] = nom
        self._vid = None

    def handle_data(self, data):
        if self._vid is not None:
            t = " ".join(data.split())
            if t:
                self._textes.append(t)


def parse_page(html_text):
    """{identifiant Vinted: nom} pour chaque marque d'une page /brands."""
    p = _Liens()
    p.feed(html_text or "")
    p.close()
    return p.out


def enregistrer(con, marques):
    """Ajoute les marques absentes ; renvoie le nombre de nouvelles."""
    avant = con.execute("SELECT COUNT(*) FROM ref_labels WHERE kind='brand'").fetchone()[0]
    con.executemany("""INSERT INTO ref_labels (kind, vid, name, n) VALUES ('brand', ?, ?, 0)
                       ON CONFLICT(kind, vid) DO NOTHING""", [(str(k), v) for k, v in marques.items()])
    con.commit()
    return con.execute("SELECT COUNT(*) FROM ref_labels WHERE kind='brand'").fetchone()[0] - avant


def a_jour(cfg, now=None):
    try:
        last = T.parse_iso(cfg["catalogue_marques_maj"])
    except (KeyError, TypeError, ValueError):
        return False
    return bool(last) and (now or datetime.now(timezone.utc)) - last < timedelta(days=VALIDITE_JOURS)


def synchroniser(con, cfg, domaine=DOMAINE, force=False, log=None):
    """Télécharge le catalogue lettre par lettre. Renvoie {'total', 'nouvelles', 'erreurs'} (ou {'skip': True})."""
    log = log or T.log
    if not force and a_jour(cfg):
        return {"skip": True}
    if not _verrou.acquire(blocking=False):
        return {"skip": True, "en_cours": True}
    try:
        v = T.client(domaine, cfg)
        trouvees, erreurs = {}, []
        for lettre in LETTRES:
            try:
                r = v.page(f"/brands/by_letter/{lettre}")
                if r.status_code != 200:
                    erreurs.append(f"{lettre}: HTTP {r.status_code}")
                    continue
                trouvees.update(parse_page(r.text))
            except Exception as e:
                erreurs.append(f"{lettre}: {e}")
        nouvelles = enregistrer(con, trouvees) if trouvees else 0
        if trouvees and len(erreurs) < len(LETTRES) // 2:
            T.save_config({"catalogue_marques_maj": T.iso(datetime.now(timezone.utc))})
        log(f"Catalogue des marques Vinted : {len(trouvees)} marques lues, {nouvelles} ajoutée(s)"
            + (f" — {len(erreurs)} lettre(s) en échec ({', '.join(erreurs[:3])})" if erreurs else ""))
        return {"total": len(trouvees), "nouvelles": nouvelles, "erreurs": erreurs}
    finally:
        _verrou.release()


def lancer_en_fond(log=None):
    """Synchronise dans un fil séparé si le catalogue a plus de 7 jours (sans bloquer le site)."""
    def run():
        con = None
        try:
            cfg = T.load_config()
            if cfg.get("catalogue_marques_auto", True) is False:
                return
            con = T.db()
            synchroniser(con, cfg, log=log)
        except Exception as e:
            (log or T.log)(f"Catalogue des marques : {e}")
        finally:
            if con is not None:
                con.close()
    t = threading.Thread(target=run, name="catalogue-marques", daemon=True)
    t.start()
    return t
