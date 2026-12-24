### Creator accounts stay in their organizations

Removed the Creator move dialog, its preview and confirmation endpoints, and the system user picker when creating an organization. The organization creation API no longer accepts `admin_user_id` and `lamb org create` no longer accepts `--admin-user-id`.

Existing accounts, data and roles stay in place. To appoint an administrator, promote a member of that organization.
