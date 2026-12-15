"""Copyable student settings. Neither snippet takes a secret from the template."""
import json
import shlex
from urllib.parse import urlsplit


def public_endpoint(address):
    """Do not show embedded credentials, query strings or ambiguous addresses."""
    try:
        parts = urlsplit(address)
        port = parts.port
    except (ValueError, TypeError):
        return ''
    if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
            or port == 0 or parts.query or parts.fragment or '\\' in address
            or any(c.isspace() or not c.isprintable() for c in address)):
        return ''
    return address.rstrip('/')


def setup_examples(endpoint, models):
    if not endpoint:
        return []
    url = urlsplit(endpoint)
    encrypted = url.scheme == 'https' or url.hostname in ('localhost', '127.0.0.1', '::1')
    root = endpoint[:-3] if endpoint.endswith('/v1') else endpoint
    result = []
    for model in models:
        if not isinstance(model, str) or not model.strip() or not model.isprintable():
            continue
        if not encrypted:
            result.append({'name': model})
            continue
        request = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': 'hello'}]})
        # The subshell keeps the key out of the parent environment. The two
        # reading prompts have no embedded credentials or user-supplied values.
        probe = '\n'.join([
            '(',
            '  IFS= read -rs -p "Paste your LAMB key and press Enter " LAMB_ACCESS_KEY || exit 1',
            "  printf '\\n'",
            "  printf 'Authorization: Bearer %s\\n' \"$LAMB_ACCESS_KEY\" |",
            "    curl --disable --fail --silent --show-error --globoff --header @- \\",
            "      --header 'Content-Type: application/json' \\",
            f"      --data-binary {shlex.quote(request)} \\",
            '      --url ' + shlex.quote(endpoint + '/chat/completions'),
            ')',
        ])
        claude = '\n'.join([
            '(',
            '  export ANTHROPIC_BASE_URL=' + shlex.quote(root),
            '  export ANTHROPIC_MODEL=' + shlex.quote(model),
            '  IFS= read -rs -p "Paste your LAMB key and press Enter " ANTHROPIC_AUTH_TOKEN || exit 1',
            "  printf '\\n'",
            '  export ANTHROPIC_AUTH_TOKEN',
            '  claude',
            ')',
        ])
        result.append({'name': model, 'probe': probe, 'claude': claude})
    return result
