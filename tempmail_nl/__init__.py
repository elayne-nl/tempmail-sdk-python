"""Thin client for the tempmail.nl API (https://tempmail.nl/docs/api). Standard library only."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Union

__all__ = ["Tempmail", "Inbox", "TempmailError", "expect_mail", "expect_report"]


class TempmailError(Exception):
    def __init__(self, message: str, status: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


Opener = Callable[[urllib.request.Request, float], Any]


class Tempmail:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, opener: Optional[Opener] = None):
        self.api_key = api_key or os.environ.get("TEMPMAIL_API_KEY")
        if not self.api_key:
            raise TempmailError("Set api_key or TEMPMAIL_API_KEY.")
        self.base_url = (base_url or os.environ.get("TEMPMAIL_BASE_URL") or "https://tempmail.nl").rstrip("/")
        self._open = opener or (lambda request, timeout: urllib.request.urlopen(request, timeout=timeout))

    def request(self, method: str, path: str, query: Optional[dict] = None, body: Optional[dict] = None) -> tuple[int, Any]:
        url = f"{self.base_url}/api/v1{path}"
        params = {k: v for k, v in (query or {}).items() if v is not None}
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps({k: v for k, v in body.items() if v is not None}).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.api_key}", "Accept": "application/json", "Content-Type": "application/json",
        })
        try:
            with self._open(request, 35) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            raw = error.read()
            payload = json.loads(raw) if raw else None
            raise TempmailError((payload or {}).get("message", f"HTTP {error.code}"), error.code, payload) from None
        payload = json.loads(raw) if raw else None
        return status, (payload.get("data", payload) if isinstance(payload, dict) else payload)

    def create_inbox(self, namespace: Optional[str] = None, local_part: Optional[str] = None) -> "Inbox":
        return Inbox(self, self.request("POST", "/inboxes", body={"namespace": namespace, "local_part": local_part})[1])

    def list_inboxes(self, namespace: Optional[str] = None) -> list:
        return self.request("GET", "/inboxes", {"namespace": namespace})[1]

    def delete_inbox(self, address: str) -> None:
        self.request("DELETE", "/inboxes/" + urllib.parse.quote(address, safe="@+"))

    def list_messages(self, **filters: Any) -> list:
        return self.request("GET", "/messages", filters)[1]

    def get_message(self, message_id: str) -> dict:
        return self.request("GET", f"/messages/{message_id}")[1]

    def get_report(self, message_id: str) -> dict:
        return self.request("GET", f"/messages/{message_id}/report")[1]

    def share_report(self, message_id: str) -> str:
        return self.request("POST", f"/messages/{message_id}/report/share")[1]["url"]

    def wait_for_message(self, to: str, since: Optional[Union[str, datetime]] = None, subject: Optional[str] = None,
                         sender: Optional[str] = None, timeout: int = 60) -> dict:
        """First mail to `to` after `since` matching the filters; long-polls until `timeout` seconds, then raises."""
        if isinstance(since, datetime):
            since = since.astimezone(timezone.utc).isoformat()
        since = since or (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        deadline = time.monotonic() + timeout
        while True:
            left = int(deadline - time.monotonic() + 0.999)
            if left <= 0:
                raise TempmailError(f"No mail to {to} within {timeout} s.", 408)
            status, data = self.request("GET", "/messages/wait", {
                "to": to, "since": since, "subject": subject, "from": sender, "timeout": min(25, left),
            })
            if status == 200:
                return data


class Inbox:
    def __init__(self, client: Tempmail, data: dict):
        self.client = client
        self.data = data
        self.address: str = data["address"]
        self.created_at = datetime.now(timezone.utc)

    def wait_for_message(self, **options: Any) -> dict:
        options.setdefault("since", self.created_at)
        return self.client.wait_for_message(self.address, **options)

    def messages(self) -> list:
        return self.client.list_messages(to=self.address)

    def delete(self) -> None:
        self.client.delete_inbox(self.address)

    def __enter__(self) -> "Inbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.delete()


def _matches(value: str, pattern: Union[str, re.Pattern]) -> bool:
    return bool(pattern.search(value)) if isinstance(pattern, re.Pattern) else pattern in value


class _MailExpectation:
    def __init__(self, message: dict):
        self.m = message

    def to_have_link(self, pattern: Union[str, re.Pattern]) -> str:
        for link in self.m["links"]:
            if _matches(link, pattern):
                return link
        raise AssertionError(f"No link matching {pattern!r} in: {', '.join(self.m['links']) or '(none)'}")

    def to_have_code(self, length: Optional[int] = None) -> str:
        for code in self.m["codes"]:
            if length is None or len(code) == length:
                return code
        raise AssertionError(f"No {'%d-digit ' % length if length else ''}code in the mail.")

    def to_have_subject(self, pattern: Union[str, re.Pattern]) -> str:
        if _matches(self.m.get("subject") or "", pattern):
            return self.m["subject"]
        raise AssertionError(f"Subject {self.m.get('subject')!r} does not match {pattern!r}")

    def to_pass_authentication(self) -> dict:
        auth = self.m.get("auth") or {}
        if auth.get("verdict") == "pass":
            return auth
        raise AssertionError(f"Sender check is {auth.get('verdict', 'not checked')!r}")

    def to_have_header(self, name: str, pattern: Optional[Union[str, re.Pattern]] = None) -> str:
        for header in self.m["headers"]:
            if header["name"].lower() == name.lower():
                if pattern is not None and not _matches(header["value"], pattern):
                    raise AssertionError(f"Header {name} is {header['value']!r}")
                return header["value"]
        raise AssertionError(f"Header {name} is missing.")


class _ReportExpectation:
    def __init__(self, report: dict):
        self.r = report

    def to_score_at_least(self, minimum: float) -> float:
        if self.r["score"] >= minimum:
            return self.r["score"]
        issues = [f"- [{c['status']}] {c['title']} {c.get('fix') or ''}".strip() for c in self.r["checks"] if c["status"] in ("fail", "warn")]
        raise AssertionError(f"Deliverability score {self.r['score']}/10 is below {minimum}:\n" + "\n".join(issues))


def expect_mail(message: dict) -> _MailExpectation:
    return _MailExpectation(message)


def expect_report(report: dict) -> _ReportExpectation:
    return _ReportExpectation(report)
