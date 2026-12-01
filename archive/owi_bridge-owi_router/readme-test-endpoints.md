Moved from `backend/lamb/owi_bridge/readme.md` on 2026-12-01: curl examples for the `/lamb/v1/OWI/*` endpoints of
`owi_router.py`, which was unmounted on 2025-12-27 (security) and is archived next to this file.

```
test endpoints:
# create user
curl -X POST http://localhost:9099/lamb/v1/OWI/users \
-H 'Authorization: Bearer 0p3n-w3bu!' \
-H 'Content-Type: application/json' \
-d '{"name": "User 1", "email": "user-1@example.com", "password": "secure_password"}'

TODO -> test 

# Verify user
curl -X POST http://localhost:9099/lamb/v1/OWI/users/verify \
  -H "Content-Type: application/json" \
  -d '{"email": "user-1@example.com", "password": "secure_password"}'

# Update password
curl -X PUT http://localhost:9099/lamb/v1/OWI/users/some-uuid/password \
  -H "Content-Type: application/json" \
  -d '{"new_password": "new_secure_password"}'

# Deactivate user
curl -X DELETE http://localhost:8000/owi/users/some-uuid

# groups
TODO -> test  
# Create a group
curl -X POST http://localhost:9099/lamb/v1/OWI/groups \
-H "Authorization: Bearer 0p3n-w3bu!" \
-H "Content-Type: application/json" \
-d '{
  "name": "Test Group",
  "user_id": "owner_user_id",
  "description": "A test group",
  "permissions": {"read": true, "write": true},
  "user_ids": ["user1", "user2"]
}'

# Get a group
curl -X GET http://localhost:9099/lamb/v1/OWI/groups/some-group-id \
-H "Authorization: Bearer 0p3n-w3bu!"

# Get user's groups
curl -X GET http://localhost:9099/lamb/v1/OWI/groups/user/some-user-id \
-H "Authorization: Bearer 0p3n-w3bu!"

# Update a group
curl -X PUT http://localhost:9099/lamb/v1/OWI/groups/some-group-id \
-H "Authorization: Bearer 0p3n-w3bu!" \
-H "Content-Type: application/json" \
-d '{
  "name": "Updated Group Name",
  "permissions": {"read": true, "write": false}
}'

# Add user to group
curl -X PUT http://localhost:9099/lamb/v1/OWI/groups/some-group-id/users/new-user-id \
-H "Authorization: Bearer 0p3n-w3bu!"

# Remove user from group
curl -X DELETE http://localhost:9099/lamb/v1/OWI/groups/some-group-id/users/old-user-id \
-H "Authorization: Bearer 0p3n-w3bu!"
```
