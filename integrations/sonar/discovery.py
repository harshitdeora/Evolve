"""Convert caller-supplied Sonar issue records into bounded discovery inputs.

This module does not authenticate, fetch, or verify the origin of its inputs.
"""

from discovery.ranking import Limits, _path

_MAX_ISSUES = 100
_MAX_KEY_CHARS = 400
_MAX_LINE = 2_147_483_647
_SEVERITIES = frozenset({"BLOCKER", "CRITICAL", "MAJOR", "MINOR", "INFO"})


def discovery_issues(issues, *, project_key):
    """Return detached discovery inputs from a complete SonarClient issues list.

    The caller is responsible for authenticated acquisition, complete scope,
    and binding the response to the expected project, branch and snapshot.
    No such claims are established by this conversion.
    """
    if (type(project_key) is not str or not project_key or len(project_key) > _MAX_KEY_CHARS
            or any(ord(c) < 32 or ord(c) == 127 or c == ',' for c in project_key)):
        raise ValueError("invalid project key")
    if type(issues) is not list or len(issues) > _MAX_ISSUES:
        raise ValueError("invalid issue list")
    result, keys = [], set()
    prefix = project_key + ':'
    limits = Limits()
    for issue in issues:
        if type(issue) is not dict:
            raise ValueError("invalid issue")
        key = issue.get('key')
        if (type(key) is not str or not key or len(key) > _MAX_KEY_CHARS
                or any(ord(c) < 32 or ord(c) == 127 for c in key) or key in keys):
            raise ValueError("invalid issue key")
        keys.add(key)
        component = issue.get('component')
        if (type(component) is not str or len(component) > len(prefix) + limits.max_path_chars
                or not component.startswith(prefix)):
            raise ValueError("invalid issue component")
        path = component[len(prefix):]
        _path(path, limits)
        if any(ord(c) < 32 or ord(c) == 127 for c in path):
            raise ValueError("invalid issue path")
        severity = issue.get('severity')
        if type(severity) is not str or severity not in _SEVERITIES:
            raise ValueError("invalid issue severity")
        text_range = issue.get('textRange', {})
        if type(text_range) is not dict:
            raise ValueError("invalid issue range")
        line = issue.get('line')
        start = text_range.get('startLine')
        for value in (line, start):
            if value is not None and (type(value) is not int or not 1 <= value <= _MAX_LINE):
                raise ValueError("invalid issue line")
        if line is not None and start is not None and line != start:
            raise ValueError("inconsistent issue line")
        converted = {'component': path, 'severity': severity}
        if line is not None or start is not None:
            converted['line'] = line if line is not None else start
        result.append(converted)
    return result
