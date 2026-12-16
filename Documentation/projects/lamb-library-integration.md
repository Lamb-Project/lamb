# Library imports in an organization

An administrator decides which import plugins the organization's creators may
use by setting `setups.default.library.allowed_import_plugins`. The setting
applies to uploads, URL imports and YouTube transcripts in Creator and the CLI.
Keep the Library Manager connection and service keys in the existing library setup.

| Setting | Plugins available to creators | Policy in the API |
| --- | --- | --- |
| Key omitted | Every plugin enabled on this organization's Library Manager | `inherited` |
| `[]` | None | `blocked` |
| `["simple_import", "url_import"]` | These exact names, only when enabled on the manager | `restricted` |
| `null`, a string, or a list containing a malformed entry | None until the setting is corrected | `invalid` |

Use whole, case-sensitive plugin names. Each entry must be a nonempty printable
string without surrounding spaces. A name missing from the manager does not
grant access to other plugins. A plugin still needs its supported source type
and any required service credentials.

**Upgrade check.** Review organizations that saved an empty list in older
versions. That value previously left the menu unrestricted. Remove the key to
inherit the server list, or specify the required plugins. No automatic rewrite
can determine what the administrator intended.

## Verify the result

With Libraries enabled, open **Organization Admin**, then **Configuration**
and **General**. Select **Check available plugins**. Use **Refresh list**
after changing the organization or server configuration.

An organization administrator can also check the effective names and policy at
`GET /creator/admin/org-admin/settings/library-plugins`. A platform
administrator can select another organization with `?org=school-slug`.
The response excludes credentials and plugin configuration.

Sign in as a creator in the organization. `GET /creator/libraries/plugins`
returns the effective `plugins` and `plugin_policy`. With only
`simple_import` allowed, a text file can use that plugin. A URL sent with
`url_import` receives HTTP 403 with the plugin name and a hint for the
administrator. Repeat the request after a policy change to see the new result.

Creator resolves the policy again on every submission, including default
plugin choices. It rejects a disallowed import before forwarding content
or service credentials to Library Manager. Changes affect subsequent requests.
Jobs already accepted continue running. Restoring a library archive copies
previously imported items without running an import plugin. Reading existing
items, sharing and archive restore keep their separate permissions.

Restrict access to the Library Manager service token to trusted services.
The manager enforces its [server plugin settings](../../library-manager/README.md#configuration).
Creator enforces the organization policy for requests from its clients.
