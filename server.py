#!/usr/bin/env python3
"""
BilyardXona Server — Ko'p qurilmali (Telegram uslubidagi profil) bilyardxona boshqaruv serveri.
Faqat Python standart kutubxonalari (http.server, sqlite3, hashlib, secrets, json) ishlatiladi.
Ishga tushirish: python3 server.py
"""
import hashlib
import json
import os
import secrets
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

DB_PATH = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "bilyard.db")
STATIC_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
PORT = int(os.environ.get("PORT", "8080"))

DEFAULT_TABLES = [
    ("1-stol", "Rus bilyardi", 60000),
    ("2-stol", "Rus bilyardi", 60000),
    ("3-stol", "Rus bilyardi", 65000),
    ("4-stol", "Rus bilyardi", 65000),
    ("5-stol", "Amerikanka (Pool)", 45000),
    ("6-stol", "Amerikanka (Pool)", 45000),
    ("7-stol", "Amerikanka (Pool)", 50000),
    ("8-stol", "Snooker", 70000),
    ("9-stol (VIP)", "VIP Xona", 90000),
    ("10-stol (VIP)", "VIP Xona", 100000),
]

DEFAULT_SNACKS = [
    ("s1", "Coca-Cola 0.5L", "Ichimlik", 10000),
    ("s2", "Choy (choynak)", "Ichimlik", 15000),
    ("s3", "Kofe (3-in-1 / Americano)", "Ichimlik", 12000),
    ("s4", "Gazsiz suv 0.5L", "Ichimlik", 5000),
    ("s5", "Energetik ichimlik", "Ichimlik", 18000),
    ("s6", "Chips (katta)", "Gazak", 16000),
    ("s7", "Qovurilgan pista / yong'oq", "Gazak", 14000),
    ("s8", "Klab sendvich", "Taom", 32000),
]


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            hall_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS billiard_tables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            type TEXT NOT NULL,
            hourly_rate INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'free',
            start_time INTEGER,
            team_name TEXT DEFAULT '',
            snacks_json TEXT NOT NULL DEFAULT '{}',
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS snacks (
            id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price INTEGER NOT NULL,
            PRIMARY KEY(id, user_id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            date_key TEXT NOT NULL,
            time_str TEXT NOT NULL,
            label TEXT NOT NULL,
            details TEXT NOT NULL,
            game_cost INTEGER NOT NULL,
            snack_cost INTEGER NOT NULL,
            total INTEGER NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    conn.commit()
    conn.close()


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()


def seed_user_defaults(conn, user_id: int):
    for name, ttype, rate in DEFAULT_TABLES:
        conn.execute(
            "INSERT INTO billiard_tables (user_id, name, type, hourly_rate, status, snacks_json) VALUES (?, ?, ?, ?, 'free', '{}')",
            (user_id, name, ttype, rate),
        )
    for sid, name, cat, price in DEFAULT_SNACKS:
        conn.execute(
            "INSERT INTO snacks (id, user_id, name, category, price) VALUES (?, ?, ?, ?, ?)",
            (sid, user_id, name, cat, price),
        )


class BilliardHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def _get_user(self, conn):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        token = auth[7:].strip()
        row = conn.execute(
            "SELECT u.id, u.username, u.hall_name FROM sessions s JOIN users u ON s.user_id = u.id WHERE s.token = ?",
            (token,),
        ).fetchone()
        return dict(row) if row else None

    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json(200, {"ok": True})
            return

        if path == "/" or path == "/index.html":
            if os.path.exists(STATIC_HTML):
                data = open(STATIC_HTML, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send_json(404, {"error": "index.html topilmadi"})
            return

        conn = get_db()
        try:
            user = self._get_user(conn)
            if not user:
                self._send_json(401, {"error": "Avtorizatsiya talab qilinadi"})
                return

            if path == "/api/state":
                tables = [
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "type": r["type"],
                        "hourlyRate": r["hourly_rate"],
                        "status": r["status"],
                        "startTime": r["start_time"],
                        "teamName": r["team_name"] or "",
                        "snacks": json.loads(r["snacks_json"] or "{}"),
                    }
                    for r in conn.execute("SELECT * FROM billiard_tables WHERE user_id = ? ORDER BY id", (user["id"],)).fetchall()
                ]
                snacks = [
                    {"id": r["id"], "name": r["name"], "category": r["category"], "price": r["price"]}
                    for r in conn.execute("SELECT * FROM snacks WHERE user_id = ?", (user["id"],)).fetchall()
                ]
                history = [
                    {
                        "id": r["id"],
                        "dateKey": r["date_key"],
                        "timeStr": r["time_str"],
                        "label": r["label"],
                        "details": r["details"],
                        "gameCost": r["game_cost"],
                        "snackCost": r["snack_cost"],
                        "total": r["total"],
                    }
                    for r in conn.execute("SELECT * FROM reports WHERE user_id = ? ORDER BY id", (user["id"],)).fetchall()
                ]
                self._send_json(200, {"user": user, "tables": tables, "snacks": snacks, "history": history})
                return

            self._send_json(404, {"error": "Topilmadi"})
        finally:
            conn.close()

    def do_POST(self):
        path = urlparse(self.path).path
        data = self._read_json()
        conn = get_db()
        try:
            if path == "/api/register":
                username = str(data.get("username", "")).strip().lower()
                password = str(data.get("password", "")).strip()
                hall_name = str(data.get("hall_name", "")).strip() or f"{username} bilyardxonasi"
                if len(username) < 3 or len(password) < 4:
                    self._send_json(400, {"error": "Login kamida 3 ta, parol kamida 4 ta belgi bo'lishi kerak"})
                    return
                exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
                if exists:
                    self._send_json(409, {"error": "Bu login band. Boshqa nom tanlang"})
                    return
                salt = secrets.token_hex(16)
                pw_hash = hash_password(password, salt)
                cur = conn.execute(
                    "INSERT INTO users (username, hall_name, password_hash, salt, created_at) VALUES (?, ?, ?, ?, ?)",
                    (username, hall_name, pw_hash, salt, int(time.time())),
                )
                user_id = cur.lastrowid
                seed_user_defaults(conn, user_id)
                token = secrets.token_urlsafe(32)
                conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user_id, int(time.time())))
                conn.commit()
                self._send_json(200, {"token": token, "user": {"id": user_id, "username": username, "hall_name": hall_name}})
                return

            if path == "/api/login":
                username = str(data.get("username", "")).strip().lower()
                password = str(data.get("password", "")).strip()
                row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                if not row or hash_password(password, row["salt"]) != row["password_hash"]:
                    self._send_json(401, {"error": "Login yoki parol noto'g'ri"})
                    return
                token = secrets.token_urlsafe(32)
                conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], int(time.time())))
                conn.commit()
                self._send_json(200, {"token": token, "user": {"id": row["id"], "username": row["username"], "hall_name": row["hall_name"]}})
                return

            user = self._get_user(conn)
            if not user:
                self._send_json(401, {"error": "Avtorizatsiya talab qilinadi"})
                return

            if path == "/api/sync":
                # Sync full state for this user profile
                tables = data.get("tables", [])
                snacks = data.get("snacks", [])
                history = data.get("history", [])

                conn.execute("DELETE FROM billiard_tables WHERE user_id = ?", (user["id"],))
                for t in tables:
                    conn.execute(
                        "INSERT INTO billiard_tables (user_id, name, type, hourly_rate, status, start_time, team_name, snacks_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            user["id"],
                            t["name"],
                            t["type"],
                            int(t["hourlyRate"]),
                            t.get("status", "free"),
                            t.get("startTime"),
                            t.get("teamName", ""),
                            json.dumps(t.get("snacks", {})),
                        ),
                    )

                conn.execute("DELETE FROM snacks WHERE user_id = ?", (user["id"],))
                for s in snacks:
                    conn.execute(
                        "INSERT INTO snacks (id, user_id, name, category, price) VALUES (?, ?, ?, ?, ?)",
                        (s["id"], user["id"], s["name"], s["category"], int(s["price"])),
                    )

                conn.execute("DELETE FROM reports WHERE user_id = ?", (user["id"],))
                for h in history:
                    conn.execute(
                        "INSERT INTO reports (user_id, date_key, time_str, label, details, game_cost, snack_cost, total) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            user["id"],
                            h.get("dateKey", ""),
                            h.get("timeStr", ""),
                            h.get("label", ""),
                            h.get("details", ""),
                            int(h.get("gameCost", 0)),
                            int(h.get("snackCost", 0)),
                            int(h.get("total", 0)),
                        ),
                    )
                conn.commit()
                self._send_json(200, {"ok": True})
                return

            self._send_json(404, {"error": "Topilmadi"})
        finally:
            conn.close()


if __name__ == "__main__":
    init_db()
    print(f"BilyardXona Server ishga tushdi: http://0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), BilliardHandler).serve_forever()
