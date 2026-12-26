### Assistant publication limits

Removed site, organization and individual publication limits, their administration endpoints and controls, the publication counter and `MAX_PUBLISHED_ASSISTANTS`. The current account response no longer includes `published_assistants_count`, `max_published_assistants`, `quota_source` or `can_publish`.

Existing links keep working. Teachers can publish more assistants and withdraw existing publications. Disabled assistants must still be enabled before publishing. Spending, storage and upload controls are unchanged. Existing limit records stay in the database and no longer limit publishing. They are deleted with their organization and do not prevent its deletion after a migration.
