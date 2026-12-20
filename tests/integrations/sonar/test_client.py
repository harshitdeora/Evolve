import io
import json
import unittest
from email.message import Message
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

from integrations.sonar import SonarClient, SonarError
from integrations.sonar.client import _MAX_BYTES, _NoRedirect


class Response(io.BytesIO):
    status = 200


def body(value):
    return Response(json.dumps(value).encode())


def page(issues, total=None, size=100, index=1):
    return {"paging": {"pageIndex": index, "pageSize": size,
                       "total": len(issues) if total is None else total}, "issues": issues}


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = SonarClient("secret-token")
        self.client._opener = Mock()

    def test_issues_request_and_response(self):
        self.client._opener.open.return_value = body(page([{"key": "a", "message": "x"}]))
        self.assertEqual(self.client.issues("org:project", branch="feature/a")[0]["key"], "a")
        request = self.client._opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "sonarcloud.io", "/api/issues/search"))
        self.assertEqual(parse_qs(url.query), {"componentKeys": ["org:project"], "p": ["1"], "ps": ["100"], "branch": ["feature/a"]})
        self.assertEqual(self.client._opener.open.call_args.kwargs["timeout"], 10)

    def test_gate_statuses_and_request(self):
        for status in ("OK", "WARN", "ERROR", "NONE"):
            with self.subTest(status=status):
                self.client._opener.open.return_value = body({"projectStatus": {"status": status, "conditions": []}})
                self.assertEqual(self.client.quality_gate("proj", pull_request="42")["status"], status)
                request = self.client._opener.open.call_args.args[0]
                self.assertEqual(urlsplit(request.full_url).path, "/api/qualitygates/project_status")
                self.assertEqual(parse_qs(urlsplit(request.full_url).query), {"projectKey": ["proj"], "pullRequest": ["42"]})

    def test_empty_issues_and_cap(self):
        self.client._opener.open.return_value = body(page([]))
        self.assertEqual(self.client.issues("project"), [])
        self.client._opener.open.return_value = body(page([{"key": str(i)} for i in range(100)]))
        self.assertEqual(len(self.client.issues("project")), 100)
        self.client._opener.open.return_value = body(page([{"key": str(i)} for i in range(100)], total=101))
        with self.assertRaises(SonarError):
            self.client.issues("project")

    def test_incomplete_invalid_and_duplicate_issues(self):
        cases = [page([], total=1), page([], size=10), page([], index=2),
                 page([{}, {}]), page([{"key": "x"}, {"key": "x"}]),
                 page([], total=True), {"issues": []}, {"paging": {}, "issues": "bad"}]
        for value in cases:
            with self.subTest(value=value):
                self.client._opener.open.return_value = body(value)
                with self.assertRaises(SonarError):
                    self.client.issues("project")

    def test_malformed_or_unknown_gate_fails_closed(self):
        for value in ({}, {"projectStatus": {}}, {"projectStatus": {"status": "NEW"}}, []):
            self.client._opener.open.return_value = body(value)
            with self.assertRaises(SonarError):
                self.client.quality_gate("project")

    def test_transport_http_invalid_json_and_size_errors_sanitized(self):
        for value in (URLError("secret-token"), HTTPError("https://x/secret-token", 302, "secret-token", Message(), None)):
            self.client._opener.open.side_effect = value
            with self.assertRaises(SonarError) as caught:
                self.client.quality_gate("project")
            self.assertNotIn("secret-token", str(caught.exception))
        self.client._opener.open.side_effect = None
        for data in (b"bad json", b"\xff", b"x" * (_MAX_BYTES + 1)):
            self.client._opener.open.return_value = Response(data)
            with self.assertRaises(SonarError):
                self.client.quality_gate("project")

    def test_redirects_not_followed(self):
        handler = _NoRedirect()
        req = Request("https://sonarcloud.io/api/issues/search", headers={"Authorization": "Bearer secret-token"})
        for code in (301, 302, 303, 307, 308):
            self.assertIsNone(handler.redirect_request(req, None, code, "redirect", Message(), "https://evil.example/"))
        with patch("integrations.sonar.client.build_opener") as build:
            SonarClient("token")
            self.assertEqual(build.call_count, 1)
            self.assertEqual(build.call_args.args[0].proxies, {})
            self.assertIsInstance(build.call_args.args[1], _NoRedirect)

    def test_inputs_and_regions(self):
        for region, host in (("us", "sonarqube.us"), ("au", "sonarqube.au")):
            self.assertEqual(SonarClient("token", region=region)._base, "https://" + host)
        for kwargs in ({"region": "evil.example"}, {"timeout": 0}, {"timeout": float("nan")}):
            with self.assertRaises(ValueError):
                SonarClient("token", **kwargs)
        for token in ("", "a\nb", "a b"):
            with self.assertRaises(ValueError):
                SonarClient(token)
        for key in ("", "a,b", "a\nb"):
            with self.assertRaises(ValueError):
                self.client.issues(key)
        with self.assertRaises(ValueError):
            self.client.quality_gate("project", branch="main", pull_request="1")
        self.client._opener.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
