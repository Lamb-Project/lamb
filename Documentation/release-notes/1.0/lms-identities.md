### LMS accounts, Team activities and Gen AI Workshops

An organization uses one LMS origin. The same LMS can serve multiple organizations. An instructor keeps their Team membership when switching between their own Creator accounts. Two installations can use the same user number and activity number independently.

- Open an activity as an instructor to use the accounts available to you. An organization code or teaching another member’s personal activity can qualify you for a personal Creator account. The old Creator placement now opens existing accounts only.
- Choose a Team during setup to make it the owner of the activity. Instructors who enter join that Team automatically, including in an ordinary chat. This does not create personal accounts. The Team owner can grant or withdraw co-ownership.
- Students open the Gen AI Workshop directly from the course. We removed classroom invitation codes and student Team membership. Students share a workspace for that activity. Instructors open the student action log from that activity. These actions no longer appear in Team history.
- A learner launch offers no personal Creator or staff access, even to someone who teaches elsewhere.

**Before upgrading**, back up the database and confirm that LTI 1.1 launches supply a stable installation identifier. LAMB refuses a launch without one.

**After upgrading there is nothing to configure.** The first time a teacher or student enters an organization through LTI, LAMB records that LMS as the organization's own and links its existing accounts, activities and Teams to it. It stays that way. This assumes that everything an organization has comes from one LMS.

**When you add LTI 1.3 to a Moodle that already uses LTI 1.1**, write the name the organization already has in **LMS installation**, in the LTI 1.3 registration. A new Moodle tool can name the same LMS by a site id. LAMB then refuses the launch and shows this correction. Activities, accounts and conversations continue on either version.

LEGATUS no longer reminds administrators to lock their organization to an LMS.

A teacher with an LTI account can administer an organization. They cannot be the global administrator.

Previous workshops keep their links. Old student grants and classroom codes expire. Old logs remain in the database. Existing shared assets stay with the Team because LAMB cannot reliably identify the class that produced them. New workshop work starts in a separate space. The migration keeps existing tables and identifiers.
