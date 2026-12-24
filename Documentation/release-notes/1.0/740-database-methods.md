### Removed database methods (#740)

If your school has scripts that call `LambDatabaseManager` directly, check them for the following 30 removed methods. The underlying tables and previous migrations are unchanged.

- **Old copies between organizations** · `migrate_users`, `migrate_roles`, `migrate_assistants`, `migrate_templates`, `migrate_usage_logs`
- **Users and LTI** · `create_lti_user`, `get_creator_user_by_token`, `get_lti_users_by_assistant_id`, `record_student_consent`, `get_activity_user`, `get_all_activity_user_owi_ids`
- **Assistants** · `get_full_list_of_assistants`, `get_published_assistants_by_owner`, `get_published_assistant_by_id`, `update_assistant_name`, `count_lamb_chats_for_assistant`
- **Collections and KBs** · `get_collections_by_owner`, `get_collection_by_id`, `insert_collection`, `get_all_kb_registry_entries`
- **API keys** · `create_api_key`, `get_api_key_by_hash`, `list_api_keys_for_user`, `revoke_api_key`, `touch_api_key`
- **Other** · `get_database_stats`, `get_bulk_import_logs`, `get_config_key`, `set_config_key`, `delete_config_key`
