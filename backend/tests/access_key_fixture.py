"""Keys for tests of the runner itself, not of access: access has its own tests (test_access_keys.py)."""
from lamb.access_keys import Key


def open_key(origin="teacher", owner_user_id=7, organization_id=1, key_id=0):
    """A key that opens every assistant, so that a test of something else is not refused."""
    return Key(id=key_id, origin=origin, organization_id=organization_id, owner_user_id=owner_user_id,
               check=lambda assistant: True)


def closed_key(**fields):
    """A key that opens no assistant."""
    from dataclasses import replace
    return replace(open_key(**fields), check=lambda assistant: False)
