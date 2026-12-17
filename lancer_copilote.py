"""Lancement facultatif : python3 lancer_copilote.py à la place de python3 server.py."""
import json

import copilot
import server
import centre
from purchase import protection


class CopilotHandler(server.Handler):
    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        if not self.path.startswith("/assets/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def local(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and hosts[0] in (f"localhost:{server.PORT}", f"127.0.0.1:{server.PORT}")

    def do_GET(self):
        if not self.local():
            return self.send_json({"error": "Hôte non autorisé"}, 403)
        if self.path != "/securite":
            return super().do_GET()
        con = server.T.db()
        try:
            body = centre.page(con, server.T.load_config())
            self.send_html(server.layout(con, "__guard", "Centre de sécurité", body))
        finally:
            con.close()

    def send_html(self, body, code=200):
        if code == 200 and "</body>" in body:
            marker = 'href="/purchase"><span class="t">'
            if marker in body:
                pos = body.rfind("<a ",0,body.index(marker))
                if pos >= 0:
                    body = body[:pos] + '<a class="nav" href="/securite"><span class="t">Centre de sécurité</span></a>' + body[pos:]
            head, _, tail = body.rpartition("</body>")
            body = head + copilot.WIDGET + "</body>" + tail
        return super().send_html(body, code)

    def do_POST(self):
        if not self.local():
            return self.send_json({"error": "Hôte non autorisé"}, 403)
        if self.path in ("/securite/stop", "/api/copilot") or self.path.startswith("/purchase/"):
            if self.headers.get_all("Origin", []) != ["http://" + self.headers["Host"]]:
                return self.send_json({"error": "Origine refusée"}, 403)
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
        if self.path != "/api/copilot":
            return super().do_POST()
        origin = self.headers.get("Origin")
        if origin not in (f"http://localhost:{server.PORT}", f"http://127.0.0.1:{server.PORT}") or self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "local uniquement"}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError()
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError()
            question = payload["question"]
            if not isinstance(question, str) or not 0 < len(question.strip()) <= 300:
                raise ValueError()
        except (TypeError, ValueError, KeyError, RecursionError):
            return self.send_json({"error": "Question invalide"}, 400)
        con = server.T.db()
        try:
            result = copilot.insights(con, question, server.T.load_config())
            if result is None:
                result = copilot.answer(con, question, str(payload.get("topic", "")), str(payload.get("period", "")))
            return self.send_json(result)
        finally:
            con.close()


if __name__ == "__main__":
    server.Handler = CopilotHandler
    server.main()
