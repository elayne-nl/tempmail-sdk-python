import io
import json
import re
import unittest
import urllib.parse

from tempmail_nl import Tempmail, TempmailError, expect_mail, expect_report


class FakeResponse(io.BytesIO):
    def __init__(self, status, payload):
        super().__init__(json.dumps(payload).encode() if payload is not None else b"")
        self.status = status


def fake_opener(responses, calls):
    def opener(request, timeout):
        calls.append(request)
        return FakeResponse(*responses.pop(0))
    return opener


MESSAGE = {"id": "01j", "subject": "Bevestig", "links": ["https://app.example/verify?t=1"], "codes": ["482913"],
           "headers": [{"name": "List-Unsubscribe", "value": "<https://x/u>"}], "auth": {"verdict": "pass"}}


class ClientTest(unittest.TestCase):
    def test_inbox_and_wait(self):
        calls = []
        client = Tempmail("k", "https://tm.test", fake_opener([(201, {"data": {"address": "test-a@acme.nmail.nl"}}), (204, None), (200, {"data": MESSAGE})], calls))
        inbox = client.create_inbox()
        mail = inbox.wait_for_message(subject="Bevestig", timeout=30)
        self.assertEqual(mail["id"], "01j")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(calls[2].full_url).query)
        self.assertEqual(query["to"], ["test-a@acme.nmail.nl"])
        self.assertEqual(query["timeout"], ["25"])
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer k")

    def test_assertions(self):
        self.assertEqual(expect_mail(MESSAGE).to_have_link(re.compile("verify")), MESSAGE["links"][0])
        self.assertEqual(expect_mail(MESSAGE).to_have_code(6), "482913")
        expect_mail(MESSAGE).to_pass_authentication()
        with self.assertRaisesRegex(AssertionError, "No link matching"):
            expect_mail(MESSAGE).to_have_link("reset")
        with self.assertRaisesRegex(AssertionError, r"6.5/10 is below 8"):
            expect_report({"score": 6.5, "checks": [{"status": "fail", "title": "DMARC fails.", "fix": "Fix it."}]}).to_score_at_least(8)

    def test_needs_key(self):
        import os
        os.environ.pop("TEMPMAIL_API_KEY", None)
        with self.assertRaises(TempmailError):
            Tempmail()


if __name__ == "__main__":
    unittest.main()
