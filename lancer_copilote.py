"""Lancement facultatif : python3 lancer_copilote.py à la place de python3 server.py."""
import json

import copilot
import server


class CopilotHandler(server.Handler):
    def send_html(self, body, code=200):
        if code == 200 and "</body>" in body:
            head, _, tail = body.rpartition("</body>")
            body = head + copilot.WIDGET + "</body>" + tail
        return super().send_html(body, code)

    def do_POST(self):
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
            question = payload["question"]
            if not isinstance(question, str) or not 0 < len(question.strip()) <= 300:
                raise ValueError()
        except (TypeError, ValueError, KeyError):
            return self.send_json({"error": "Question invalide"}, 400)
        con = server.T.db()
        try:
            result = copilot.answer(con, question, str(payload.get("topic", "")), str(payload.get("period", "")))
            return self.send_json(result)
        finally:
            con.close()


if __name__ == "__main__":
    server.Handler = CopilotHandler
    server.main()
