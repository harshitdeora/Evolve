"""Prepare and reconcile same-repository draft pull requests on GitHub.com."""

from dataclasses import dataclass
import json
import math
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class GitHubError(Exception):
    """A GitHub operation failed or could not be verified safely."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_MAX_BYTES = 2 * 1024 * 1024
_REPO_PART = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")


def _repository(value):
    if not isinstance(value, str):
        raise ValueError("Invalid repository")
    parts = value.split("/")
    if (len(parts) != 2 or any(not _REPO_PART.fullmatch(p) or p in (".", "..") for p in parts)
            or parts[1].lower().endswith(".git")):
        raise ValueError("Invalid repository")
    return value


def _branch(value):
    # Conservative subset of git check-ref-format rules, with no URL metacharacters.
    if (not isinstance(value, str) or not value or len(value) > 255
            or value.lower() == "main" or value.startswith("-")
            or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part)
                   or part.startswith(".") or part.endswith(".") or part.endswith(".lock")
                   for part in value.split("/"))
            or ".." in value or "@{" in value):
        raise ValueError("Invalid or prohibited branch")
    return value


def _text(value, name, limit, *, required=False):
    if (not isinstance(value, str) or len(value) > limit or "\x00" in value
            or (required and not value.strip())):
        raise ValueError("Invalid " + name)
    return value


@dataclass(frozen=True)
class PullRequestPlan:
    repository: str
    head: str
    base: str
    title: str
    body: str

    def __post_init__(self):
        _repository(self.repository)
        _branch(self.head)
        _branch(self.base)
        if self.head == self.base:
            raise ValueError("Head and base must differ")
        _text(self.title, "title", 256, required=True)
        _text(self.body, "body", 65536)


def prepare_pull_request(*, repository, head, base, title, body=""):
    """Build a validated plan without performing any network operation."""
    return PullRequestPlan(repository, head, base, title, body)


class GitHubClient:
    """Client restricted to one explicitly authorized repository and branch pair."""

    def __init__(self, token, *, authorized_repository, authorized_head, authorized_base, timeout=10):
        if not isinstance(token, str) or not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise ValueError("Invalid token")
        self._repository = _repository(authorized_repository)
        self._head = _branch(authorized_head)
        self._base = _branch(authorized_base)
        if self._head == self._base:
            raise ValueError("Head and base must differ")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not 0 < timeout <= 60):
            raise ValueError("Invalid timeout")
        self._token = token
        self._timeout = timeout
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(self, method, path, *, params=None, payload=None):
        url = "https://api.github.com" + path
        if params is not None:
            url += "?" + urlencode(params)
        headers = {"Authorization": "Bearer " + self._token,
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status != (200 if method == "GET" else 201):
                    raise GitHubError("GitHub request failed")
                raw = response.read(_MAX_BYTES + 1)
                link = response.headers.get("Link", "")
            if len(raw) > _MAX_BYTES:
                raise GitHubError("GitHub response exceeds size limit")
            value = json.loads(raw.decode("utf-8"))
            return value, link
        except GitHubError:
            raise
        except (HTTPError, URLError, OSError, socket.timeout, UnicodeError, ValueError, RecursionError):
            # Do not expose URLs, tokens, server bodies, or underlying exception text.
            raise GitHubError("GitHub request failed or returned invalid JSON") from None

    def _verify(self, pr):
        try:
            valid = (isinstance(pr, dict) and type(pr["number"]) is int and pr["number"] > 0
                     and pr["state"] == "open" and pr["draft"] is True
                     and pr["head"]["ref"] == self._head and pr["base"]["ref"] == self._base
                     and pr["head"]["repo"]["full_name"].lower() == self._repository.lower()
                     and pr["base"]["repo"]["full_name"].lower() == self._repository.lower())
        except (KeyError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise GitHubError("Pull request response does not match the authorized draft")
        return pr["number"]

    def create_draft(self, plan):
        """Return the number of a matching draft, or create one after reconciliation.

        A failed/ambiguous POST must be retried by calling this method again, which
        repeats the lookup first. This is not an atomic distributed lock.
        """
        if (not isinstance(plan, PullRequestPlan)
                or plan.repository.lower() != self._repository.lower()
                or plan.head != self._head or plan.base != self._base):
            raise ValueError("Plan is outside the authorized scope")
        owner, repo = self._repository.split("/")
        path = "/repos/" + quote(owner, safe="") + "/" + quote(repo, safe="") + "/pulls"
        pulls, link = self._request("GET", path, params={"state": "open", "head": owner + ":" + self._head,
                                                           "base": self._base, "per_page": 100})
        if not isinstance(pulls, list) or len(pulls) >= 100 or link:
            raise GitHubError("Incomplete or invalid pull request lookup")
        if len(pulls) > 1:
            raise GitHubError("Multiple matching pull requests")
        if pulls:
            return self._verify(pulls[0])
        result, _ = self._request("POST", path, payload={"title": plan.title, "body": plan.body,
                                                          "head": self._head, "base": self._base,
                                                          "draft": True})
        return self._verify(result)
