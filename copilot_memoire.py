"""Conversations, souvenirs et actions du Copilote, dans une base séparée du tracker (copilote.db, jamais publiée)."""
import json
import os
import secrets
import sqlite3

import tracker as T

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, titre TEXT NOT NULL DEFAULT '', cree TEXT NOT NULL,
    maj TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation TEXT NOT NULL,
    role TEXT NOT NULL, contenu TEXT NOT NULL, donnees TEXT NOT NULL DEFAULT '{}', cree TEXT NOT NULL,
    FOREIGN KEY (conversation) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_messages ON messages(conversation, id);
CREATE TABLE IF NOT EXISTS souvenirs (id INTEGER PRIMARY KEY AUTOINCREMENT, texte TEXT NOT NULL UNIQUE, cree TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, conversation TEXT NOT NULL, genre TEXT NOT NULL,
    charge TEXT NOT NULL, apercu TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'attente', resultat TEXT, retour TEXT,
    cree TEXT NOT NULL, fait TEXT);
CREATE INDEX IF NOT EXISTS idx_actions ON actions(conversation, etat, cree);
"""
MAX_SOUVENIRS = 40


def chemin():
    return os.path.join(os.path.dirname(T.DB_PATH), "copilote.db")


def ouvrir():
    con = sqlite3.connect(chemin(), timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    try:
        os.chmod(chemin(), 0o600)
    except OSError:
        pass
    return con


def _date():
    return T.now().isoformat(timespec="milliseconds")


# ---------------------------------------------------------------- conversations

def creer(m, titre=""):
    cid = "c_" + secrets.token_hex(8)
    m.execute("INSERT INTO conversations VALUES (?,?,?,?)", (cid, titre[:80], _date(), _date()))
    m.commit()
    return cid


def existe(m, cid):
    return isinstance(cid, str) and m.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone() is not None


def ajouter(m, cid, role, contenu, donnees=None):
    cur = m.execute("INSERT INTO messages (conversation,role,contenu,donnees,cree) VALUES (?,?,?,?,?)",
                    (cid, role, contenu, json.dumps(donnees or {}, ensure_ascii=False), _date()))
    m.execute("UPDATE conversations SET maj=? WHERE id=?", (_date(), cid))
    m.commit()
    return cur.lastrowid


def titrer(m, cid, question):
    titre = " ".join(question.split())
    titre = titre if len(titre) <= 58 else titre[:56].rsplit(" ", 1)[0] + "…"
    m.execute("UPDATE conversations SET titre=? WHERE id=? AND titre=''", (titre, cid))
    m.commit()


def liste(m, limite=60):
    return [dict(r) for r in m.execute("""SELECT c.id,c.titre,c.maj,(SELECT count(*) FROM messages x
        WHERE x.conversation=c.id AND x.role='user') AS questions FROM conversations c
        WHERE EXISTS (SELECT 1 FROM messages x WHERE x.conversation=c.id) ORDER BY c.maj DESC LIMIT ?""", (limite,))]


def messages(m, cid, limite=None):
    rows = m.execute("SELECT * FROM messages WHERE conversation=? ORDER BY id DESC LIMIT ?", (cid, limite or 400)).fetchall()
    return [dict(id=r["id"], role=r["role"], contenu=r["contenu"], donnees=json.loads(r["donnees"]), cree=r["cree"])
            for r in reversed(rows)]


def renommer(m, cid, titre):
    m.execute("UPDATE conversations SET titre=? WHERE id=?", (" ".join(titre.split())[:80], cid))
    m.commit()


def supprimer(m, cid):
    m.execute("DELETE FROM actions WHERE conversation=?", (cid,))
    m.execute("DELETE FROM conversations WHERE id=?", (cid,))
    m.commit()


# ---------------------------------------------------------------- souvenirs contrôlables

def souvenirs(m):
    return [dict(r) for r in m.execute("SELECT id,texte,cree FROM souvenirs ORDER BY id")]


def retenir(m, texte):
    texte = " ".join(str(texte).split())[:240]
    if len(texte) < 4:
        raise ValueError("Souvenir vide.")
    if m.execute("SELECT count(*) FROM souvenirs").fetchone()[0] >= MAX_SOUVENIRS:
        raise ValueError(f"La mémoire contient déjà {MAX_SOUVENIRS} éléments. Supprimes-en un avant d’en ajouter.")
    m.execute("INSERT OR IGNORE INTO souvenirs (texte,cree) VALUES (?,?)", (texte, _date()))
    m.commit()
    return texte


def oublier(m, sid):
    n = m.execute("DELETE FROM souvenirs WHERE id=?", (sid,)).rowcount
    m.commit()
    return bool(n)


# ---------------------------------------------------------------- actions proposées

def proposer(m, cid, genre, charge, apercu, remplace=None):
    if remplace:
        m.execute("UPDATE actions SET etat='remplacee' WHERE id=? AND etat='attente'", (remplace,))
    aid = "a_" + secrets.token_hex(9)
    m.execute("INSERT INTO actions (id,conversation,genre,charge,apercu,cree) VALUES (?,?,?,?,?,?)",
              (aid, cid, genre, json.dumps(charge, ensure_ascii=False), json.dumps(apercu, ensure_ascii=False), _date()))
    m.commit()
    return aid


def action(m, aid):
    r = m.execute("SELECT * FROM actions WHERE id=?", (aid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    for k in ("charge", "apercu", "retour"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def en_attente(m, cid, genres=None):
    rows = m.execute("SELECT id,genre FROM actions WHERE conversation=? AND etat='attente' ORDER BY rowid DESC", (cid,)).fetchall()
    return [action(m, r["id"]) for r in rows if not genres or r["genre"] in genres]


def faites(m, cid, limite=6):
    return [action(m, r[0]) for r in m.execute(
        "SELECT id FROM actions WHERE conversation=? AND etat='faite' ORDER BY fait DESC LIMIT ?", (cid, limite))]


def etats(m, cid):
    return {r["id"]: dict(etat=r["etat"], resultat=r["resultat"] or "", annulable=r["etat"] == "faite" and bool(r["retour"]))
            for r in m.execute("SELECT id,etat,resultat,retour FROM actions WHERE conversation=?", (cid,))}


def reserver(m, aid, depuis, vers):
    """Passage atomique d'un état à un autre : un double clic n'exécute jamais deux fois."""
    n = m.execute("UPDATE actions SET etat=? WHERE id=? AND etat=?", (vers, aid, depuis)).rowcount
    m.commit()
    return n == 1


def conclure(m, aid, etat, resultat="", retour=None):
    m.execute("UPDATE actions SET etat=?,resultat=?,retour=?,fait=? WHERE id=?",
              (etat, resultat, json.dumps(retour, ensure_ascii=False) if retour else None, _date(), aid))
    m.commit()
