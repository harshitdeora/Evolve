import io
import json
import unittest
from email.message import Message
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

from integrations.github import GitHubClient, GitHubError, PullRequestPlan, prepare_pull_request
from integrations.github.client import _MAX_BYTES, _NoRedirect


class Response(io.BytesIO):
    def __init__(self, value, status=200, link=None):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.status = status
        self.headers = Message()
        if link:
            self.headers['Link'] = link


def pr(number=42, draft=True):
    return {'number': number, 'state': 'open', 'draft': draft,
            'head': {'ref': 'feature/a', 'repo': {'full_name': 'Org/Repo'}},
            'base': {'ref': 'develop', 'repo': {'full_name': 'Org/Repo'}}}


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = GitHubClient('secret-token', authorized_repository='Org/Repo',
                                   authorized_head='feature/a', authorized_base='develop')
        self.client._opener = Mock()
        self.plan = prepare_pull_request(repository='org/repo', head='feature/a',
                                         base='develop', title='Change', body='details')

    def test_create_requests_only_expected_endpoints(self):
        self.client._opener.open.side_effect = [Response([]), Response(pr(), 201)]
        self.assertEqual(self.client.create_draft(self.plan), 42)
        calls = self.client._opener.open.call_args_list
        get, post = (call.args[0] for call in calls)
        self.assertEqual(get.get_method(), 'GET')
        url = urlsplit(get.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'api.github.com', '/repos/Org/Repo/pulls'))
        self.assertEqual(parse_qs(url.query), {'state': ['open'], 'head': ['Org:feature/a'],
                                               'base': ['develop'], 'per_page': ['100']})
        self.assertEqual(post.get_method(), 'POST')
        self.assertEqual(urlsplit(post.full_url).path, url.path)
        self.assertEqual(json.loads(post.data), {'title': 'Change', 'body': 'details',
                                                 'head': 'feature/a', 'base': 'develop', 'draft': True})
        self.assertEqual(get.get_header('Authorization'), 'Bearer secret-token')
        self.assertEqual(get.get_header('X-github-api-version'), '2022-11-28')
        self.assertEqual(calls[0].kwargs['timeout'], 10)

    def test_existing_and_retry_after_ambiguous_post(self):
        self.client._opener.open.side_effect = [Response([]), URLError('secret-token'), Response([pr()])]
        with self.assertRaises(GitHubError) as caught:
            self.client.create_draft(self.plan)
        self.assertNotIn('secret-token', str(caught.exception))
        self.assertEqual(self.client.create_draft(self.plan), 42)
        self.assertEqual([c.args[0].get_method() for c in self.client._opener.open.call_args_list],
                         ['GET', 'POST', 'GET'])

    def test_reconciliation_fails_closed(self):
        invalid = [pr(draft=False), {}, {**pr(), 'state': 'closed'},
                   {**pr(), 'number': True}, {**pr(), 'head': {'ref': 'feature/a', 'repo': None}},
                   {**pr(), 'base': {'ref': 'main', 'repo': {'full_name': 'Org/Repo'}}}]
        for item in invalid:
            with self.subTest(item=item):
                self.client._opener.open.reset_mock()
                self.client._opener.open.return_value = Response([item])
                with self.assertRaises(GitHubError):
                    self.client.create_draft(self.plan)
                self.assertEqual(self.client._opener.open.call_count, 1)
        for response in (Response([pr(), pr()]), Response([pr()] * 100), Response([], link='<x>; rel="next"'), Response({})):
            self.client._opener.open.return_value = response
            with self.assertRaises(GitHubError):
                self.client.create_draft(self.plan)

    def test_invalid_created_response(self):
        self.client._opener.open.side_effect = [Response([]), Response(pr(draft=False), 201)]
        with self.assertRaises(GitHubError):
            self.client.create_draft(self.plan)

    def test_transport_and_bad_responses_sanitized(self):
        for failure in (HTTPError('https://x/secret-token', 302, 'secret-token', Message(), None),
                        URLError('secret-token')):
            self.client._opener.open.side_effect = failure
            with self.assertRaises(GitHubError) as caught:
                self.client.create_draft(self.plan)
            self.assertNotIn('secret-token', str(caught.exception))
        self.client._opener.open.side_effect = None
        for raw in (b'bad', b'\xff', b'x' * (_MAX_BYTES + 1)):
            self.client._opener.open.return_value = Response(raw)
            with self.assertRaises(GitHubError):
                self.client.create_draft(self.plan)

    def test_no_redirects_or_proxy(self):
        handler = _NoRedirect()
        request = Request('https://api.github.com/', headers={'Authorization': 'Bearer secret-token'})
        for code in (301, 302, 303, 307, 308):
            self.assertIsNone(handler.redirect_request(request, None, code, '', Message(), 'https://evil.example'))
        with patch('integrations.github.client.build_opener') as opener:
            GitHubClient('token', authorized_repository='Org/Repo', authorized_head='a', authorized_base='b')
            self.assertEqual(opener.call_args.args[0].proxies, {})
            self.assertIsInstance(opener.call_args.args[1], _NoRedirect)

    def test_validation_and_authorization_before_network(self):
        for branch in ('main', 'MAIN', '', '../bad', 'a//b', '-x', 'a.lock', 'x?y'):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                prepare_pull_request(repository='Org/Repo', head=branch, base='develop', title='x')
            with self.assertRaises(ValueError):
                prepare_pull_request(repository='Org/Repo', head='feature', base=branch, title='x')
        for repo in ('../bad', 'x/y/z', 'x/r.git', 'x@evil/y', ''):
            with self.assertRaises(ValueError):
                prepare_pull_request(repository=repo, head='a', base='b', title='x')
        for args in ({'repository': 'other/repo', 'head': 'feature/a', 'base': 'develop'},
                     {'repository': 'Org/Repo', 'head': 'other', 'base': 'develop'},
                     {'repository': 'Org/Repo', 'head': 'feature/a', 'base': 'other'}):
            with self.assertRaises(ValueError):
                self.client.create_draft(PullRequestPlan(title='x', body='', **args))
        self.client._opener.open.assert_not_called()
        for timeout in (0, True, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                GitHubClient('token', authorized_repository='x/y', authorized_head='a', authorized_base='b', timeout=timeout)


if __name__ == '__main__':
    unittest.main()
