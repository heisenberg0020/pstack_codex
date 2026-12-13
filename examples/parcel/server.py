import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from packing import price

PAGE = b"""<!doctype html><meta charset="utf-8"><title>Parcel quote</title>
<h1>Parcel quote</h1><p>Calculate combined shipping for 5 and 8 units</p>
<button type="button" id="quote">Calculate</button><output id="result"></output>
<script>document.querySelector('#quote').onclick = async () => {
  const res = await fetch('/total');
  document.querySelector('#result').textContent = await res.text();
};</script>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            content, mime = PAGE, "text/html"
        elif self.path == "/total":
            content, mime = f"Parcel total USD {price('5+8')}".encode(), "text/plain"
        elif self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
