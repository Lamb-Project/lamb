### Bulk import users

Prepare a JSON file:

```json
{
  "version": "1.0",
  "users": [
    {"email": "a@uni.edu", "name": "User A", "user_type": "creator", "enabled": true},
    {"email": "b@uni.edu", "name": "User B", "user_type": "creator", "enabled": true}
  ]
}
```

Validate first with `--dry-run`:

```bash
lamb user bulk-import users.json --dry-run
```

Then execute the import:

```bash
lamb user bulk-import users.json
```

