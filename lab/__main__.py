import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .runner import CASES, SIGNALS, execute

ROOT = Path(__file__).resolve().parent
ADDRESS = ("127.0.0.1", 8765)
HOST = "%s:%d" % ADDRESS


def page(record=False):
    reports = [json.loads(p.read_text()) for p in sorted((ROOT.parent / "measurements").glob("*.json"))]
    data = dict(cases=CASES, reports=reports,
                traces={case: execute(case) for case in CASES} if record else None)
    data["signals"] = SIGNALS
    data["profiles"] = {mode: {case: execute(case, mode == "strict") for case in SIGNALS}
                        for mode in ("strict", "advisory")} if record else None
    html = (ROOT / "index.html").read_text()
    if record:
        html = html.replace("<head>", """<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'none'">""")
    return (html.replace("/*STYLE*/", (ROOT / "lab.css").read_text())
            .replace("/*SCRIPT*/", (ROOT / "lab.js").read_text())
            .replace("/*DATA*/", json.dumps(data).replace("<", r"\u003c")))


class Handler(BaseHTTPRequestHandler):
    def respond(self, data, mime):
        raw = data.encode()
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host") != HOST or self.path != "/":
            return self.send_error(404)
        self.respond(page(), "text/html")

    def do_POST(self):
        if (self.headers.get("Host") != HOST or self.headers.get("Origin") != "http://" + HOST
                or self.headers.get("X-Lab") != "synthetic"):
            return self.send_error(403)
        case = self.path.removeprefix("/run/")
        if case in {f"{mode}/{name}" for mode in ("strict", "advisory") for name in SIGNALS}:
            mode, name = case.split("/")
            return self.respond(json.dumps(execute(name, mode == "strict")), "application/json")
        if self.path != "/run/" + case or case not in CASES:
            return self.send_error(404)
        self.respond(json.dumps(execute(case)), "application/json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path, help="Write a standalone replay HTML file")
    args = parser.parse_args()
    if args.record:
        args.record.write_text(page(True), encoding="utf-8")
    else:
        print("TransferLatch Security Lab at http://" + HOST, flush=True)
        HTTPServer(ADDRESS, Handler).serve_forever()
