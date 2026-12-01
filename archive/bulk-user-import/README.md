# Bulk user import (dropped 2026-12-01)

An organization administrator sent a JSON list of users; LAMB validated it, created the users and logged the run.
Three endpoints under `/creator/admin/org-admin/users/bulk-import/` (`validate`, `execute`, `template`) and the client
command `lamb user bulk-import FILE [--dry-run]`. No web page used it.

It never worked: `bulk_operations.py` imported `backend.lamb...`, a package that does not exist where the backend runs,
so all three endpoints answered 500 from the day they were added (6 November 2025). Dropped by Marc's decision
(Lamb-Project/lamb#595). The `bulk_import_logs` table stays: the bulk enable and disable operations log into it.

Files: the module as it was, the removed endpoints, schemas, client command and tutorial section.
