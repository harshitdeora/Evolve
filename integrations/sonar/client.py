"""Bounded, read-only access to the SonarQube Cloud v1 API."""

import json
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class SonarError(Exception):
    """An unavailable, incomplete, or malformed SonarQube response."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_HOSTS = {"eu": "sonarcloud.io", "us": "sonarqube.us", "au": "sonarqube.au"}
_MAX_BYTES = 2 * 1024 * 1024
_PAGE_SIZE = 100


def _identifier(value, name):
    if not isinstance(value, str) or not value or len(value) > 400 or any(
        c in value for c in ",\r\n\x00"
    ):
        raise ValueError(f"Invalid {name}")
    return value


class SonarClient:
    """Token stays in memory; destinations are restricted to official regional hosts."""

    def __init__(self, token, *, region="eu", timeout=10):
        if not isinstance(token, str) or not token or any(
            ord(c) < 33 or ord(c) > 126 for c in token
        ):
            raise ValueError("Invalid token")
        if region not in _HOSTS:
            raise ValueError("Invalid region")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
            raise ValueError("Invalid timeout")
        self._token = token
        self._base = "https://" + _HOSTS[region]
        self._timeout = timeout
        # No environment proxy or automatic redirect may receive the bearer token.
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _get(self, path, params):
        request = Request(self._base + path + "?" + urlencode(params),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Accept": "application/json"}, method="GET")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status != 200:
                    raise SonarError("SonarQube request failed")
                data = response.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                raise SonarError("SonarQube response exceeds size limit")
            result = json.loads(data.decode("utf-8"))
        except SonarError:
            raise
        except (HTTPError, URLError, OSError, socket.timeout, UnicodeError, ValueError, RecursionError):
            # Never include URLs, headers, response bodies or token-bearing exception text.
            raise SonarError("SonarQube request failed or returned invalid JSON") from None
        if not isinstance(result, dict):
            raise SonarError("Invalid SonarQube response")
        return result

    def issues(self, project_key, *, branch=None, pull_request=None):
        """Return all issues, or fail if more than 100 prevent a complete result."""
        params = {"componentKeys": _identifier(project_key, "project key"),
                  "p": 1, "ps": _PAGE_SIZE}
        self._scope(params, branch, pull_request)
        payload = self._get("/api/issues/search", params)
        paging, issues = payload.get("paging"), payload.get("issues")
        if not isinstance(paging, dict) or not isinstance(issues, list):
            raise SonarError("Invalid issues response")
        page, size, total = (paging.get(k) for k in ("pageIndex", "pageSize", "total"))
        if (type(page) is not int or page != 1 or type(size) is not int or size != _PAGE_SIZE
                or type(total) is not int or total < 0 or total > _PAGE_SIZE
                or len(issues) != total or any(not isinstance(issue, dict) for issue in issues)):
            raise SonarError("Incomplete or invalid issues response")
        keys = [issue.get("key") for issue in issues]
        if any(not isinstance(key, str) or not key for key in keys) or len(set(keys)) != len(keys):
            raise SonarError("Invalid issues response")
        return issues

    def quality_gate(self, project_key, *, branch=None, pull_request=None):
        """Return projectStatus; only status OK represents a passing gate."""
        params = {"projectKey": _identifier(project_key, "project key")}
        self._scope(params, branch, pull_request)
        payload = self._get("/api/qualitygates/project_status", params)
        status = payload.get("projectStatus")
        if not isinstance(status, dict) or status.get("status") not in ("OK", "WARN", "ERROR", "NONE"):
            raise SonarError("Invalid quality gate response")
        return status

    @staticmethod
    def _scope(params, branch, pull_request):
        if branch is not None and pull_request is not None:
            raise ValueError("Choose branch or pull request, not both")
        if branch is not None:
            params["branch"] = _identifier(branch, "branch")
        if pull_request is not None:
            params["pullRequest"] = _identifier(pull_request, "pull request")
