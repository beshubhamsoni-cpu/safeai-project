import argparse
import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_BALANCE = 2**63 - 1


class WalletError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def positive_integer(value):
    return type(value) is int and 0 < value <= MAX_BALANCE


class Wallet:
    def __init__(self, database):
        self.database = database
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY,
                    balance_paise INTEGER NOT NULL DEFAULT 0
                        CHECK (typeof(balance_paise) = 'integer' AND balance_paise >= 0)
                )
            """)

    def connect(self):
        return sqlite3.connect(self.database, timeout=10)

    @staticmethod
    def balance(db, account_id):
        row = db.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise WalletError(404, "account_not_found")
        return row[0]

    def account(self, account_id):
        with closing(self.connect()) as db:
            return {"id": account_id, "balance_paise": self.balance(db, account_id)}

    def create(self):
        with closing(self.connect()) as db, db:
            account_id = db.execute("INSERT INTO accounts DEFAULT VALUES").lastrowid
            return {"id": account_id, "balance_paise": 0}

    def deposit(self, account_id, amount):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            balance = self.balance(db, account_id) + amount
            if balance > MAX_BALANCE:
                raise WalletError(409, "balance_limit_exceeded")
            db.execute("UPDATE accounts SET balance_paise = ? WHERE id = ?",
                       (balance, account_id))
            return {"id": account_id, "balance_paise": balance}

    def transfer(self, source_id, destination_id, amount):
        if source_id == destination_id:
            raise WalletError(400, "same_account")
        with closing(self.connect()) as db, db:
            # Take the write lock before reading either balance.
            db.execute("BEGIN IMMEDIATE")
            source = self.balance(db, source_id) - amount
            destination = self.balance(db, destination_id) + amount
            if source < 0:
                raise WalletError(409, "insufficient_funds")
            if destination > MAX_BALANCE:
                raise WalletError(409, "balance_limit_exceeded")
            db.executemany("UPDATE accounts SET balance_paise = ? WHERE id = ?",
                           ((source, source_id), (destination, destination_id)))
            return {"source_balance_paise": source,
                    "destination_balance_paise": destination}


class Handler(BaseHTTPRequestHandler):
    def read_object(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError) as exc:
            raise WalletError(400, "invalid_json_body") from exc

    def handle_request(self):
        path = urlsplit(self.path).path
        parts = path.split("/")
        wallet = self.server.wallet
        if self.command == "POST" and path == "/accounts":
            return 201, wallet.create()
        if self.command == "POST" and path == "/transfers":
            data = self.read_object()
            source = data.get("source_id")
            destination = data.get("destination_id")
            amount = data.get("amount_paise")
            if not all(map(positive_integer, (source, destination, amount))):
                raise WalletError(400, "invalid_transfer")
            return 200, wallet.transfer(source, destination, amount)
        is_read = self.command == "GET" and len(parts) == 3
        is_deposit = (self.command == "POST" and len(parts) == 4
                      and parts[3] == "deposits")
        if (is_read or is_deposit) and parts[1] == "accounts":
            raw_id = parts[2]
            if not (raw_id.isascii() and raw_id.isdecimal() and len(raw_id) <= 19
                    and positive_integer(int(raw_id))):
                raise WalletError(400, "invalid_account_id")
            account_id = int(raw_id)
            if is_read:
                return 200, wallet.account(account_id)
            amount = self.read_object().get("amount_paise")
            if not positive_integer(amount):
                raise WalletError(400, "invalid_amount")
            return 200, wallet.deposit(account_id, amount)
        raise WalletError(404, "route_not_found")

    def respond(self):
        try:
            status, payload = self.handle_request()
        except WalletError as exc:
            status, payload = exc.status, {"error": exc.code}
        except sqlite3.Error as exc:
            self.log_error("SQLite error: %s", exc)
            status, payload = 500, {"error": "database_error"}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = respond
    do_POST = respond


def make_server(host, port, database):
    wallet = Wallet(database)
    server = ThreadingHTTPServer((host, port), Handler)
    server.wallet = wallet
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the local wallet API.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="wallet.sqlite3")
    args = parser.parse_args()
    with make_server("127.0.0.1", args.port, args.db) as server:
        print(f"Wallet API listening at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
