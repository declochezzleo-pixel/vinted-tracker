"""Lancement facultatif : python3 lancer_copilote.py à la place de python3 server.py."""
import json
import time
import math
from urllib.parse import parse_qs
import hashlib
import atelier
import copilot_service
import pilotage

import server
import centre
from purchase import protection


class CopilotHandler(server.Handler):
    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        # same-origin : sans cela, le navigateur envoie « Origin: null » sur les formulaires et le contrôle d’origine les refuse.
        self.send_header("Referrer-Policy", "same-origin")
        if not self.path.startswith("/assets/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def local(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and hosts[0] in (f"localhost:{server.PORT}", f"127.0.0.1:{server.PORT}")

    def do_GET(self):
        if not self.local():
            return self.send_json({"error": "Hôte non autorisé"}, 403)
        path,q = atelier.view(self.path)
        if path in ("/atelier.css", "/atelier.js", "/copilote.css", "/copilote.js"):
            data = (atelier.ROOT / path[1:]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ("text/css" if path.endswith("css") else "text/javascript")+"; charset=utf-8")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if copilot_service.get(self, self.path):
            return
        if path not in ("/copilote","/opportunities/marques","/securite","/","/feed","/atelier/flux","/t","/settings","/purchase"):
            return super().do_GET()
        if path=="/atelier/flux" and q.get("attendre")=="1" and q.get("version"):
            # Attendre le commit du direct sans garder de connexion SQLite ouverte.
            import live
            with live.feed_changed:
                live.feed_changed.wait_for(lambda: str(live.feed_revision)!=q.get("revision"), timeout=5)
        con = server.T.db()
        try:
            cfg = server.T.load_config()
            if path=="/atelier/flux":
                from live import STATE, feed_revision
                if q.get("alertes")=="1":
                    STATE["browser_notif_at"]=time.time()
                latest = con.execute("SELECT MAX(live_seq) FROM items WHERE live_seen=1").fetchone()[0]
                stamp = (feed_revision, latest, int(time.time()//45), cfg.get("niche_livraison_eur"),
                         cfg.get("frais_protection_pct"), cfg.get("frais_protection_fixe"),
                         cfg.get("alerte_marge_min_eur"), cfg.get("alerte_marge_min_pct"))
                version = hashlib.sha256(repr(stamp).encode()).hexdigest()[:20]
                response = dict(version=version, revision=feed_revision, status=server.live_status(), notify=bool(cfg.get("notifications",True)))
                if version!=q.get("version"):
                    response["rows"]=pilotage.stream(con,cfg)
                return self.send_json(response)
            if path=="/t":
                content = atelier.filter_detail(con,cfg,q.get("name",""))
                if not content:
                    return self.redirect("/filters")
            else:
                if path=="/copilote":
                    key,title,body="__copilote","Copilote",copilot_service.page()
                elif path=="/securite":
                    key,title,body="__guard","Centre de sécurité",centre.page(con,cfg)
                elif path=="/opportunities/marques":
                    key,title,body="__market","Explorer",atelier.brands(con,cfg,q)
                elif path=="/feed":
                    key,title,body="__feed","Flux direct",atelier.feed(cfg)
                elif path=="/purchase":
                    import ui_achat
                    key,title,body="__purchase","Auto Buy",ui_achat.page_purchase(con,cfg,q)
                elif path=="/settings":
                    key,title,body="__settings","Réglages",atelier.preferences(con,cfg)
                else:
                    key,title,body="__home","Accueil",atelier.home(con,cfg)
                content=server.layout(con,key,title,body)
            if q.get("msg"):
                content=content.replace("<main>",'<main><div class="msg">'+atelier.e(q["msg"])+'</div>',1)
            self.send_html(content)
        finally:
            con.close()

    def send_html(self, body, code=200):
        if code == 200 and "</body>" in body:
            body=atelier.decorate(body,self.path)
        return super().send_html(body, code)

    def do_POST(self):
        if not self.local():
            return self.send_json({"error": "Hôte non autorisé"}, 403)
        if self.path.startswith(("/securite/", "/atelier/", "/purchase/", "/filters/", "/carnet/", "/api/copilote/")) or self.path in ("/api/copilot","/api/copilot/filter"):
            if self.headers.get_all("Origin", []) != ["http://" + self.headers["Host"]]:
                return self.send_json({"error": "Origine refusée"}, 403)
        if self.path.startswith("/api/copilote/"):
            copilot_service.post(self, self.path)
            return
        if self.path == "/atelier/preferences":
            try:
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=2048:
                    raise ValueError()
                data=parse_qs(self.rfile.read(n).decode(),max_num_fields=6)
                settings={}
                for key,minimum in (("niche_livraison_eur",0),("frais_protection_pct",0),("frais_protection_fixe",0),
                                    ("alerte_marge_min_eur",15),("alerte_marge_min_pct",25)):
                    value=float(data[key][0])
                    if not math.isfinite(value) or not minimum<=value<=(100 if key.endswith("pct") else 10000):
                        raise ValueError()
                    settings[key]=round(value,2)
            except (KeyError,ValueError):
                return self.redirect("/settings","Vérifie les montants.","err")
            server.T.save_config(settings)
            return self.redirect("/settings","Préférences enregistrées")
        if self.path in ("/securite/stop", "/purchase/toggle"):
            con = server.T.db()
            try:
                protection.stop(con)
            finally:
                con.close()
            if self.path == "/purchase/toggle":
                return super().do_POST()
            self.close_connection = True
            return self.redirect("/securite")
        if self.path not in ("/api/copilot","/api/copilot/filter"):
            return super().do_POST()
        origin = self.headers.get("Origin")
        if origin not in (f"http://localhost:{server.PORT}", f"http://127.0.0.1:{server.PORT}") or self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "local uniquement"}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 12288:
                raise ValueError()
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError()
            if self.path == "/api/copilot/filter":
                import copilot_controls
                con=server.T.db()
                try:
                    message,status=copilot_controls.apply_filter(con,server.T.load_config(),payload)
                    if status==200:
                        server.WAKE.set()
                    return self.send_json({"message":message},status)
                finally:
                    con.close()
            question = payload["question"]
            if not isinstance(question, str) or not 0 < len(question.strip()) <= 300:
                raise ValueError()
        except (TypeError, ValueError, KeyError, RecursionError):
            return self.send_json({"error": "Question invalide"}, 400)
        con = server.T.db()
        try:
            import coach
            result = coach.respond(con, server.T.load_config(), payload)
            return self.send_json(result)
        finally:
            con.close()


if __name__ == "__main__":
    server.Handler = CopilotHandler
    server.main()
