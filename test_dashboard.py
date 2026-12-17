import json
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import xrt_dashboard as dashboard


class DashboardTests(unittest.TestCase):
    def test_status_and_page(self):
        status = {
            "station": "Test",
            "text": "hello",
            "title": "Song",
            "artist": "Band",
            "state": "playing",
            "groups": 2,
            "padding": 0,
            "peak": 0.5,
            "override": False,
            "mode": "auto",
        }
        with dashboard.serve(0, lambda: status, lambda _value: None) as url:
            with urlopen(url) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("xRadioText", response.read().decode())
            with urlopen(url + "api/status") as response:
                self.assertEqual(json.load(response), status)

    def test_override_accepts_bounded_ascii_and_clear(self):
        received = []
        with dashboard.serve(0, lambda: {}, received.append) as url:
            for value in ("hello radio", "x" * 63, ""):
                req = Request(
                    url + "api/override",
                    data=json.dumps({"text": value}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req) as response:
                    self.assertEqual(response.status, 200)
            self.assertEqual(received, ["hello radio", "x" * 63, ""])

    def test_override_rejects_invalid_input_and_cross_origin(self):
        received = []
        with dashboard.serve(0, lambda: {}, received.append) as url:
            for value in ("x" * 64, "é", "line\nbreak", "\x7f"):
                req = Request(
                    url + "api/override",
                    data=json.dumps({"text": value}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as caught:
                    urlopen(req)
                self.assertEqual(caught.exception.code, 400)
                caught.exception.close()
            req = Request(
                url + "api/override",
                data=b'{"text":"bad"}',
                method="POST",
                headers={"Origin": "http://attacker.invalid"},
            )
            with self.assertRaises(HTTPError) as caught:
                urlopen(req)
            self.assertEqual(caught.exception.code, 403)
            caught.exception.close()
            self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main()
