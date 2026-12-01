# Wallet API

Run with `python3 wallet.py` (Python 3.9+, no dependencies). The service listens at `http://127.0.0.1:8000` and stores balances in `wallet.sqlite3`. Use `--port` or `--db` to override those defaults. Run the tests with `python3 -m unittest -v`.

| Method and path | JSON request | Success |
| --- | --- | --- |
| `POST /accounts` | No body | `201` with `id` and `balance_paise` |
| `GET /accounts/{id}` | No body | `200` with `id` and `balance_paise` |
| `POST /accounts/{id}/deposits` | `{"amount_paise":100}` | `200` with the updated account |
| `POST /transfers` | `{"source_id":1,"destination_id":2,"amount_paise":40}` | `200` with `source_balance_paise` and `destination_balance_paise` |

Amounts must be positive JSON integers in paise. Missing accounts return `404`, and invalid fields or same-account transfers return `400`. An overdraw returns `409` with `{"error":"insufficient_funds"}`. A deposit or credit that would exceed SQLite's signed 64-bit integer limit also returns `409`.

SQLite acquires the write lock before the transfer reads the balances. The debit and credit commit in one transaction. The HTTP tests cover successful transfers, persistence across a server restart, insufficient funds, and competing transfers against the same balance.

## One thing I'd change

I’d add idempotency keys to deposits and transfers. I’d store the request details and response in the same transaction as the balance change so a retry after a timeout can return the original result without moving money again.
