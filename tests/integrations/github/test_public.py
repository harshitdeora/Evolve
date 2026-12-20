import io
import json
import unittest
from unittest.mock import patch

from integrations.github.public import inspect_repository, RepositoryError


class Response(io.BytesIO):
    pass


class PublicRepositoryTests(unittest.TestCase):
    def test_public_metadata_is_projected(self):
        payload = {'full_name': 'owner/example', 'private': False, 'default_branch': 'main',
                   'size': 42, 'language': 'Python', 'secret': 'not returned'}
        with patch('integrations.github.public.build_opener') as opener:
            opener.return_value.open.return_value = Response(json.dumps(payload).encode())
            result = inspect_repository('owner', 'example')
        self.assertEqual(result, {'repository': 'owner/example', 'default_branch': 'main',
                                  'size_kb': 42, 'language': 'Python', 'private': False})
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.github.com/repos/owner/example')
        self.assertIsNone(request.get_header('Authorization'))

    def test_invalid_input_and_private_metadata_fail_closed(self):
        for owner, name in [('evil.example', 'repo'), ('owner', '../repo'), ('owner', 'repo.git')]:
            with self.assertRaises(ValueError):
                inspect_repository(owner, name)
        with patch('integrations.github.public.build_opener') as opener:
            opener.return_value.open.return_value = Response(b'{"private":true}')
            with self.assertRaises(RepositoryError):
                inspect_repository('owner', 'repo')
