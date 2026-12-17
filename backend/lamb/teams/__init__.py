"""Organization-owned collaborative workspaces."""

# Reserved, non-login identities created by service.create. The owner address is
# also the ownership key on older assistant, library and sharing APIs.
TEAM_SUFFIX = "@lamb-team.invalid"
PERSONAL_ASSISTANT = f"COALESCE(a.owner, '') NOT LIKE '%{TEAM_SUFFIX}'"


def team_owner(email):
    return str(email or "").lower().endswith(TEAM_SUFFIX)
