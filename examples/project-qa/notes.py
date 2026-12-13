"""Local scratch application for exercising the trusted QA runner."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import sqlite3

PAGE = b"""<!doctype html><title>Scratch notes</title>
<label>Note <input id="note"></label><button id="save">Save</button><p id="result">Ready</p>
<script>
document.querySelector('#save').onclick = async () => {
  const note = document.querySelector('#note').value;
  await fetch('/notes', {method: 'POST', body: JSON.stringify({note})});
  const notes = await (await fetch('/notes')).json();
  document.querySelector('#result').textContent = notes.join(', ');
};
</script>"""


class Notes(BaseHTTPRequestHandler):
    def send(self, code, body, mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            return self.send(200, PAGE, "text/html")
        if self.path == "/notes":
            notes = [r[0] for r in db.execute("SELECT note FROM notes ORDER BY id")]
            return self.send(200, json.dumps(notes).encode())
        self.send(404, b"null")

    def do_POST(self):
        if self.path != "/notes":
            return self.send(404, b"null")
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 1024:
                raise ValueError
            note = json.loads(self.rfile.read(length))["note"]
            if not isinstance(note, str) or not note.strip():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return self.send(400, b"null")
        with db:
            db.execute("INSERT INTO notes (note) VALUES (?)", (note,))
        self.send(201, b'{"saved":true}')


if __name__ == "__main__":
    db = sqlite3.connect(os.environ["QA_DB"])
    db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, note TEXT NOT NULL)")
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Notes).serve_forever()
