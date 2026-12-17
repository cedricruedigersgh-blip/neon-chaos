import json
import os
import random
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOMS = {}
LOCK = threading.Lock()
PORT = int(os.environ.get("PORT", 10000))

MODES = [
    {
        "name": "SCHATZKAMMER",
        "question": "Hinter einer von vier Türen liegt der Schatz!",
        "choices": ["Tür 1", "Tür 2", "Tür 3", "Tür 4"],
        "type": "treasure"
    },
    {
        "name": "DIE MEHRHEIT",
        "question": "Welche Farbe wählen die meisten Spieler?",
        "choices": ["Rot", "Blau", "Grün", "Gelb"],
        "type": "majority"
    },
    {
        "name": "GEHEIMES SIGNAL",
        "question": "Finde die richtige Frequenz!",
        "choices": ["Alpha", "Beta", "Gamma", "Delta"],
        "type": "signal"
    },
    {
        "name": "RISIKO",
        "question": "Wie viel Risiko gehst du ein?",
        "choices": ["Sicher", "Mutig", "Extrem", "ALL IN"],
        "type": "risk"
    }
]


def new_id():
    return secrets.token_hex(12)


def new_code():
    return secrets.token_hex(3).upper()


def clean_name(name):
    return str(name or "Spieler").strip()[:16] or "Spieler"


def new_round(room):
    room["round"] += 1
    room["phase"] = "playing"
    room["deadline"] = time.time() + 25
    room["mode"] = random.choice(MODES)
    room["target"] = random.randrange(4)
    room["results"] = []

    for player in room["players"].values():
        player["pick"] = None


def finish_round(room):
    if room["phase"] != "playing":
        return

    mode = room["mode"]["type"]
    players = list(room["players"].values())
    answered = [p for p in players if p["pick"] is not None]
    results = []

    if mode == "treasure":
        for p in answered:
            if p["pick"] == room["target"]:
                p["score"] += 8
                message = "Schatz gefunden! +8"
            else:
                p["score"] = max(0, p["score"] - 1)
                message = "Falle! -1"

            results.append({"id": p["id"], "message": message})

    elif mode == "majority":
        counts = [0, 0, 0, 0]
        for p in answered:
            counts[p["pick"]] += 1

        if answered:
            highest = max(counts)
            winners = [i for i, n in enumerate(counts) if n == highest]

            for p in answered:
                if p["pick"] in winners:
                    p["score"] += 4
                    message = "Mehrheit! +4"
                else:
                    p["score"] += 2
                    message = "+2 Punkte"

                results.append({"id": p["id"], "message": message})

    elif mode == "signal":
        for p in answered:
            if p["pick"] == room["target"]:
                p["score"] += 7
                message = "Treffer! +7"
            else:
                message = "Daneben! +0"

            results.append({"id": p["id"], "message": message})

    elif mode == "risk":
        rewards = [2, 4, 8, 14]
        chances = [1.0, 0.65, 0.4, 0.2]

        for p in answered:
            choice = p["pick"]

            if random.random() < chances[choice]:
                p["score"] += rewards[choice]
                message = f"Gewonnen! +{rewards[choice]}"
            else:
                p["score"] = max(0, p["score"] - 3)
                message = "Verloren! -3"

            results.append({"id": p["id"], "message": message})

    for p in players:
        if p["pick"] is None:
            results.append({
                "id": p["id"],
                "message": "Keine Antwort"
            })

    room["results"] = results
    room["phase"] = "ended" if room["round"] >= room["max_rounds"] else "reveal"


def public_state(room, pid):
    return {
        "code": room["code"],
        "host": room["host"],
        "phase": room["phase"],
        "round": room["round"],
        "max_rounds": room["max_rounds"],
        "deadline": room["deadline"],
        "mode": room["mode"],
        "target": room["target"] if room["phase"] in ("reveal", "ended") else None,
        "results": room["results"],
        "players": [
            {
                "id": p["id"],
                "name": p["name"],
                "score": p["score"],
                "picked": p["pick"] is not None,
                "pick": p["pick"] if room["phase"] in ("reveal", "ended") else None
            }
            for p in room["players"].values()
        ],
        "own_pick": room["players"][pid]["pick"]
    }


class Handler(BaseHTTPRequestHandler):

    def log_message(self, *args):
        pass

    def send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def do_OPTIONS(self):
        self.send_json(200, {"ok": True})

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs

        path = urlparse(self.path)

        if path.path == "/health":
            return self.send_json(200, {"status": "online"})

        if path.path != "/api/state":
            return self.send_json(404, {"error": "Nicht gefunden"})

        params = parse_qs(path.query)
        code = params.get("room", [""])[0].upper()
        pid = params.get("pid", [""])[0]

        with LOCK:
            room = ROOMS.get(code)

            if not room:
                return self.send_json(404, {"error": "Raum nicht gefunden"})

            if pid not in room["players"]:
                return self.send_json(403, {"error": "Spieler nicht gefunden"})

            if room["phase"] == "playing" and time.time() >= room["deadline"]:
                finish_round(room)

            return self.send_json(200, public_state(room, pid))

    def do_POST(self):
        data = self.read_json()

        with LOCK:
            if self.path == "/api/create":
                code = new_code()
                while code in ROOMS:
                    code = new_code()

                pid = new_id()

                ROOMS[code] = {
                    "code": code,
                    "host": pid,
                    "phase": "lobby",
                    "round": 0,
                    "max_rounds": 6,
                    "deadline": 0,
                    "mode": None,
                    "target": 0,
                    "results": [],
                    "players": {
                        pid: {
                            "id": pid,
                            "name": clean_name(data.get("name")),
                            "score": 0,
                            "pick": None
                        }
                    }
                }

                return self.send_json(200, {"code": code, "pid": pid})

            if self.path == "/api/join":
                code = str(data.get("code", "")).upper()
                room = ROOMS.get(code)

                if not room:
                    return self.send_json(404, {"error": "Raum nicht gefunden"})

                if room["phase"] != "lobby":
                    return self.send_json(400, {"error": "Spiel läuft bereits"})

                if len(room["players"]) >= 100:
                    return self.send_json(400, {"error": "Raum ist voll"})

                pid = new_id()

                room["players"][pid] = {
                    "id": pid,
                    "name": clean_name(data.get("name")),
                    "score": 0,
                    "pick": None
                }

                return self.send_json(200, {"code": code, "pid": pid})

            code = str(data.get("room", "")).upper()
            pid = str(data.get("pid", ""))
            room = ROOMS.get(code)

            if not room:
                return self.send_json(404, {"error": "Raum nicht gefunden"})

            player = room["players"].get(pid)

            if not player:
                return self.send_json(403, {"error": "Nicht im Raum"})

            if self.path == "/api/start":
                if pid != room["host"]:
                    return self.send_json(403, {"error": "Nur der Spielleiter"})

                if room["phase"] != "lobby":
                    return self.send_json(400, {"error": "Bereits gestartet"})

                if len(room["players"]) < 2:
                    return self.send_json(400, {"error": "Mindestens 2 Spieler"})

                new_round(room)
                return self.send_json(200, {"ok": True})

            if self.path == "/api/pick":
                if room["phase"] != "playing":
                    return self.send_json(400, {"error": "Runde nicht aktiv"})

                if time.time() >= room["deadline"]:
                    finish_round(room)
                    return self.send_json(400, {"error": "Zeit abgelaufen"})

                if player["pick"] is not None:
                    return self.send_json(400, {"error": "Bereits gewählt"})

                try:
                    choice = int(data.get("pick"))
                except (ValueError, TypeError):
                    return self.send_json(400, {"error": "Ungültige Auswahl"})

                if choice not in range(4):
                    return self.send_json(400, {"error": "Ungültige Auswahl"})

                player["pick"] = choice

                if all(p["pick"] is not None for p in room["players"].values()):
                    finish_round(room)

                return self.send_json(200, {"ok": True})

            if self.path == "/api/next":
                if pid != room["host"]:
                    return self.send_json(403, {"error": "Nur der Spielleiter"})

                if room["phase"] != "reveal":
                    return self.send_json(400, {"error": "Runde nicht fertig"})

                new_round(room)
                return self.send_json(200, {"ok": True})

            return self.send_json(404, {"error": "Unbekannte Aktion"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("NEON CHAOS Server läuft auf Port", PORT)
    server.serve_forever()