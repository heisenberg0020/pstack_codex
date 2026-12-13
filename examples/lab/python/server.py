import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from calc import total

class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(f"""<button onclick="this.textContent='Sum {total('12,3')}'">Compute</button>""".encode())

HTTPServer(('127.0.0.1', int(os.environ['PORT'])), Dashboard).serve_forever()
