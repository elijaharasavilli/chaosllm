"""A small weather API and document search for the two RAG examples. Start it with: python examples/tool_server.py

GET  /weather?city=Kochi                    {"city": "Kochi", "temp_c": 29, "sky": "rain"}
POST /search  {"vector": [...], "limit": 3}  {"total": 3, "hits": [{"id": 1, "score": 0.61, "title", "text"}]}
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from chaosllm.embeddings import fake_vector

DIMENSIONS = 256
WEATHER = {"kochi": (29, "rain"), "jaipur": (36, "clear"), "shillong": (19, "cloudy")}
DOCS = [
    ("Kerala monsoon", "The monsoon reaches Kerala in the first week of June. Carry an umbrella in Kochi until September."),
    ("Rajasthan heat", "May and June are the hottest months in Rajasthan. In Jaipur, visit the forts early in the morning."),
    ("Meghalaya rain", "Shillong and Cherrapunji get some of the heaviest rain in the world between June and August."),
    ("Goa beaches", "Many beach shacks in Goa close from June to September because of the monsoon."),
]
INDEX = [fake_vector(f"{title} {text}", DIMENSIONS) for title, text in DOCS]


def search(vector: list, limit: int) -> dict:
    scores = [sum(a * b for a, b in zip(vector, v, strict=True)) for v in INDEX]
    best = sorted(range(len(DOCS)), key=lambda i: -scores[i])[:limit]
    return {"total": len(best), "hits": [{"id": i, "score": round(scores[i], 4), "title": DOCS[i][0], "text": DOCS[i][1]}
                                         for i in best]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status: int, data: dict) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        city = (parse_qs(url.query).get("city") or [""])[0]
        if url.path != "/weather":
            return self.reply(404, {"error": "not found"})
        temp, sky = WEATHER.get(city.lower(), (25, "clear"))
        self.reply(200, {"city": city, "temp_c": temp, "sky": sky})

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path != "/search" or len(body.get("vector") or []) != DIMENSIONS:
            return self.reply(400, {"error": f"POST /search needs a vector of {DIMENSIONS} numbers"})
        self.reply(200, search(body["vector"], int(body.get("limit", 3))))


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"weather and search on http://127.0.0.1:{server.server_address[1]}  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
