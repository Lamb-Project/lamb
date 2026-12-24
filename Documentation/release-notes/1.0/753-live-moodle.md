# Live Moodle course review

LEGATUS reads the course directly from Moodle. The former `moodle sync` and `moodle cache show` commands and their stored copies of rosters, forums, assignments, submissions and calendar events have been removed. The standalone LAMB client had no separate implementation of those commands.

At startup LAMB removes only the retired `course-cache` directories belonging to numbered organization and user directories, including those in the old private archive and legacy Moodle storage. Connections, imported documents, saved charts and active result receipts are preserved. Review any reported symbolic link before restarting the upgrade.
