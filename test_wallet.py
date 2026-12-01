import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from wallet import make_server


class WalletAPITest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "wallet.sqlite3"
        self.start_server()

    def start_server(self):
        server = make_server("127.0.0.1", 0, self.database)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()

        def stop():
            if not thread.is_alive():
                return
            server.shutdown()
            thread.join()
            server.server_close()

        self.addCleanup(stop)
        self.stop_server = stop
        self.url = f"http://127.0.0.1:{server.server_port}"

    def request(self, method, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode()
        request = Request(self.url + path, data=body, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def funded_pair(self):
        accounts = []
        for _ in range(2):
            status, account = self.request("POST", "/accounts")
            self.assertEqual(status, 201)
            self.assertEqual(account["balance_paise"], 0)
            accounts.append(account["id"])
        source, destination = accounts
        self.assertEqual(self.request("POST", f"/accounts/{source}/deposits",
                                      {"amount_paise": 100}),
                         (200, {"id": source, "balance_paise": 100}))
        return source, destination

    def transfer(self, source, destination, amount):
        return self.request("POST", "/transfers", {
            "source_id": source, "destination_id": destination, "amount_paise": amount,
        })

    def assert_balance(self, account_id, balance):
        self.assertEqual(self.request("GET", f"/accounts/{account_id}"),
                         (200, {"id": account_id, "balance_paise": balance}))

    def test_transfer_moves_money_and_survives_restart(self):
        source, destination = self.funded_pair()
        self.assertEqual(self.transfer(source, destination, 40),
                         (200, {"source_balance_paise": 60, "destination_balance_paise": 40}))
        self.stop_server()
        self.start_server()
        self.assert_balance(source, 60)
        self.assert_balance(destination, 40)

    def test_refused_transfer_leaves_both_balances_unchanged(self):
        source, destination = self.funded_pair()
        self.assertEqual(self.transfer(source, destination, 101),
                         (409, {"error": "insufficient_funds"}))
        self.assert_balance(source, 100)
        self.assert_balance(destination, 0)

    def test_concurrent_transfers_preserve_total(self):
        source, destination = self.funded_pair()
        barrier = threading.Barrier(4, timeout=5)

        def transfer():
            barrier.wait()
            return self.transfer(source, destination, 30)[0]

        with ThreadPoolExecutor(max_workers=4) as pool:
            requests = [pool.submit(transfer) for _ in range(4)]
            statuses = [request.result() for request in requests]
        self.assertCountEqual(statuses, [200, 200, 200, 409])
        self.assert_balance(source, 10)
        self.assert_balance(destination, 90)


if __name__ == "__main__":
    unittest.main()
