"""Après vérification sur Vinted uniquement : python3 -m purchase.reconcile JOB_ID"""
import sys
import uuid
from .db import fetch_one, now_iso, insert
from .safety import cents


def resolve(con, job_id, paid_total):
    con.execute("BEGIN IMMEDIATE")
    try:
        job = fetch_one(con, """SELECT * FROM purchase_jobs WHERE id=? AND status='action_requise'
            AND payment_started_at IS NOT NULL AND payment_confirmed_at IS NULL
            AND error_code='payment_uncertain'""", (job_id,))
        if not job:
            raise ValueError("Aucune soumission incertaine à régulariser.")
        stamp = now_iso()
        paid = paid_total is not None
        amount = cents(paid_total) / 100 if paid else None
        if paid:
            insert(con, "purchase_spend", dict(id="ps_"+uuid.uuid4().hex,
                job_id=job_id, client_id=job["client_id"], rule_id=job["rule_id"],
                amount_eur=amount, spent_at=stamp, created_at=stamp))
            con.execute("""UPDATE purchase_rules SET purchased_quantity=purchased_quantity+1,
                updated_at=? WHERE id=? AND client_id=?""", (stamp, job["rule_id"], job["client_id"]))
        status = "paid" if paid else "skipped"
        con.execute("""UPDATE purchase_jobs SET status=?, error_code=NULL, error_message=?,
            payment_started_at=?,payment_confirmed_at=?,completed_at=?,updated_at=? WHERE id=?""",
            (status, "verification_manuelle", job["payment_started_at"] if paid else None,
             stamp if paid else None, stamp, stamp, job_id))
        insert(con, "purchase_audit", dict(id="pa_"+uuid.uuid4().hex, job_id=job_id,
            client_id=job["client_id"], rule_id=job["rule_id"], item_id=job["item_id"],
            price_eur=amount, status=status, reason="verification_manuelle", created_at=stamp))
        con.commit()
    finally:
        if con.in_transaction:
            con.rollback()


if __name__ == "__main__":
    import tracker
    con = tracker.db()
    try:
        job_id = sys.argv[1]
        job = fetch_one(con, "SELECT item_id, payment_started_at FROM purchase_jobs WHERE id=?", (job_id,))
        if not job:
            raise SystemExit("Commande inconnue")
        print("Article", job["item_id"], "tentative UTC", job["payment_started_at"])
        print("Vérifiez la commande et le débit. En cas de doute, quittez sans valider.")
        value = input("Montant total débité en euros, ou NON PAYÉ si absence de débit confirmée : ").strip()
        if input("Confirmez en recopiant l’identifiant du dossier : ").strip() == job_id:
            resolve(con, job_id, None if value == "NON PAYÉ" else value.replace(",", "."))
            print("Vérification enregistrée. Aucun paiement lancé.")
    finally:
        con.close()
