"""Provider keys stay with the organization. A job receives them when it starts."""


def for_import(organization_id: str, required: list[str]) -> dict[str, str]:
    """Only the keys the plugin declares, such as ``firecrawl_key`` and ``firecrawl_url`` for ``firecrawl``."""
    if not required or not organization_id.isdigit():
        return {}
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    from lamb.database_manager import LambDatabaseManager

    organization = LambDatabaseManager().get_organization_by_id(int(organization_id))
    if not organization:
        return {}
    saved = OrganizationConfigResolver.library_setup(organization).get("external_service_keys") or {}
    return {name: value for name, value in saved.items()
            if any(name == key or name.startswith(key + "_") for key in required)}
