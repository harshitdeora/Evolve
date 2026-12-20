"""Bounded, read-only GitHub repository inspection."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class RepositoryError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def inspect_repository(owner, name):
    if (not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})', owner)
            or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', name)
            or name in ('.', '..') or name.lower().endswith('.git')):
        raise ValueError('Invalid GitHub repository')
    request = Request(f'https://api.github.com/repos/{owner}/{name}', headers={
        'Accept': 'application/vnd.github+json', 'User-Agent': 'EVOLVE-local',
        'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise RepositoryError('GitHub response exceeded the limit')
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get('private') is not False
                or not isinstance(data.get('full_name'), str)
                or data['full_name'].lower() != f'{owner}/{name}'.lower()
                or not isinstance(data.get('default_branch'), str)
                or not isinstance(data.get('size'), int)):
            raise RepositoryError('Repository metadata could not be verified')
        language = data.get('language')
        return {'repository': data['full_name'], 'default_branch': data['default_branch'],
                'language': language if isinstance(language, str) and len(language) <= 100 else None,
                'size_kb': data['size'], 'private': False}
    except HTTPError as exc:
        raise RepositoryError('Repository is unavailable or GitHub access is limited') from exc
    except (URLError, OSError, ValueError, TypeError) as exc:
        raise RepositoryError('Could not retrieve repository information') from exc
