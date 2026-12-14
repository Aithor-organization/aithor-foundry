"""Redistribution notices travel with both source trees, outside the agent's executable profile."""
import fnmatch
import re
import tomllib

from .dependencies import Blocked

# These names may be carried as inert text. In particular, a .py/.pth/.sh suffix is never
# treated as a notice. LICENSES/MIT.txt and LICENSE.Apache-2.0 are common SPDX layouts.
STEM = r'(?:LICEN[CS]E|COPYING|COPYRIGHT|NOTICE|AUTHORS|THIRD[-_ ]?PARTY[-_ ]?(?:NOTICES?|LICENSES?))'
QUALIFIER = r'(?:[-_][a-z0-9_-]+(?:\.\d+[a-z0-9_-]*)*|\.(?:MIT|BSD(?:[-_][a-z0-9_-]+)?|Apache-\d+(?:\.\d+)*|LESSER|LIBRARY|exception))'
NAMED = re.compile(STEM + QUALIFIER + r'?(?:\.(?:txt|md|rst))?', re.I)
RELATED = re.compile(STEM + r'(?:[._-]|$)', re.I)
LICENSE_DIR = {'licenses', 'licences'}
TEXT_SUFFIXES = {'.txt', '.md', '.rst'}


def is_notice(path):
    parts = path.split('/')
    name = parts[-1]
    in_license_dir = any(part.lower() in LICENSE_DIR for part in parts[:-1])
    if not in_license_dir and not RELATED.match(name):
        return False
    suffix = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    if in_license_dir and suffix in TEXT_SUFFIXES:
        return True
    if NAMED.fullmatch(name):
        return True
    raise Blocked('LICENSE_FILE_UNSUPPORTED: cannot preserve this legal file as plain text: ' + path)


def split(blobs):
    code, notices = {}, {}
    for path, raw in blobs.items():
        if is_notice(path):
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                raise Blocked('LICENSE_FILE_UNSUPPORTED: expected UTF-8 text: ' + path) from None
            if any(ord(c) < 32 and c not in '\t\r\n\f' for c in text):
                raise Blocked('LICENSE_FILE_UNSUPPORTED: expected plain text: ' + path)
            notices[path] = raw
        else:
            code[path] = raw
    return code, notices


def check_declarations(blobs, left_out):
    """Fail before approval when a declared license is absent or its file selection cannot be verified."""
    if 'pyproject.toml' not in blobs:
        return
    try:
        project = tomllib.loads(blobs['pyproject.toml'].decode()).get('project', {})
    except (UnicodeError, ValueError):
        return  # normal metadata admission reports the parse error
    if not isinstance(project, dict):
        return
    def check(pattern, *, literal=False):
        if not isinstance(pattern, str) or not pattern or '**' in pattern or '\\' in pattern:
            raise Blocked('LICENSE_DECLARATION_UNSUPPORTED: expected a relative filename or single-level pattern')
        parts = pattern.split('/')
        if any(p in ('', '.', '..') for p in parts) or any(re.search(r'[*?\[]', p) for p in parts[:-1]):
            raise Blocked('LICENSE_DECLARATION_UNSUPPORTED: ' + pattern)

        def matches(path):
            if literal:
                return path == pattern
            dirs = path.split('/')
            return dirs[:-1] == parts[:-1] and fnmatch.fnmatchcase(dirs[-1], parts[-1])

        claimed = [name for name in blobs if matches(name)]
        if not claimed or not all(is_notice(name) for name in claimed) or any(matches(n.rstrip('/')) for n in left_out):
            raise Blocked('LICENSE_DECLARATION_UNSUPPORTED: declared notices must be included as legal text: ' + pattern)

    patterns = project.get('license-files', [])
    if not isinstance(patterns, list):
        raise Blocked('LICENSE_DECLARATION_UNSUPPORTED: expected project.license-files to be a list')
    for pattern in patterns:
        check(pattern)
    license_value = project.get('license')
    if isinstance(license_value, dict) and 'file' in license_value:
        check(license_value['file'], literal=True)
