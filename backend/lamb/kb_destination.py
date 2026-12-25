"""Which token LAMB presents to which KB server.

An organization's configuration names the address of its KB server and may hold a token
for it. An organization administrator can change that address. The deployment's own token
(``LAMB_KB_SERVER_TOKEN``) must therefore never follow the address: sent to a server the
administrator chose, it would hand that server the key to every organization's documents.

The rule:

- the deployment's token goes only to the deployment's KB server: ``LAMB_KB_SERVER`` and
  the other addresses of that same server listed in ``LAMB_KB_SERVER_ALIASES`` (comma
  separated; for instance its public address behind the proxy);
- that server is always given the deployment's token, whatever the organization stores:
  it accepts no other, and a copy stored before the token was changed would be refused;
- that holds also when the organization's stored token is a copy of the deployment's
  token, which is how installations were set up before;
- a token of the organization's own goes wherever the organization points.
"""
import hmac
import os
from typing import Optional
from urllib.parse import urlsplit

from lamb.logging_config import get_logger

logger = get_logger(__name__, component="KB")

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _normal(url: Optional[str]):
    parts = urlsplit((url or "").strip())
    scheme = (parts.scheme or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    return scheme, (parts.hostname or "").lower(), port or _DEFAULT_PORTS.get(scheme), parts.path.rstrip("/")


def deployment_addresses():
    """The addresses of the deployment's own KB server."""
    listed = [os.getenv("LAMB_KB_SERVER", "")] + os.getenv("LAMB_KB_SERVER_ALIASES", "").split(",")
    return [address.strip() for address in listed if address.strip()]


def is_deployment_kb(url: Optional[str]) -> bool:
    """Whether ``url`` is one of the addresses of the deployment's own KB server."""
    if not (url or "").strip():
        return False
    wanted = _normal(url)
    return bool(wanted[1]) and any(_normal(address) == wanted for address in deployment_addresses())


def _deployment_token() -> str:
    return os.getenv("LAMB_KB_SERVER_TOKEN") or ""


def token_for(url: Optional[str], organization_token: Optional[str] = None,
              organization: str = "") -> Optional[str]:
    """The token to present to the KB server at ``url``, or None when none may be sent."""
    deployment = _deployment_token()
    own = (organization_token or "").strip()
    if is_deployment_kb(url):
        # The deployment's server answers to the deployment's token and to no other, so that is
        # what it is given, whatever the organization stores. A copy kept from before a change
        # of the token would be refused, and every organization would lose its documents at once.
        return deployment or own or None
    is_copy = bool(own and deployment) and hmac.compare_digest(own.encode("utf-8"), deployment.encode("utf-8"))
    if own and not is_copy:
        return own
    _log_withheld(url, organization)
    return None


def withhold_deployment_copy(url: Optional[str], token: Optional[str], organization: str = "") -> Optional[str]:
    """``token`` unchanged, except that a copy of the deployment's token is withheld (None) when
    ``url`` is not the deployment's KB server. Unlike ``token_for`` it never supplies a token, for
    callers where an empty token must stay empty."""
    deployment = _deployment_token()
    own = (token or "").strip()
    is_copy = bool(own and deployment) and hmac.compare_digest(own.encode("utf-8"), deployment.encode("utf-8"))
    if is_copy and not is_deployment_kb(url):
        _log_withheld(url, organization)
        return None
    return token


def _log_withheld(url: Optional[str], organization: str) -> None:
    if not (url or "").strip():
        return  # No old KB Server: a new installation, where nothing is wrong.
    host = _normal(url)[1] or "an address without a host"
    logger.error(
        f"KB token withheld for organization {organization or '(unknown)'}: its KB address ({host}) is not "
        "this deployment's KB server, so the deployment's token is not sent there. Point the organization "
        "at LAMB_KB_SERVER, list the address in LAMB_KB_SERVER_ALIASES if it is the same server, or give "
        "the organization a token of its own."
    )
