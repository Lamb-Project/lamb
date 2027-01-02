# Creator input validation

This checkout registers **313 operations** at **244 paths**. FastAPI declares request bodies for 99 operations. The review accounts for 47 further POST, PUT or PATCH operations without a declared body, including actions that take no body.

Use the operation row to find its handler. Plain field names are query parameters unless marked as path or header inputs. A question mark means the field may be omitted. An equals sign introduces the declared default. The body model table below expands JSON model names. The table excludes response models, authentication credentials and example data.

Each section describes the client flow and the server rule to preserve. The last column identifies the handler and lists selected checks it calls directly. Conditions, helpers, dependencies, middleware, custom validators and remote services can impose further checks. A row is a source review, never a claim that every branch was exercised. Run the tests for the affected area before changing a rule.

## Decisions for clients

- Minimal assistant creation needs a name. The owner’s organization supplies the model and connector. The normal processor is `simple_augment` and retrieval defaults to `no_rag`. New assistant names are sanitized and prefixed by the server.
- For partial edits, `metadata` wins over `api_callback` and `system_prompt` wins over `instructions`. A complete plugin configuration replaces stored metadata, with the existing prompt-filter compatibility rule. A partial edit keeps unspecified settings. Reject malformed metadata before filling defaults.
- For `simple_augment`, a nonempty plain template must contain `{user_input}`. A KB or single-file processor needs `{user_input}`, `{context}` and its source. A rubric needs a rubric selection. Its prompt template is empty or fixed to `{user_input}`. Leave the legacy saved rubric template alone on an unrelated edit. Custom prompt processors own their rules.
- Keep actionable `detail` strings. Input helpers expose `X-Lamb-Error` and `X-Lamb-Field` for supported validation failures. Model validation may return a structured 422 detail list. Read a job or run result separately from the acceptance of its request.
- When editing a test, omit fields that should stay unchanged. Empty `expected_behavior` clears the expectation. To run every case send an empty object or no body. A single case needs a valid `scenario_id`. The client and embedded shell check this selection before an API call.

## Maintaining this review

Run `python -m scripts.creator_input_contracts --check` from `backend` in the test environment. The command uses a temporary database and ignores local deployment settings. When a contract changes, review `backend/scripts/creator_input_review.json` alongside the form, CLI and server. Then use `--write` and inspect the diff. Use `--standalone` for a snapshot without checkout-relative source links.

Test coverage includes `test_creator_input_documents.py`, `test_creator_assistant_defaults.py`, `test_creator_admin_inputs.py`, `test_assistant_config_rules.py` and `test_assistant_metadata_defaults.py` in `backend/tests`. The CLI tests include `test_scenario_input.py` and `test_liteshell_inventory.py`. The form tests live alongside the assistant components.

## Contents

- [Administration keys and service history](#administration-keys-and-service-history) (5)
- [Analytics and reports](#analytics-and-reports) (9)
- [Assistant test cases](#assistant-test-cases) (10)
- [Assistants](#assistants) (16)
- [Creator API keys](#creator-api-keys) (4)
- [Creator account activation](#creator-account-activation) (4)
- [Creator accounts and roles](#creator-accounts-and-roles) (7)
- [Creator directory](#creator-directory) (2)
- [Creator file routes](#creator-file-routes) (1)
- [Creator profile and assistant sharing](#creator-profile-and-assistant-sharing) (8)
- [Creator sign in and organization choice](#creator-sign-in-and-organization-choice) (4)
- [Creator test chat](#creator-test-chat) (4)
- [Delegated support](#delegated-support) (5)
- [Descriptions of the figures](#descriptions-of-the-figures) (4)
- [Embedding model](#embedding-model) (2)
- [Institutional LTI and Creator settings](#institutional-lti-and-creator-settings) (7)
- [Knowledge Bases](#knowledge-bases) (14)
- [Knowledge base configuration](#knowledge-base-configuration) (5)
- [LEGATUS Moodle and LLM Access settings](#legatus-moodle-and-llm-access-settings) (7)
- [LEGATUS conversations](#legatus-conversations) (13)
- [LEGATUS documents and notebook](#legatus-documents-and-notebook) (6)
- [LEGATUS execution and recovery](#legatus-execution-and-recovery) (5)
- [LEGATUS fresh conversation](#legatus-fresh-conversation) (2)
- [LTI onboarding and Creator codes](#lti-onboarding-and-creator-codes) (8)
- [Learning activities](#learning-activities) (1)
- [Learning scenarios](#learning-scenarios) (9)
- [Libraries](#libraries) (24)
- [Model selection and providers](#model-selection-and-providers) (2)
- [Moodle](#moodle) (17)
- [Move from the old KB Server](#move-from-the-old-kb-server) (6)
- [Notepads](#notepads) (6)
- [Organization assistant list and defaults](#organization-assistant-list-and-defaults) (3)
- [Organization configuration and export](#organization-configuration-and-export) (5)
- [Organization directory](#organization-directory) (8)
- [Organization media and library choices](#organization-media-and-library-choices) (4)
- [Organization members](#organization-members) (7)
- [Organization migration](#organization-migration) (2)
- [Organization sign up and API access](#organization-sign-up-and-api-access) (4)
- [Personal files](#personal-files) (2)
- [Private storage](#private-storage) (4)
- [Prompt templates](#prompt-templates) (9)
- [Rubrics](#rubrics) (15)
- [Saved chats](#saved-chats) (7)
- [School news](#school-news) (1)
- [Summaries of the documents](#summaries-of-the-documents) (2)
- [Teams](#teams) (16)
- [Transcription](#transcription) (2)
- [Usage totals and quotas](#usage-totals-and-quotas) (5)
- [Body models](#body-models)

## Administration keys and service history

[`lib/services/apiKeysService.js`](../frontend/svelte-app/src/lib/services/apiKeysService.js) is a starting point for the client flow. The administrator lists keys and selects a record to issue or revoke. The service log has separate school and site views.

Use the current role and selected organization for school operations. Check site access separately and restrict returned key information to the operation.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE admin/org-admin/keys/{key_id}` | `path key_id integer`<br>`org? string or null` | [`revoke_admin_key`](../backend/creator_interface/organizations/services.py#L85) |
| `GET admin/org-admin/keys` | `org? string or null` | [`list_admin_keys`](../backend/creator_interface/organizations/services.py#L43) |
| `GET admin/org-admin/service-log` | `org? string or null`<br>`limit? integer >= 1 <= 100 = 20`<br>`offset? integer >= 0 <= 2147483647 = 0` | [`organization_service_log`](../backend/creator_interface/organizations/services.py#L13) |
| `GET admin/service-log` | `limit? integer >= 1 <= 100 = 20`<br>`offset? integer >= 0 <= 2147483647 = 0` | [`site_service_log`](../backend/creator_interface/organizations/services.py#L26) |
| `POST admin/org-admin/keys` | `org? string or null`<br>JSON `AdminKeyBody` | [`issue_admin_key`](../backend/creator_interface/organizations/services.py#L55) |

## Analytics and reports

[`lib/services/analyticsService.js`](../frontend/svelte-app/src/lib/services/analyticsService.js) is a starting point for the client flow. The conversation list and CSV share the same date, text and origin filters. When opening a conversation, send its source with its ID.

The owner and explicit recipients can read assistant history. Activity teachers retain their own activity scope. Organization administration alone gives counts only. Creator omits participant names, even when the LTI dashboard can show them. Recheck access to saved reports.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET analytics/assistant/{assistant_id}/analysis-context` | `path assistant_id integer`<br>`start_date? string or null`<br>`end_date? string or null`<br>`dimensions? string = "full"`<br>`limit? integer >= 1 <= 50 = 20`<br>`scenario_id? string or null` | [`analysis_context`](../backend/creator_interface/analytics_router.py#L185)<br>`require_analysis_access` |
| `GET analytics/assistant/{assistant_id}/analysis-reports/{report_id}` | `path assistant_id integer`<br>`path report_id string`<br>`draft? boolean = false` | [`analysis_report`](../backend/creator_interface/analytics_router.py#L216)<br>`require_analysis_access`, `require_report_activity_access` |
| `GET analytics/assistant/{assistant_id}/analysis-reports` | `path assistant_id integer` | [`analysis_reports`](../backend/creator_interface/analytics_router.py#L199)<br>`require_analysis_access`, `require_report_activity_access` |
| `GET analytics/assistant/{assistant_id}/chats/export` | `path assistant_id integer`<br>`start_date? string or null`<br>`end_date? string or null`<br>`user_id? string or null`<br>`search_content? string or null`<br>`format? string matches ^csv$ = "csv"`<br>`source? activity / lamb_internal / api or null` | [`export_assistant_chats`](../backend/creator_interface/analytics_router.py#L280)<br>`_require_chat_access` |
| `GET analytics/assistant/{assistant_id}/chats/{chat_id}` | `path assistant_id integer`<br>`path chat_id string`<br>`source? activity / lamb_internal / api or null` | [`get_chat_detail`](../backend/creator_interface/analytics_router.py#L310)<br>`_require_chat_access` |
| `GET analytics/assistant/{assistant_id}/chats` | `path assistant_id integer`<br>`start_date? string or null`<br>`end_date? string or null`<br>`user_id? string or null`<br>`search_content? string or null`<br>`page? integer >= 1 = 1`<br>`per_page? integer >= 1 <= 100 = 20`<br>`source? activity / lamb_internal / api or null` | [`list_assistant_chats`](../backend/creator_interface/analytics_router.py#L237)<br>`_require_chat_access` |
| `GET analytics/assistant/{assistant_id}/stats` | `path assistant_id integer`<br>`start_date? string or null`<br>`end_date? string or null`<br>`source? activity / lamb_internal / api or null` | [`get_assistant_stats`](../backend/creator_interface/analytics_router.py#L340)<br>`check_assistant_access_for_analytics` |
| `GET analytics/assistant/{assistant_id}/timeline` | `path assistant_id integer`<br>`period? string = "day"`<br>`start_date? string or null`<br>`end_date? string or null`<br>`source? activity / lamb_internal / api or null` | [`get_assistant_timeline`](../backend/creator_interface/analytics_router.py#L379)<br>`check_assistant_access_for_analytics` |
| `POST analytics/assistant/{assistant_id}/analysis-reports/{report_id}` | `path assistant_id integer`<br>`path report_id string`<br>JSON `AnalysisReportInput` | [`save_analysis_report`](../backend/creator_interface/analytics_router.py#L227)<br>`require_analysis_access`, `require_report_activity_access` |

## Assistant test cases

[`lib/services/testService.js`](../frontend/svelte-app/src/lib/services/testService.js) is a starting point for the client flow. The form requires a nonblank title and message. The CLI and embedded shell also accept a list of role and content pairs.

Explicit recipients can read cases, runs and evaluations and preview a question without saving a run. Only editors can change cases, run saved tests or record evaluations. Bind the case and run to the assistant. Accept the single-message shorthand or a list. A malformed selector must never dispatch all tests. Validate verdict and evaluator before saving.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE assistant/{assistant_id}/tests/scenarios/{scenario_id}` | `path assistant_id integer`<br>`path scenario_id string` | [`delete_scenario`](../backend/lamb/services/test_router.py#L125)<br>`require_assistant_access` |
| `GET assistant/{assistant_id}/tests/evaluations` | `path assistant_id integer` | [`list_evaluations`](../backend/lamb/services/test_router.py#L286)<br>`require_inspection` |
| `GET assistant/{assistant_id}/tests/runs/{run_id}` | `path assistant_id integer`<br>`path run_id string` | [`get_run`](../backend/lamb/services/test_router.py#L230)<br>`require_inspection` |
| `GET assistant/{assistant_id}/tests/runs` | `path assistant_id integer`<br>`limit? integer = 50` | [`list_runs`](../backend/lamb/services/test_router.py#L218)<br>`require_inspection` |
| `GET assistant/{assistant_id}/tests/scenarios/{scenario_id}` | `path assistant_id integer`<br>`path scenario_id string` | [`get_scenario`](../backend/lamb/services/test_router.py#L91)<br>`require_inspection` |
| `GET assistant/{assistant_id}/tests/scenarios` | `path assistant_id integer` | [`list_scenarios`](../backend/lamb/services/test_router.py#L80)<br>`require_inspection` |
| `POST assistant/{assistant_id}/tests/run` | `path assistant_id integer`<br>Optional JSON with scenario_id, boolean debug_bypass and single-case UUID request_id. No body or {} runs all cases. | [`run_tests`](../backend/lamb/services/test_router.py#L146)<br>`invalid`, `read_object`, `require_assistant_access` |
| `POST assistant/{assistant_id}/tests/runs/{run_id}/evaluate` | `path assistant_id integer`<br>`path run_id string`<br>JSON with verdict (good, bad or mixed). Optional evaluator (user or legatus), notes and dimensions object. | [`evaluate_run`](../backend/lamb/services/test_router.py#L249)<br>`invalid`, `read_object`, `require_assistant_access`, `text_fields` |
| `POST assistant/{assistant_id}/tests/scenarios` | `path assistant_id integer`<br>JSON with title and message or messages. Optional description, scenario_type, expected_behavior and tags. | [`create_scenario`](../backend/lamb/services/test_router.py#L54)<br>`_scenario_fields`, `read_object`, `require_assistant_access` |
| `PUT assistant/{assistant_id}/tests/scenarios/{scenario_id}` | `path assistant_id integer`<br>`path scenario_id string`<br>At least one scenario field. A message replaces the conversation. Empty expected_behavior clears it.<br>Check ownership of both assistant and scenario before modifying it. | [`update_scenario`](../backend/lamb/services/test_router.py#L106)<br>`_scenario_fields`, `read_object`, `require_assistant_access` |

## Assistants

[`lib/services/assistantService.js`](../frontend/svelte-app/src/lib/services/assistantService.js) is a starting point for the client flow. The form trims the name, selects configured providers and checks the prompt, file, rubric or KB choice. It sends a complete configuration on save. The service filters edit fields.

Resolve defaults for the owner, check assistant access and sanitize new names. Merge a partial edit before validating changes to prompt or retrieval inputs. Keep legacy configurations editable when those inputs did not change.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE assistant/delete_assistant/{assistant_id}` | `path assistant_id integer`<br>In a Team or workshop, only the draft author or a Team owner can delete, and only while the assistant is unpublished. | [`delete_assistant_proxy`](../backend/creator_interface/assistant_router.py#L1423)<br>`require_assistant_access` |
| `GET assistant/capabilities` | No declared inputs | [`get_assistant_capabilities`](../backend/creator_interface/assistant_router.py#L364) |
| `GET assistant/defaults` | No declared inputs | [`get_assistant_defaults_for_current_user`](../backend/creator_interface/assistant_router.py#L1745) |
| `GET assistant/export/{assistant_id}` | `path assistant_id integer` | [`export_assistant_proxy`](../backend/creator_interface/assistant_router.py#L1514)<br>`require_assistant_access`, `sanitize_filename` |
| `GET assistant/fixed-document` | `item_id string length >= 1 length <= 64`<br>`assistant_id? integer or null` | [`get_fixed_document`](../backend/creator_interface/assistant_router.py#L384)<br>`require_assistant_access` |
| `GET assistant/get_assistant/{assistant_id}` | `path assistant_id integer` | [`get_assistant_proxy`](../backend/creator_interface/assistant_router.py#L865) |
| `GET assistant/get_assistants` | `limit? integer >= 1 <= 100 = 10`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`search? string length <= 256 or null`<br>`status? published / unpublished or null`<br>`sort_by? name / created_at / updated_at / id = "id"`<br>`sort_order? asc / desc = "desc"`<br>`owner? string length >= 1 length <= 320 or null`<br>`organization_id? integer >= 1 < 9223372036854775808 or null`<br>`page_info? boolean = false` | [`get_assistants_proxy`](../backend/creator_interface/assistant_router.py#L1071) |
| `GET assistant/{assistant_id}/usage` | `path assistant_id integer` | [`get_assistant_usage`](../backend/creator_interface/assistant_router.py#L1016) |
| `PATCH assistant/{assistant_id}/enabled` | `path assistant_id integer`<br>`enabled? boolean or null`<br>Optional JSON `AvailabilityChange or null` | [`change_availability`](../backend/creator_interface/assistant_router.py#L338)<br>`require_assistant_access` |
| `POST assistant/create_assistant` | JSON with name. Optional description, system_prompt or instructions, prompt_template, metadata or api_callback, RAG_Top_k and RAG_collections. Metadata accepts an object or JSON text.<br>Fall back to the organization model for omitted settings. Check the source, template and file binding before saving. | [`create_assistant_directly`](../backend/creator_interface/assistant_router.py#L645)<br>`assistant_input`, `check_notepads`, `check_saved`, `config_errors`, `invalid`, `resolve_for_user`, `sanitize_assistant_name_with_prefix` |
| `POST assistant/generate_assistant_description` | JSON assistant description request. The generator uses name, instructions and prompt_template. | [`generate_assistant_description`](../backend/creator_interface/assistant_router.py#L1178)<br>`read_object` |
| `POST assistant/prompt-filters/preview` | JSON `object`<br>Fields include system_prompt, metadata and validate_only. Check the filter definition against the supplied text. | [`preview_prompt_filters`](../backend/creator_interface/assistant_router.py#L172)<br>`validated_items` |
| `POST assistant/upload_files` | Retired. Returns HTTP 410 and directs clients to KB ingestion. | [`upload_files`](../backend/creator_interface/assistant_router.py#L1509) |
| `PUT assistant/organizations/{slug}/assistant-defaults` | `path slug string`<br>JSON assistant defaults, directly or under assistant_defaults. Text settings and rag_placeholders are checked. | [`update_organization_assistant_defaults`](../backend/creator_interface/assistant_router.py#L1774)<br>`read_defaults`, `require_defaults_admin` |
| `PUT assistant/publish/{assistant_id}` | `path assistant_id integer`<br>JSON `PublishRequest` | [`publish_assistant`](../backend/creator_interface/assistant_router.py#L1610)<br>`require_assistant_access` |
| `PUT assistant/update_assistant/{assistant_id}` | `path assistant_id integer`<br>Partial assistant JSON. Omitted fields survive. Complete plugin metadata replaces the prior configuration. A partial object merges with it.<br>Validate changed retrieval settings against the owner's accessible data. Do not force reconfiguration for a description-only edit. | [`update_assistant_proxy`](../backend/creator_interface/assistant_router.py#L1233)<br>`assistant_input`, `check_notepads`, `check_saved`, `config_errors`, `require_assistant_access`, `resolve_for_user`, `validate_update_plugin_metadata` |

## Creator API keys

[`lib/services/apiKeysService.js`](../frontend/svelte-app/src/lib/services/apiKeysService.js) is a starting point for the client flow. The key page displays available assistants and submits the selected scope.

Use the authenticated Creator and recheck the selected assistants. Keep issue, list and revoke operations separate. Never put key material in a URL.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE api-keys/{key_id}` | `path key_id integer` | [`revoke_key`](../backend/creator_interface/api_keys_router.py#L123) |
| `GET api-keys/assistants` | No declared inputs | [`key_assistants`](../backend/creator_interface/api_keys_router.py#L72)<br>`_require_api_access` |
| `GET api-keys` | No declared inputs | [`list_keys`](../backend/creator_interface/api_keys_router.py#L112)<br>`_require_api_access` |
| `POST api-keys` | JSON `CreateKeyBody` | [`create_key`](../backend/creator_interface/api_keys_router.py#L79)<br>`_require_api_access` |

## Creator account activation

[`lib/services/adminService.js`](../frontend/svelte-app/src/lib/services/adminService.js) is a starting point for the client flow. The administrator can select a single account or submit multiple user IDs.

Require administrator access, check the selected IDs before a bulk action and exclude the acting administrator from suspension.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `POST admin/users/disable-bulk` | JSON user_ids array. Normalize and deduplicate positive IDs, then remove the actor.<br>The operation refuses a selection that contains only the administrator. | [`disable_users_bulk`](../backend/creator_interface/accounts/access.py#L168)<br>`bulk_user_ids` |
| `POST admin/users/enable-bulk` | JSON user_ids array. Normalize and deduplicate positive IDs. | [`enable_users_bulk`](../backend/creator_interface/accounts/access.py#L262)<br>`bulk_user_ids` |
| `PUT admin/users/{user_id}/disable` | `path user_id integer`<br>No body | [`disable_user`](../backend/creator_interface/accounts/access.py#L13) |
| `PUT admin/users/{user_id}/enable` | `path user_id integer`<br>No body | [`enable_user`](../backend/creator_interface/accounts/access.py#L96) |

## Creator accounts and roles

[`lib/services/adminService.js`](../frontend/svelte-app/src/lib/services/adminService.js) is a starting point for the client flow. The administrator chooses a user and submits the account, role, password or removal form.

Check the administrator role before processing changes. Validate user IDs and role values, preserve the primary administrator and check current resource ownership before removal.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE admin/users/{user_id}` | `path user_id string` | [`delete_user_admin`](../backend/creator_interface/accounts/users_admin.py#L463) |
| `GET admin/users/{user_id}/dependencies` | `path user_id string` | [`check_user_dependencies_admin`](../backend/creator_interface/accounts/users_admin.py#L554)<br>`check_user_dependencies` |
| `POST admin/users/create` | Form `email string`, `name string`, `password string`, `role? string = "user"`, `organization_id? integer`, `user_type? 'creator' = "creator"` | [`create_user_admin`](../backend/creator_interface/accounts/users_admin.py#L25) |
| `POST admin/users/update-password` | Form `email string`, `new_password string` | [`update_user_password_admin`](../backend/creator_interface/accounts/users_admin.py#L108) |
| `PUT admin/users/update-role-by-email` | JSON `EmailRoleUpdate` | [`update_user_role_by_email`](../backend/creator_interface/accounts/users_admin.py#L184) |
| `PUT admin/users/{user_id}/status` | `path user_id string`<br>JSON enabled must be boolean. | [`update_user_status_admin`](../backend/creator_interface/accounts/users_admin.py#L358)<br>`read_object` |
| `PUT admin/users/{user_id}/update-role` | `path user_id string`<br>JSON role must be admin or user. | [`update_user_role_admin`](../backend/creator_interface/accounts/users_admin.py#L264)<br>`positive_id`, `read_object` |

## Creator directory

[`lib/services/adminService.js`](../frontend/svelte-app/src/lib/services/adminService.js) is a starting point for the client flow. Administrators can request a user page or the older full list.

Use the current administrator role and publish only the public account settings.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/users/list` | `limit? integer >= 1 <= 100 = 10`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`search? string length <= 256 or null`<br>`role? admin / user or null`<br>`user_type? 'creator' or null`<br>`enabled? boolean or null`<br>`organization_id? integer >= 1 < 9223372036854775808 or null`<br>`auth_provider? non_lti / lti_creator or null`<br>`sort_by? name / email / created_at / organization / id = "id"`<br>`sort_order? asc / desc = "asc"` | [`paged_admin_users`](../backend/creator_interface/accounts/directory.py#L16)<br>`require_system_admin` |
| `GET users` | No declared inputs | [`list_users`](../backend/creator_interface/accounts/directory.py#L45) |

## Creator file routes

[`lib/components/assistants/components/SingleFileSelector.svelte`](../frontend/svelte-app/src/lib/components/assistants/components/SingleFileSelector.svelte) is a starting point for the client flow. The older assistant file selector lists documents, sends an upload or requests removal.

Use the current Creator identity and the personal file service to resolve files.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE files/delete/{path}` | `path path string` | [`delete_file`](../backend/creator_interface/accounts/files.py#L12) |

## Creator profile and assistant sharing

[`lib/services/assistantSharing.js`](../frontend/svelte-app/src/lib/services/assistantSharing.js) is a starting point for the client flow. The sharing panel shows the available recipients and sends the selected account IDs.

Resolve the current teacher and organization. Apply the sharing policy and Team ownership rules before changing an assistant’s recipients.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET lamb/assistant-sharing/check-permission` | No declared inputs | [`check_sharing_permission_endpoint`](../backend/creator_interface/accounts/profile_sharing.py#L180)<br>`check_sharing_permission`, `require_share_permission` |
| `GET lamb/assistant-sharing/organization-users` | No declared inputs | [`get_organization_users_endpoint`](../backend/creator_interface/accounts/profile_sharing.py#L254)<br>`check_sharing_permission` |
| `GET lamb/assistant-sharing/shared-with-me` | No declared inputs | [`get_shared_assistants`](../backend/creator_interface/accounts/profile_sharing.py#L109) |
| `GET lamb/assistant-sharing/shares/{assistant_id}` | `path assistant_id integer` | [`get_assistant_shares_endpoint`](../backend/creator_interface/accounts/profile_sharing.py#L317) |
| `GET user/current` | No declared inputs | [`get_current_user`](../backend/creator_interface/accounts/profile_sharing.py#L22) |
| `GET user/profile` | No declared inputs | [`get_own_profile`](../backend/creator_interface/accounts/profile_sharing.py#L67) |
| `PUT lamb/assistant-sharing/shares/{assistant_id}` | `path assistant_id integer`<br>JSON `UpdateSharesRequest` | [`update_assistant_shares_endpoint`](../backend/creator_interface/accounts/profile_sharing.py#L393)<br>`check_sharing_permission` |
| `PUT lamb/assistant-sharing/user-permission/{user_id}` | `path user_id integer`<br>`can_share boolean`<br>No body | [`update_user_sharing_permission_endpoint`](../backend/creator_interface/accounts/profile_sharing.py#L506) |

## Creator sign in and organization choice

[`lib/services/authService.js`](../frontend/svelte-app/src/lib/services/authService.js) is a starting point for the client flow. The user signs in or selects a linked school. The registration form submits an organization code.

Resolve the account from the verified sign-in. Check the target against the LTI launch before switching organizations. Look up the registration code in the saved school configuration.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET me` | No declared inputs | [`get_current_profile`](../backend/creator_interface/accounts/auth.py#L89) |
| `POST login` | Form `email string`, `password string` | [`login`](../backend/creator_interface/accounts/auth.py#L16)<br>`verify_user` |
| `POST lti/switch-organization` | JSON creator_user_id. Select a positive ID from the same signed LMS identity. | [`switch_lti_organization`](../backend/creator_interface/accounts/auth.py#L133)<br>`positive_id`, `read_object` |
| `POST signup` | Form `email string`, `name string`, `password string`, `secret_key string` | [`signup`](../backend/creator_interface/accounts/auth.py#L148) |

## Creator test chat

[`lib/components/ChatInterface.svelte`](../frontend/svelte-app/src/lib/components/ChatInterface.svelte) is a starting point for the client flow. Creator builds the message list, chooses streaming and sends a saved chat identifier only when continuing a chat.

Verify current access to the assistant. Bind any saved thread to this account and assistant. Check supported message and attachment formats before calling a model.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET assistant/{assistant_id}/chat/attachments` | `path assistant_id integer` | [`chat_attachment_policy`](../backend/creator_interface/learning_assistant_proxy.py#L61)<br>`verify_assistant_access_via_auth_context` |
| `GET assistant/{assistant_id}/info` | `path assistant_id integer` | [`get_assistant_info`](../backend/creator_interface/learning_assistant_proxy.py#L335)<br>`verify_assistant_access_via_auth_context` |
| `GET models` | No declared inputs | [`get_available_models`](../backend/creator_interface/learning_assistant_proxy.py#L384) |
| `POST assistant/{assistant_id}/chat/completions` | `path assistant_id integer`<br>Chat JSON. Send messages, optional chat_id, persist_chat and stream. Other model parameters follow the chat contract.<br>On builds with temporary uploads, the chat attachment policy and multipart parser also apply. | [`proxy_assistant_chat`](../backend/creator_interface/learning_assistant_proxy.py#L72)<br>`require_inspection`, `verify_assistant_access_via_auth_context` |

## Delegated support

[`lib/services/takeoverService.js`](../frontend/svelte-app/src/lib/services/takeoverService.js) is a starting point for the client flow. The browser starts or ends a support session and acknowledges notices.

Derive acting and represented accounts from the session. Preserve delegated restrictions when reading a resource or applying a change.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET takeover/current` | No declared inputs | [`current_takeover`](../backend/creator_interface/takeover_router.py#L33) |
| `GET user/takeover-notices` | No declared inputs | [`takeover_notices`](../backend/creator_interface/takeover_router.py#L52) |
| `POST admin/users/{user_id}/takeover` | `path user_id integer`<br>No body | [`start_takeover`](../backend/creator_interface/takeover_router.py#L24) |
| `POST takeover/end` | No body | [`end_takeover`](../backend/creator_interface/takeover_router.py#L44) |
| `POST user/takeover-notices/ack` | JSON `AckBody` | [`acknowledge_notices`](../backend/creator_interface/takeover_router.py#L60) |

## Descriptions of the figures

[`lib/components/admin/OrgFigureDescriptions.svelte`](../frontend/svelte-app/src/lib/components/admin/OrgFigureDescriptions.svelte) is a starting point for the client flow. The administrator chooses the provider and the model that may receive figures of the Library documents, or none.

Resolve the selected organization and verify the administrator. Accept only a known provider, try the model with a drawn picture and the organization’s own key, and save it only if it reads the picture.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/figure-descriptions` | `org? string or null` | [`get_figure_model`](../backend/creator_interface/organizations/figures.py#L28) |
| `GET admin/org-admin/settings/retrieved-images` | `org? string or null` | [`get_retrieved_images`](../backend/creator_interface/organizations/figures.py#L66) |
| `PUT admin/org-admin/settings/figure-descriptions` | `org? string or null`<br>JSON `FigureModel` | [`set_figure_model`](../backend/creator_interface/organizations/figures.py#L36) |
| `PUT admin/org-admin/settings/retrieved-images` | `org? string or null`<br>JSON `RetrievedImages` | [`set_retrieved_images`](../backend/creator_interface/organizations/figures.py#L74) |

## Embedding model

[`lib/components/admin/OrgEmbeddings.svelte`](../frontend/svelte-app/src/lib/components/admin/OrgEmbeddings.svelte) is a starting point for the client flow. The administrator chooses one of the organization’s providers and a model for its new Knowledge Bases.

Resolve the selected organization and verify the administrator. Accept only a known provider, try the model with the organization’s own key and save it only if it answers.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/embeddings` | `org? string or null` | [`get_embeddings`](../backend/creator_interface/organizations/embeddings.py#L29) |
| `PUT admin/org-admin/settings/embeddings` | `org? string or null`<br>JSON `EmbeddingChoice` | [`set_embeddings`](../backend/creator_interface/organizations/embeddings.py#L38) |

## Institutional LTI and Creator settings

[`lib/services/ltiCreatorSettings.js`](../frontend/svelte-app/src/lib/services/ltiCreatorSettings.js) is a starting point for the client flow. The administrator selects Creator launch settings, site options or an activity.

Verify the appropriate school or site role. Read the selected activity and validate editable fields before a change.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE admin/org-admin/settings/lti-creator` | `org? string or null` | [`delete_lti_creator_settings`](../backend/creator_interface/organizations/settings_lti.py#L232)<br>`verify_organization_admin_access` |
| `GET admin/lti-activities` | `org? string or null` | [`list_lti_activities`](../backend/creator_interface/organizations/settings_lti.py#L365) |
| `GET admin/lti-global-config` | No declared inputs | [`get_lti_global_config`](../backend/creator_interface/organizations/settings_lti.py#L283)<br>`require_system_admin` |
| `GET admin/org-admin/settings/lti-creator` | `org? string or null` | [`get_lti_creator_settings`](../backend/creator_interface/organizations/settings_lti.py#L15)<br>`verify_organization_admin_access` |
| `PUT admin/lti-activities/{activity_id}` | `path activity_id integer`<br>JSON with activity_name or status, or both. Status accepts active or disabled. | [`update_lti_activity`](../backend/creator_interface/organizations/settings_lti.py#L407)<br>`invalid`, `is_owner`, `read_object`, `text_fields` |
| `PUT admin/lti-global-config` | JSON with oauth_consumer_key and oauth_consumer_secret as nonblank text. | [`update_lti_global_config`](../backend/creator_interface/organizations/settings_lti.py#L327)<br>`read_object`, `require_system_admin`, `text_fields` |
| `PUT admin/org-admin/settings/lti-creator` | `org? string or null`<br>JSON `LtiCreatorKeySettings` | [`update_lti_creator_settings`](../backend/creator_interface/organizations/settings_lti.py#L96)<br>`verify_organization_admin_access` |

## Knowledge Bases

[`lib/services/knowledgeBaseService.js`](../frontend/svelte-app/src/lib/services/knowledgeBaseService.js) is a starting point for the client flow. The browser sends a name and description, a Library with the documents selected in it, a question or a passage size.

Check access to the Knowledge Base and to the Library. Require that its owner can open that Library. Take the embedding model from the organization, never from the request.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE knowledgebases/kb/{kb_id}/documents/{item_id}` | `path kb_id string`<br>`path item_id string` | [`remove_document`](../backend/creator_interface/knowledge_router.py#L261) |
| `DELETE knowledgebases/kb/{kb_id}/files/{file_id}` | `path kb_id string`<br>`path file_id string` | [`delete_file`](../backend/creator_interface/knowledge_router.py#L237)<br>`require_kb_access` |
| `DELETE knowledgebases/kb/{kb_id}/rebuild` | `path kb_id string` | [`cancel_rebuild`](../backend/creator_interface/knowledge_router.py#L294) |
| `DELETE knowledgebases/kb/{kb_id}` | `path kb_id string` | [`delete`](../backend/creator_interface/knowledge_router.py#L203)<br>`require_kb_access` |
| `GET knowledgebases/kb/{kb_id}/documents/{item_id}/passages` | `path kb_id string`<br>`path item_id string`<br>`limit? integer >= 1 <= 200 = 50`<br>`offset? integer >= 0 = 0` | [`document_passages`](../backend/creator_interface/knowledge_router.py#L271) |
| `GET knowledgebases/kb/{kb_id}` | `path kb_id string` | [`details`](../backend/creator_interface/knowledge_router.py#L154)<br>`require_kb_access` |
| `GET knowledgebases/shared` | No declared inputs | [`shared_knowledge_bases`](../backend/creator_interface/knowledge_router.py#L123) |
| `GET knowledgebases/user` | No declared inputs | [`owned_knowledge_bases`](../backend/creator_interface/knowledge_router.py#L115) |
| `PATCH knowledgebases/kb/{kb_id}` | `path kb_id string`<br>JSON `KnowledgeBaseUpdate` | [`update`](../backend/creator_interface/knowledge_router.py#L170) |
| `POST knowledgebases/kb/{kb_id}/documents` | `path kb_id string`<br>JSON `Documents` | [`add_documents`](../backend/creator_interface/knowledge_router.py#L248)<br>`require_library_access` |
| `POST knowledgebases/kb/{kb_id}/query` | `path kb_id string`<br>JSON `KnowledgeBaseQuery` | [`query`](../backend/creator_interface/knowledge_router.py#L217)<br>`require_kb_access` |
| `POST knowledgebases/kb/{kb_id}/rebuild` | `path kb_id string`<br>JSON `Rebuild` | [`rebuild`](../backend/creator_interface/knowledge_router.py#L279) |
| `POST knowledgebases` | JSON `NewKnowledgeBase` | [`create`](../backend/creator_interface/knowledge_router.py#L132) |
| `PUT knowledgebases/kb/{kb_id}/share` | `path kb_id string`<br>JSON `creator_interface__knowledge_router__Sharing` | [`share`](../backend/creator_interface/knowledge_router.py#L184)<br>`require_kb_access` |

## Knowledge base configuration

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The form submits a connection check, settings or embedding choices.

Verify the selected school and use the existing server configuration checks. Keep deployment and school settings separate.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/kb/embeddings-config` | `org? string or null` | [`get_kb_embeddings_config`](../backend/creator_interface/organizations/settings_kb.py#L435)<br>`verify_organization_admin_access` |
| `GET admin/org-admin/settings/kb` | `org? string or null` | [`get_kb_settings`](../backend/creator_interface/organizations/settings_kb.py#L19)<br>`verify_organization_admin_access` |
| `POST admin/org-admin/settings/kb/test` | `org? string or null`<br>JSON `KBTestRequest` | [`test_kb_connection`](../backend/creator_interface/organizations/settings_kb.py#L78)<br>`verify_organization_admin_access` |
| `PUT admin/org-admin/settings/kb/embeddings-config` | `org? string or null`<br>JSON `KbEmbeddingsConfigUpdate` | [`update_kb_embeddings_config`](../backend/creator_interface/organizations/settings_kb.py#L511)<br>`verify_organization_admin_access` |
| `PUT admin/org-admin/settings/kb` | `org? string or null`<br>JSON `OrgAdminKBSettings` | [`update_kb_settings`](../backend/creator_interface/organizations/settings_kb.py#L261)<br>`verify_organization_admin_access` |

## LEGATUS Moodle and LLM Access settings

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The administrator selects automation, course connections or model access settings.

Use the current administrator and school. Apply the appropriate limits and reserve proxy configuration for the site administrator.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/aac` | `org? string or null` | [`get_agent_settings`](../backend/creator_interface/organizations/agent.py#L12) |
| `GET admin/org-admin/settings/moodle` | `org? string or null` | [`get_moodle_settings`](../backend/creator_interface/organizations/agent.py#L74)<br>`from_config` |
| `GET admin/org-admin/settings/token-dealer` | `org? string or null` | [`get_token_dealer_settings`](../backend/creator_interface/organizations/agent.py#L154) |
| `GET admin/org-admin/token-dealer/usage` | `org? string or null` | [`get_token_dealer_usage`](../backend/creator_interface/organizations/agent.py#L200) |
| `PUT admin/org-admin/settings/aac` | `org? string or null`<br>JSON `object`<br>The agent preferences validator checks provider, model, language_fallbacks, utility_provider and utility_model against the configured choices. | [`update_agent_settings`](../backend/creator_interface/organizations/agent.py#L45)<br>`validate_settings` |
| `PUT admin/org-admin/settings/moodle` | `org? string or null`<br>JSON Moodle settings. Follow SettingsBody including strict flags, mode, base_url and write_groups.<br>The server validates the complete settings model, including the write groups. | [`update_moodle_settings`](../backend/creator_interface/organizations/agent.py#L87)<br>`from_config`, `model_validate` |
| `PUT admin/org-admin/settings/token-dealer` | `org? string or null`<br>JSON settings. Policy keys are enabled, policy, teacher_allowance_tokens, teacher_allowances, models, slot_minutes and timezone. Site settings add proxy_url, public_url and proxy_admin_key. | [`update_token_dealer_settings`](../backend/creator_interface/organizations/agent.py#L161)<br>`apply_update` |

## LEGATUS conversations

[`lib/services/aacService.js`](../frontend/svelte-app/src/lib/services/aacService.js) is a starting point for the client flow. Creator supplies the interface language, optional starting context and the exact approval action. Streaming also carries the active browser channel.

Validate the selected skill, language and context, then check session ownership. Check decisions against the still-pending action. Acknowledge only matching browser actions.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE aac/sessions/{session_id}` | `path session_id string` | [`delete_session`](../backend/lamb/aac/router.py#L316) |
| `GET aac/policy` | `language? string = "en"` | [`get_agent_policy`](../backend/lamb/aac/router.py#L233) |
| `GET aac/results/{result_id}` | `path result_id string`<br>`path? string = ""`<br>`offset? integer = 0` | [`read_tool_result`](../backend/lamb/aac/router.py#L257) |
| `GET aac/sessions/{session_id}` | `path session_id string`<br>`diagnostics? boolean = false` | [`get_session`](../backend/lamb/aac/router.py#L279) |
| `GET aac/sessions` | No declared inputs | [`list_sessions`](../backend/lamb/aac/router.py#L272) |
| `GET aac/skills` | No declared inputs | [`get_available_skills`](../backend/lamb/aac/router.py#L246) |
| `POST aac/files` | Multipart `file string binary`<br>Check the selected conversation or workspace and the upload policy. A file reference is distinct from a request to import it. | [`attach_file`](../backend/lamb/aac/router.py#L51) |
| `POST aac/sessions/{session_id}/frontend/{action_id}/claim` | `path session_id string`<br>`path action_id string`<br>JSON channel matching the pending frontend action. | [`frontend_claim`](../backend/lamb/aac/router.py#L372)<br>`read_object` |
| `POST aac/sessions/{session_id}/frontend/{action_id}` | `path session_id string`<br>`path action_id string`<br>JSON channel and status. Status must be opened, current, blocked or failed. Optional reason, route, resource, id and tab are bounded. | [`frontend_ack`](../backend/lamb/aac/router.py#L382)<br>`read_object`, `text_fields` |
| `POST aac/sessions/{session_id}/message/stream` | `path session_id string`<br>Streaming uses the same message and approval fields with an optional frontend_channel. | [`send_message_stream`](../backend/lamb/aac/router.py#L403)<br>`_read_user_message` |
| `POST aac/sessions/{session_id}/message` | `path session_id string`<br>JSON with a nonempty message. Optional ui_language and approval with action_id and decision (approve, reject or edit). | [`send_message`](../backend/lamb/aac/router.py#L396)<br>`_read_user_message` |
| `POST aac/sessions` | Optional JSON. assistant_id, skill, context, ui_language, learning_scenario_id, chart_id and moodle_onboarding control startup. | [`create_session`](../backend/lamb/aac/router.py#L74)<br>`_validate_skill_selection`, `invalid`, `normalize_context`, `read_object`, `validate_ui_language` |
| `PUT aac/sessions/{session_id}/title` | `path session_id string`<br>JSON with a nonblank title. At most 200 characters are kept. | [`rename_session`](../backend/lamb/aac/router.py#L328)<br>`invalid`, `read_object`, `text_fields` |

## LEGATUS documents and notebook

[`lib/services/aacService.js`](../frontend/svelte-app/src/lib/services/aacService.js) is a starting point for the client flow. The workspace uses the current session to list sources, open a document and write notes.

Resolve references inside the user's workspace and check the session. Keep stored contents and a source reference distinct.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET aac/sessions/{session_id}/documents/{read_id}` | `path session_id string`<br>`path read_id string`<br>`offset? integer = 0`<br>`find? string or null` | [`read_document`](../backend/lamb/aac/workspace_router.py#L107)<br>`validate_documents` |
| `GET aac/sessions/{session_id}/notebook/read` | `path session_id string`<br>`name string`<br>`offset? integer = 0` | [`read_note`](../backend/lamb/aac/workspace_router.py#L134)<br>`validate_documents` |
| `GET aac/sessions/{session_id}/notebook` | `path session_id string` | [`list_notes`](../backend/lamb/aac/workspace_router.py#L123)<br>`validate_documents` |
| `POST aac/sessions/{session_id}/documents/open` | `path session_id string`<br>JSON `OpenRequest` | [`open_document`](../backend/lamb/aac/workspace_router.py#L93) |
| `POST aac/sessions/{session_id}/documents/sources` | `path session_id string`<br>JSON `SourceRequest` | [`sources`](../backend/lamb/aac/workspace_router.py#L64) |
| `POST aac/sessions/{session_id}/notebook` | `path session_id string`<br>JSON `NoteRequest` | [`write_note`](../backend/lamb/aac/workspace_router.py#L145)<br>`validate_documents` |

## LEGATUS execution and recovery

[`lib/services/aacService.js`](../frontend/svelte-app/src/lib/services/aacService.js) is a starting point for the client flow. The conversation controls send the chosen mode and identify a specific recorded change for restoration.

Check session ownership and the current action under its lock. Preserve approval and revision checks before making or restoring changes.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET aac/assistants/{assistant_id}/snapshot` | `path assistant_id integer` | [`assistant_snapshot`](../backend/lamb/aac/execution_router.py#L117)<br>`require_assistant_access` |
| `GET aac/sessions/{session_id}/changes` | `path session_id string` | [`read_changes`](../backend/lamb/aac/execution_router.py#L78)<br>`require_assistant_access`, `require_kb_access` |
| `GET aac/sessions/{session_id}/reports/{report_id}` | `path session_id string`<br>`path report_id string` | [`read_report`](../backend/lamb/aac/execution_router.py#L63)<br>`require_assistant_access` |
| `POST aac/assistants/{assistant_id}/restore` | `path assistant_id integer`<br>JSON containing exactly session_id and change_id. | [`restore_assistant`](../backend/lamb/aac/execution_router.py#L127)<br>`check_binding`, `check_connector`, `read_object`, `require_assistant_access`, `validate_file_binding` |
| `PUT aac/sessions/{session_id}/execution` | `path session_id string`<br>JSON with mode (auto or guided) or boolean new_task. Additional keys are refused. | [`set_execution`](../backend/lamb/aac/execution_router.py#L36)<br>`read_object` |

## LEGATUS fresh conversation

[`lib/services/aacService.js`](../frontend/svelte-app/src/lib/services/aacService.js) is a starting point for the client flow. After a size refusal, Creator requests a preview and displays the current selections, omissions, pending-action notice and saved references. Explicit confirmation submits only the returned revision.

Require the same organization and owner under a turn lock. Rebuild the preview and recheck access on confirmation. Reject stale or additional fields. Preserve approvals in the original conversation. Insert one idle session per reviewed revision, with no tool execution.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET aac/sessions/{session_id}/continuation` | `path session_id string` | [`preview_continuation`](../backend/lamb/aac/continuation.py#L187) |
| `POST aac/sessions/{session_id}/continuation` | `path session_id string`<br>JSON `ConfirmContinuation` | [`confirm_continuation`](../backend/lamb/aac/continuation.py#L200) |

## LTI onboarding and Creator codes

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The admin pages select LMS registrations, edit onboarding text and manage Creator codes.

Validate each selected registration and the target organization. Do not remove the current LMS through a lockout change. Keep codes scoped to their installation and organization.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/lti-access` | No declared inputs | [`get_lms_whitelist`](../backend/creator_interface/lti_onboarding_router.py#L29)<br>`require_system_admin` |
| `GET admin/org-admin/settings/creator-codes` | `org? string or null` | [`list_creator_codes`](../backend/creator_interface/lti_onboarding_router.py#L116) |
| `GET admin/org-admin/settings/lti-access` | `org? string or null` | [`get_organization_lock`](../backend/creator_interface/lti_onboarding_router.py#L61) |
| `POST admin/org-admin/settings/creator-codes` | `org? string or null`<br>JSON `NewCreatorCode` | [`create_creator_code`](../backend/creator_interface/lti_onboarding_router.py#L130) |
| `PUT admin/lti-access` | JSON `LmsWhitelist` | [`set_lms_whitelist`](../backend/creator_interface/lti_onboarding_router.py#L35)<br>`require_system_admin`, `validate_global` |
| `PUT admin/org-admin/settings/creator-codes/page-text` | `org? string or null`<br>JSON `OnboardingPageText` | [`update_onboarding_page_text`](../backend/creator_interface/lti_onboarding_router.py#L141) |
| `PUT admin/org-admin/settings/creator-codes/{code_id}` | `path code_id integer`<br>`org? string or null`<br>JSON `CreatorCodeState` | [`update_creator_code`](../backend/creator_interface/lti_onboarding_router.py#L152) |
| `PUT admin/org-admin/settings/lti-access` | `org? string or null`<br>JSON `OrganizationLock` | [`set_organization_lock`](../backend/creator_interface/lti_onboarding_router.py#L68)<br>`validate_instances` |

## Learning activities

[`routes/activities/+page.svelte`](../frontend/svelte-app/src/routes/activities/+page.svelte) is a starting point for the client flow. The activities list opens a selected activity for the signed-in user.

Resolve the activity and current teaching relationship. Opening an activity does not grant ownership of the assistant.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET activities` | No declared inputs | [`list_activities`](../backend/creator_interface/activities_router.py#L12) |

## Learning scenarios

[`lib/services/learningScenarios.js`](../frontend/svelte-app/src/lib/services/learningScenarios.js) is a starting point for the client flow. The scenario editor chooses a scenario, prepares structured data, changes defaults and can duplicate an existing entry.

Resolve the scenario owner, visibility and revision. Keep a default selection separate from a scenario update and bind a session choice to its current user.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE aac/learning-scenarios/{key}` | `path key string`<br>`revision integer` | [`remove`](../backend/lamb/aac/scenario_router.py#L43) |
| `GET aac/learning-scenarios/{key}` | `path key string` | [`get`](../backend/lamb/aac/scenario_router.py#L35) |
| `GET aac/learning-scenarios` | No declared inputs | [`list_scenarios`](../backend/lamb/aac/scenario_router.py#L23) |
| `GET aac/sessions/{session_id}/learning-scenario` | `path session_id string` | [`selected`](../backend/lamb/aac/scenario_router.py#L53) |
| `POST aac/learning-scenarios/{key}/duplicate` | `path key string`<br>JSON `Create` | [`duplicate`](../backend/lamb/aac/scenario_router.py#L47) |
| `POST aac/learning-scenarios` | JSON `Create` | [`create`](../backend/lamb/aac/scenario_router.py#L27) |
| `PUT aac/learning-scenarios/default` | JSON `Selection` | [`default`](../backend/lamb/aac/scenario_router.py#L31) |
| `PUT aac/learning-scenarios/{key}` | `path key string`<br>JSON `Update` | [`update`](../backend/lamb/aac/scenario_router.py#L39) |
| `PUT aac/sessions/{session_id}/learning-scenario` | `path session_id string`<br>JSON `Selection` | [`select`](../backend/lamb/aac/scenario_router.py#L67) |

## Libraries

[`lib/services/libraryService.js`](../frontend/svelte-app/src/lib/services/libraryService.js) is a starting point for the client flow. Library clients submit a chosen source, library ID and plugin-specific settings. Import can use files, URLs or named media.

Check library access, allowed import types and the item-to-library association. Keep remote validation errors visible and preserve the original source on a failed import.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE libraries/{library_id}/items/{item_id}` | `path library_id string`<br>`path item_id string` | [`delete_item`](../backend/creator_interface/library_router.py#L649)<br>`require_library_access` |
| `DELETE libraries/{library_id}` | `path library_id string` | [`delete_library`](../backend/creator_interface/library_router.py#L346)<br>`require_library_access` |
| `GET libraries/cleanup/{receipt}` | `path receipt integer <= 9223372036854775807 > 0` | [`cleanup_status`](../backend/creator_interface/library_router.py#L307) |
| `GET libraries/plugins` | No declared inputs | [`list_plugins`](../backend/creator_interface/library_router.py#L117) |
| `GET libraries/{library_id}/export` | `path library_id string` | [`export_library`](../backend/creator_interface/library_router.py#L695)<br>`require_library_access` |
| `GET libraries/{library_id}/import-config` | `path library_id string` | [`get_import_config`](../backend/creator_interface/library_router.py#L667)<br>`require_library_access` |
| `GET libraries/{library_id}/items/{item_id}/figures` | `path library_id string`<br>`path item_id string` | [`list_figures`](../backend/creator_interface/library_router.py#L605)<br>`require_library_access` |
| `GET libraries/{library_id}/items/{item_id}/status` | `path library_id string`<br>`path item_id string` | [`get_item_status`](../backend/creator_interface/library_router.py#L587)<br>`require_library_access` |
| `GET libraries/{library_id}/items/{item_id}` | `path library_id string`<br>`path item_id string` | [`get_item`](../backend/creator_interface/library_router.py#L568)<br>`require_library_access` |
| `GET libraries/{library_id}/items` | `path library_id string`<br>`limit? integer >= 1 <= 100 = 20`<br>`offset? integer >= 0 = 0`<br>`status? string or null` | [`list_items`](../backend/creator_interface/library_router.py#L552)<br>`require_library_access` |
| `GET libraries/{library_id}/uses` | `path library_id string`<br>`item_id? string length <= 64 or null` | [`library_uses`](../backend/creator_interface/library_router.py#L325)<br>`require_library_access` |
| `GET libraries/{library_id}` | `path library_id string` | [`get_library`](../backend/creator_interface/library_router.py#L213)<br>`require_library_access` |
| `GET libraries` | No declared inputs | [`list_libraries`](../backend/creator_interface/library_router.py#L199) |
| `POST libraries/import` | Multipart `file string binary` | [`import_library`](../backend/creator_interface/library_router.py#L125) |
| `POST libraries/{library_id}/import-url` | `path library_id string`<br>JSON `URLImportRequest` | [`import_url`](../backend/creator_interface/library_router.py#L463)<br>`require_library_access` |
| `POST libraries/{library_id}/import-youtube` | `path library_id string`<br>JSON `YouTubeImportRequest` | [`import_youtube`](../backend/creator_interface/library_router.py#L505)<br>`require_library_access` |
| `POST libraries/{library_id}/items/{item_id}/figures/{name}/description` | `path library_id string`<br>`path item_id string`<br>`path name string`<br>Optional JSON `Recipient or null` | [`describe_figure`](../backend/creator_interface/library_router.py#L612)<br>`require_library_access` |
| `POST libraries/{library_id}/items/{item_id}/summary` | `path library_id string`<br>`path item_id string`<br>Optional JSON `Recipient or null` | [`summarize`](../backend/creator_interface/library_router.py#L636)<br>`require_library_access` |
| `POST libraries/{library_id}/upload` | `path library_id string`<br>Multipart `file string binary`, `plugin_name? string`, `title? string`, `source_url? string length <= 2048 matches ^https?://\S+$ or null` | [`upload_file`](../backend/creator_interface/library_router.py#L393)<br>`require_library_access` |
| `POST libraries` | JSON `LibraryCreate` | [`create_library`](../backend/creator_interface/library_router.py#L153) |
| `PUT libraries/{library_id}/import-config` | `path library_id string`<br>JSON `object`<br>Plugin-dependent settings. Validate access locally and let the library service validate plugin-specific values. | [`update_import_config`](../backend/creator_interface/library_router.py#L677)<br>`require_library_access` |
| `PUT libraries/{library_id}/items/{item_id}` | `path library_id string`<br>`path item_id string`<br>JSON `ItemCorrection` | [`correct_item`](../backend/creator_interface/library_router.py#L625)<br>`require_library_access` |
| `PUT libraries/{library_id}/share` | `path library_id string`<br>JSON `LibraryShareToggle` | [`toggle_sharing`](../backend/creator_interface/library_router.py#L373)<br>`require_library_access` |
| `PUT libraries/{library_id}` | `path library_id string`<br>JSON `LibraryUpdate` | [`update_library`](../backend/creator_interface/library_router.py#L237)<br>`require_library_access` |

## Model selection and providers

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The administrator submits provider settings, selected models and school defaults.

Resolve the destination school and verify the administrator. Distinguish an omitted model list from an empty list. Apply the selections before checking the school’s default and fast model.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/api` | `org? string or null` | [`get_api_settings`](../backend/creator_interface/organizations/settings_api.py#L13)<br>`check_organization_api_status`, `verify_organization_admin_access` |
| `PUT admin/org-admin/settings/api` | `org? string or null`<br>JSON `OrgAdminApiSettings` | [`update_api_settings`](../backend/creator_interface/organizations/settings_api.py#L189)<br>`verify_organization_admin_access` |

## Moodle

[`lib/services/moodleService.js`](../frontend/svelte-app/src/lib/services/moodleService.js) is a starting point for the client flow. Creator sends the chosen site, connection proof, task or document command. Changes use the review returned for that user and session.

Validate configuration and current Moodle identity. Use the command's own argument and approval rules. Enforce file limits, check current course access and match a review to the exact action.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE moodle/charts/{chart_id}` | `path chart_id string` | [`remove_chart`](../backend/lamb/moodle/router.py#L349) |
| `DELETE moodle/connection` | No declared inputs | [`disconnect`](../backend/lamb/moodle/router.py#L131) |
| `GET moodle/charts/{chart_id}/image.svg` | `path chart_id string` | [`chart_image`](../backend/lamb/moodle/router.py#L364) |
| `GET moodle/charts/{chart_id}` | `path chart_id string` | [`chart_snapshot`](../backend/lamb/moodle/router.py#L335) |
| `GET moodle/charts` | `offset? integer = 0` | [`chart_listing`](../backend/lamb/moodle/router.py#L320) |
| `GET moodle/connection/summary` | No declared inputs | [`connection_overview`](../backend/lamb/moodle/router.py#L102) |
| `GET moodle/connection` | No declared inputs | [`connection_status`](../backend/lamb/moodle/router.py#L86) |
| `GET moodle/results/{result_id}` | `path result_id string` | [`task_result`](../backend/lamb/moodle/router.py#L225) |
| `POST moodle/batches/{batch_id}/stop` | `path batch_id string`<br>No body | [`stop_import`](../backend/lamb/moodle/router.py#L243) |
| `POST moodle/connection/qr-command` | `platform? string = "macos"`<br>Raw QR image, 5 MiB limit. Decode for the requested platform without connecting. | [`prepare_qr_command`](../backend/lamb/moodle/router.py#L175)<br>`require_connection_url` |
| `POST moodle/connection/qr-image` | Raw QR image. Reject input larger than 5 MiB. Check the passport before connecting. | [`connect_qr_image`](../backend/lamb/moodle/router.py#L153)<br>`require_connection_url` |
| `POST moodle/connection` | JSON `ConnectBody` | [`connect`](../backend/lamb/moodle/router.py#L114) |
| `POST moodle/documents/commands` | JSON `DocumentCommandBody` | [`document_command`](../backend/lamb/moodle/router.py#L266) |
| `POST moodle/documents/sessions` | No body | [`start_document_session`](../backend/lamb/moodle/router.py#L252) |
| `POST moodle/tasks` | JSON `TaskBody` | [`run_task`](../backend/lamb/moodle/router.py#L201) |
| `PUT moodle/approval-preferences` | JSON `ApprovalPreferencesBody` | [`approval_preferences`](../backend/lamb/moodle/router.py#L53) |
| `PUT moodle/settings` | JSON `SettingsBody` | [`configure`](../backend/lamb/moodle/router.py#L140) |

## Move from the old KB Server

[`lib/services/legacyMove.js`](../frontend/svelte-app/src/lib/services/legacyMove.js) is a starting point for the client flow. The browser sends only the ID of the assistant or of the Knowledge Base, and whether the teacher accepts to continue without the files that failed.

Only the owner of the assistant moves it, and only the owner of a Knowledge Base copies its files. Read the old source from the saved assistant, never from the request. Check again that each new Knowledge Base is ready and open to the owner before switching.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET assistant/{assistant_id}/move` | `path assistant_id integer` | [`assistant_move`](../backend/creator_interface/legacy_move_router.py#L319) |
| `GET knowledgebases/kb/{kb_id}/move` | `path kb_id string` | [`base_move`](../backend/creator_interface/legacy_move_router.py#L210) |
| `POST assistant/{assistant_id}/move/back` | `path assistant_id integer`<br>No body | [`back`](../backend/creator_interface/legacy_move_router.py#L366) |
| `POST assistant/{assistant_id}/move/prepare` | `path assistant_id integer`<br>No body | [`prepare`](../backend/creator_interface/legacy_move_router.py#L325) |
| `POST assistant/{assistant_id}/move/switch` | `path assistant_id integer`<br>JSON `Switch` | [`switch`](../backend/creator_interface/legacy_move_router.py#L344) |
| `POST knowledgebases/kb/{kb_id}/move` | `path kb_id string`<br>No body | [`move_base`](../backend/creator_interface/legacy_move_router.py#L216) |

## Notepads

[`lib/notepads/service.ts`](../frontend/svelte-app/src/lib/notepads/service.ts) is a starting point for the client flow. The editor submits all pages in order. It sends the saved revision on replacement, sharing and deletion. Keep a draft on conflict and read the new revision before another edit.

Check the active Creator workspace, organization and owner or reading grant. Reject ambiguous page titles and enforce the page, token and document limits. A stale revision must fail without a write. Only a Team owner may change Team sharing. Enabling sharing also requires current organization and Creator permission.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE notepads/{notepad_id}` | `path notepad_id string matches ^[a-f0-9]{32}$`<br>`revision integer >= 1` | [`delete_notepad`](../backend/creator_interface/notepads_router.py#L94) |
| `GET notepads/{notepad_id}` | `path notepad_id string matches ^[a-f0-9]{32}$` | [`get_notepad`](../backend/creator_interface/notepads_router.py#L69) |
| `GET notepads` | `search? string length <= 120 = ""`<br>`page? integer >= 1 <= 2147483647 = 1`<br>`per_page? integer >= 1 <= 100 = 20` | [`list_notepads`](../backend/creator_interface/notepads_router.py#L54) |
| `POST notepads` | JSON `Document` | [`create_notepad`](../backend/creator_interface/notepads_router.py#L61) |
| `PUT notepads/{notepad_id}/sharing` | `path notepad_id string matches ^[a-f0-9]{32}$`<br>JSON `creator_interface__notepads_router__Sharing` | [`share_notepad`](../backend/creator_interface/notepads_router.py#L80) |
| `PUT notepads/{notepad_id}` | `path notepad_id string matches ^[a-f0-9]{32}$`<br>JSON `Edit` | [`edit_notepad`](../backend/creator_interface/notepads_router.py#L75) |

## Organization assistant list and defaults

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The administrator lists assistants and edits authoring defaults.

Check the administrator’s organization and validate the proposed defaults.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/assistants` | `org? string or null`<br>`all_organizations? boolean = false` | [`list_organization_assistants`](../backend/creator_interface/organizations/assistants_access.py#L18) |
| `GET admin/organizations/{slug}/assistant-defaults` | `path slug string` | [`get_organization_assistant_defaults`](../backend/creator_interface/organizations/assistants_access.py#L63)<br>`require_defaults_admin` |
| `PUT admin/organizations/{slug}/assistant-defaults` | `path slug string`<br>JSON assistant defaults. Known textual settings and the rag_placeholders list are checked. Extension keys survive. | [`update_organization_assistant_defaults`](../backend/creator_interface/organizations/assistants_access.py#L103)<br>`read_defaults`, `require_defaults_admin` |

## Organization configuration and export

[`routes/admin/+page.svelte`](../frontend/svelte-app/src/routes/admin/+page.svelte) is a starting point for the client flow. The administrator can open the saved configuration, export or usage totals.

Check the site role and requested organization. Use the public view for configuration and explicit portable fields for export.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/organizations/{slug}/config` | `path slug string` | [`get_organization_config`](../backend/creator_interface/organizations/configuration.py#L14)<br>`sanitize_org_config`, `verify_admin_access` |
| `GET admin/organizations/{slug}/export` | `path slug string` | [`export_organization`](../backend/creator_interface/organizations/configuration.py#L238)<br>`verify_admin_access` |
| `GET admin/organizations/{slug}/usage` | `path slug string` | [`get_organization_usage`](../backend/creator_interface/organizations/configuration.py#L162)<br>`verify_admin_access` |
| `POST admin/organizations/system/sync` | No body | [`sync_system_organization`](../backend/creator_interface/organizations/configuration.py#L313)<br>`sanitize_organization`, `verify_admin_access` |
| `PUT admin/organizations/{slug}/config` | `path slug string`<br>JSON `object`<br>Site-level full organization configuration. This operation replaces the document. Use the narrower settings routes to change one section. | [`update_organization_config`](../backend/creator_interface/organizations/configuration.py#L81)<br>`sanitize_org_config`, `verify_admin_access` |

## Organization directory

[`routes/admin/+page.svelte`](../frontend/svelte-app/src/routes/admin/+page.svelte) is a starting point for the client flow. The site administrator selects an organization or submits creation and membership forms.

Apply the site role required by the operation. Validate the selected organization and return only the documented configuration fields.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE admin/organizations/{slug}` | `path slug string` | [`delete_organization`](../backend/creator_interface/organizations/orgs.py#L584)<br>`verify_admin_access` |
| `GET admin/organizations/list` | No declared inputs | [`list_organizations_for_users`](../backend/creator_interface/organizations/orgs.py#L21)<br>`verify_admin_access` |
| `GET admin/organizations/{slug}` | `path slug string` | [`get_organization`](../backend/creator_interface/organizations/orgs.py#L430)<br>`sanitize_organization`, `verify_admin_access` |
| `GET admin/organizations` | `status? string or null` | [`list_organizations`](../backend/creator_interface/organizations/orgs.py#L63)<br>`sanitize_organizations_list`, `verify_admin_access` |
| `POST admin/organizations/enhanced` | JSON `OrganizationCreateEnhanced` | [`create_organization_enhanced`](../backend/creator_interface/organizations/orgs.py#L221)<br>`sanitize_org_config`, `validate_signup_key_format`, `validate_signup_key_uniqueness`, `verify_admin_access` |
| `POST admin/organizations` | JSON `OrganizationCreate` | [`create_organization`](../backend/creator_interface/organizations/orgs.py#L129)<br>`sanitize_organization`, `verify_admin_access` |
| `PUT admin/organizations/{slug}/members/{user_id}/role` | `path slug string`<br>`path user_id integer`<br>JSON `UpdateMemberRole` | [`update_member_role`](../backend/creator_interface/organizations/orgs.py#L333)<br>`verify_admin_access` |
| `PUT admin/organizations/{slug}` | `path slug string`<br>JSON `OrganizationUpdate` | [`update_organization`](../backend/creator_interface/organizations/orgs.py#L496)<br>`sanitize_organization`, `verify_admin_access` |

## Organization media and library choices

[`lib/services/mediaService.js`](../frontend/svelte-app/src/lib/services/mediaService.js) is a starting point for the client flow. The forms submit attachment policies and list the available Library plugins.

Apply school and installation rules in their respective scopes. Check the school for a change to an individual account.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/library-plugins` | `org? string or null` | [`get_library_plugins`](../backend/creator_interface/organizations/media.py#L30) |
| `GET admin/org-admin/settings/media` | `org? string or null` | [`get_media_settings`](../backend/creator_interface/organizations/media.py#L41) |
| `PUT admin/org-admin/settings/media/site` | JSON `SiteMediaSettings` | [`update_site_media_settings`](../backend/creator_interface/organizations/media.py#L74)<br>`normalize_list` |
| `PUT admin/org-admin/settings/media` | `org? string or null`<br>JSON `OrgMediaSettings` | [`update_media_settings`](../backend/creator_interface/organizations/media.py#L50)<br>`normalize_list` |

## Organization members

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. Administrators select one or several accounts in the current school.

Check membership and privileges for the current school before applying the requested action. Preserve the checks for protected accounts.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE admin/org-admin/users/{user_id}` | `path user_id integer`<br>`org? string or null` | [`delete_organization_user`](../backend/creator_interface/organizations/users.py#L276)<br>`verify_organization_admin_access` |
| `GET admin/org-admin/users` | `org? string or null` | [`list_organization_users`](../backend/creator_interface/organizations/users.py#L16)<br>`verify_organization_admin_access` |
| `POST admin/org-admin/users/disable-bulk` | `org? string or null`<br>JSON `BulkUserActionRequest` | [`org_admin_bulk_disable_users`](../backend/creator_interface/organizations/users.py#L450)<br>`verify_organization_admin_access` |
| `POST admin/org-admin/users/enable-bulk` | `org? string or null`<br>JSON `BulkUserActionRequest` | [`org_admin_bulk_enable_users`](../backend/creator_interface/organizations/users.py#L348)<br>`verify_organization_admin_access` |
| `POST admin/org-admin/users/{user_id}/password` | `path user_id integer`<br>`org? string or null`<br>JSON `OrgAdminPasswordChange` | [`change_user_password`](../backend/creator_interface/organizations/users.py#L217)<br>`verify_organization_admin_access` |
| `POST admin/org-admin/users` | `org? string or null`<br>JSON `OrgAdminUserCreate` | [`create_organization_user`](../backend/creator_interface/organizations/users.py#L81)<br>`verify_organization_admin_access` |
| `PUT admin/org-admin/users/{user_id}` | `path user_id integer`<br>`org? string or null`<br>JSON `OrgAdminUserUpdate` | [`update_organization_user`](../backend/creator_interface/organizations/users.py#L154)<br>`verify_organization_admin_access` |

## Organization migration

[`lib/services/adminService.js`](../frontend/svelte-app/src/lib/services/adminService.js) is a starting point for the client flow. The administrator selects an existing source and destination organization.

Check the proposed organization migration again before applying the approved changes.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `POST admin/organizations/{slug}/migrate` | `path slug string`<br>JSON `MigrationRequest` | [`migrate_organization`](../backend/creator_interface/organizations/moves.py#L100)<br>`validate_migration`, `verify_admin_access` |
| `POST admin/organizations/{slug}/migration/validate` | `path slug string`<br>JSON `MigrationValidateRequest` | [`validate_organization_migration`](../backend/creator_interface/organizations/moves.py#L12)<br>`validate_migration`, `verify_admin_access` |

## Organization sign up and API access

[`routes/org-admin/+page.svelte`](../frontend/svelte-app/src/routes/org-admin/+page.svelte) is a starting point for the client flow. The administrator chooses whether the school supports sign up or API access.

Use the verified organization and apply just the submitted configuration group.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/api-access` | `org? string or null` | [`get_api_access_settings`](../backend/creator_interface/organizations/settings_misc.py#L123)<br>`verify_organization_admin_access` |
| `GET admin/org-admin/settings/signup` | `org? string or null` | [`get_signup_settings`](../backend/creator_interface/organizations/settings_misc.py#L12)<br>`verify_organization_admin_access` |
| `PUT admin/org-admin/settings/api-access` | `org? string or null`<br>JSON `OrgAdminApiAccessSettings` | [`update_api_access_settings`](../backend/creator_interface/organizations/settings_misc.py#L143)<br>`verify_organization_admin_access` |
| `PUT admin/org-admin/settings/signup` | `org? string or null`<br>JSON `OrgAdminSignupSettings` | [`update_signup_settings`](../backend/creator_interface/organizations/settings_misc.py#L50)<br>`validate_signup_key_format`, `validate_signup_key_uniqueness`, `verify_organization_admin_access` |

## Personal files

[`lib/services/personalFiles.ts`](../frontend/svelte-app/src/lib/services/personalFiles.ts) is a starting point for the client flow. The personal file view requests a listing or a particular file.

Check the authenticated owner, available root and file handle. Serve only the selected account's files.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET files/content/{path}` | `path path string`<br>`preview? boolean = false`<br>`version? string or null` | [`content`](../backend/creator_interface/personal_files_router.py#L19) |
| `GET files/manage` | No declared inputs | [`list_personal_files`](../backend/creator_interface/personal_files_router.py#L13) |

## Private storage

Storage maintenance is available to API clients. No dedicated page was identified in the Creator web client.

Resolve owner, organization and handle, then check current use before cleanup. Keep protected or busy items and report a conflict.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE private-storage/reviews/{review_id}` | `path review_id string`<br>`organization_id? integer > 0 or null`<br>`owner_id? integer > 0 or null` | [`discard_review`](../backend/lamb/storage_router.py#L47) |
| `GET private-storage` | `organization_id? integer > 0 or null`<br>`owner_id? integer > 0 or null` | [`inspect_storage`](../backend/lamb/storage_router.py#L37) |
| `POST private-storage/cleanup` | `organization_id? integer > 0 or null`<br>`owner_id? integer > 0 or null`<br>No body | [`cleanup_storage`](../backend/lamb/storage_router.py#L42) |
| `POST private-storage/imports/{import_id}/purge-originals` | `path import_id string`<br>`organization_id? integer > 0 or null`<br>`owner_id? integer > 0 or null`<br>JSON `PurgeOriginalsBody` | [`purge_originals`](../backend/lamb/storage_router.py#L57) |

## Prompt templates

[`lib/services/templateService.js`](../frontend/svelte-app/src/lib/services/templateService.js) is a starting point for the client flow. The template service submits form data for the current template and distinguishes personal and shared material.

Check the owner or shared visibility for every operation. Validate a changed template under the chosen assistant's processor rules when applying it.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE prompt-templates/{template_id}` | `path template_id integer` | [`delete_template`](../backend/creator_interface/prompt_templates_router.py#L311) |
| `GET prompt-templates/list` | `limit? integer >= 1 <= 1000 = 50`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`search? string length <= 256 or null`<br>`is_shared? boolean or null`<br>`sort_by? name / created_at / updated_at = "updated_at"`<br>`sort_order? asc / desc = "desc"`<br>`page_info? boolean = false` | [`list_user_templates`](../backend/creator_interface/prompt_templates_router.py#L135) |
| `GET prompt-templates/shared` | `limit? integer >= 1 <= 1000 = 50`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`search? string length <= 256 or null`<br>`is_shared? boolean or null`<br>`sort_by? name / created_at / updated_at = "updated_at"`<br>`sort_order? asc / desc = "desc"`<br>`page_info? boolean = false` | [`list_shared_templates`](../backend/creator_interface/prompt_templates_router.py#L141) |
| `GET prompt-templates/{template_id}` | `path template_id integer` | [`get_template`](../backend/creator_interface/prompt_templates_router.py#L147) |
| `POST prompt-templates/create` | JSON `PromptTemplateCreate` | [`create_template`](../backend/creator_interface/prompt_templates_router.py#L191)<br>`require_share_permission` |
| `POST prompt-templates/export` | JSON `PromptTemplateExportRequest` | [`export_templates`](../backend/creator_interface/prompt_templates_router.py#L469) |
| `POST prompt-templates/{template_id}/duplicate` | `path template_id integer`<br>JSON `PromptTemplateDuplicate` | [`duplicate_template`](../backend/creator_interface/prompt_templates_router.py#L347) |
| `PUT prompt-templates/{template_id}/share` | `path template_id integer`<br>JSON `PromptTemplateShareToggle` | [`toggle_template_sharing`](../backend/creator_interface/prompt_templates_router.py#L415) |
| `PUT prompt-templates/{template_id}` | `path template_id integer`<br>JSON `PromptTemplateUpdate` | [`update_template`](../backend/creator_interface/prompt_templates_router.py#L245)<br>`require_share_permission` |

## Rubrics

[`lib/services/rubricService.js`](../frontend/svelte-app/src/lib/services/rubricService.js) is a starting point for the client flow. The rubric editor builds structured criteria, levels and percentages. Uploads and edits distinguish form fields from an imported JSON file.

Validate rubric content, scope and visibility. Preserve omitted metadata on partial edits. Reject a missing generation prompt before a model call.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE rubrics/{rubric_id}` | `path rubric_id string` | [`delete_rubric`](../backend/creator_interface/evaluaitor_router.py#L353) |
| `GET rubrics/accessible` | `limit? integer >= 1 <= 200 = 50`<br>`search? string length <= 256 or null`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`page_info? boolean = false`<br>`selected_id? string length <= 128 or null`<br>`sort_by? name / created_at / updated_at = "updated_at"`<br>`sort_order? asc / desc = "desc"` | [`get_accessible_rubrics`](../backend/creator_interface/evaluaitor_router.py#L147) |
| `GET rubrics/public` | `limit? integer >= 1 <= 100 = 10`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`subject? string length <= 256 or null`<br>`grade_level? string length <= 256 or null`<br>`search? string length <= 256 or null`<br>`is_shared? boolean or null`<br>`sort_by? name / created_at / updated_at or null`<br>`sort_order? asc / desc = "desc"`<br>`page_info? boolean = false` | [`list_public_rubrics`](../backend/creator_interface/evaluaitor_router.py#L134) |
| `GET rubrics/{rubric_id}/export/json` | `path rubric_id string` | [`export_rubric_json`](../backend/creator_interface/evaluaitor_router.py#L449) |
| `GET rubrics/{rubric_id}/export/markdown` | `path rubric_id string` | [`export_rubric_markdown`](../backend/creator_interface/evaluaitor_router.py#L483) |
| `GET rubrics/{rubric_id}` | `path rubric_id string` | [`get_rubric`](../backend/creator_interface/evaluaitor_router.py#L177) |
| `GET rubrics` | `tab? my / templates = "my"`<br>`limit? integer >= 1 <= 100 = 10`<br>`offset? integer >= 0 < 9223372036854775808 = 0`<br>`subject? string length <= 256 or null`<br>`grade_level? string length <= 256 or null`<br>`search? string length <= 256 or null`<br>`is_shared? boolean or null`<br>`sort_by? name / created_at / updated_at or null`<br>`sort_order? asc / desc = "desc"`<br>`page_info? boolean = false` | [`list_rubrics`](../backend/creator_interface/evaluaitor_router.py#L122) |
| `POST rubrics/ai-generate` | JSON with nonblank prompt and optional language and model. | [`ai_generate_rubric`](../backend/creator_interface/evaluaitor_router.py#L520)<br>`invalid`, `read_object`, `text_fields` |
| `POST rubrics/import` | Multipart `file string binary` | [`import_rubric`](../backend/creator_interface/evaluaitor_router.py#L412) |
| `POST rubrics/{rubric_id}/ai-modify` | `path rubric_id string`<br>Form `prompt string length >= 10 length <= 1000` | [`ai_modify_rubric`](../backend/creator_interface/evaluaitor_router.py#L581)<br>`validated_revision` |
| `POST rubrics/{rubric_id}/duplicate` | `path rubric_id string`<br>No body | [`duplicate_rubric`](../backend/creator_interface/evaluaitor_router.py#L378) |
| `POST rubrics` | Form `title string`, `description? string = ""`, `subject? string = ""`, `gradeLevel? string = ""`, `scoringType? string = "points"`, `maxScore? number = 10.0`, `criteria string` | [`create_rubric`](../backend/creator_interface/evaluaitor_router.py#L53) |
| `PUT rubrics/{rubric_id}/showcase` | `path rubric_id string`<br>Form `is_showcase boolean` | [`update_rubric_showcase`](../backend/creator_interface/evaluaitor_router.py#L309) |
| `PUT rubrics/{rubric_id}/visibility` | `path rubric_id string`<br>Form `is_public boolean` | [`update_rubric_visibility`](../backend/creator_interface/evaluaitor_router.py#L278) |
| `PUT rubrics/{rubric_id}` | `path rubric_id string`<br>Form `title string`, `description? string = ""`, `subject? string = ""`, `gradeLevel? string = ""`, `scoringType? string = "points"`, `maxScore? number = 10.0`, `criteria string`<br>The server distinguishes omitted subject and gradeLevel fields from explicit edits. An optional revision form field refuses a save over a newer version. | [`update_rubric`](../backend/creator_interface/evaluaitor_router.py#L205) |

## Saved chats

[`lib/components/ChatInterface.svelte`](../frontend/svelte-app/src/lib/components/ChatInterface.svelte) is a starting point for the client flow. Creator loads or edits a thread by its ID and sends its selected assistant.

Check the account and assistant for every history operation. Retain the association when editing and distinguish an absent thread from an empty one.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE chats/{chat_id}` | `path chat_id string` | [`delete_chat`](../backend/creator_interface/chats_router.py#L337) |
| `GET chats/{chat_id}/documents/{code}` | `path chat_id string`<br>`path code string` | [`get_document`](../backend/creator_interface/chats_router.py#L281) |
| `GET chats/{chat_id}/figures/{code}` | `path chat_id string`<br>`path code string` | [`get_figure`](../backend/creator_interface/chats_router.py#L260) |
| `GET chats/{chat_id}` | `path chat_id string`<br>`figures? boolean = false` | [`get_chat`](../backend/creator_interface/chats_router.py#L224) |
| `GET chats` | `assistant_id integer`<br>`include_archived? boolean = false`<br>`page? integer >= 1 = 1`<br>`per_page? integer >= 1 <= 100 = 20` | [`list_chats`](../backend/creator_interface/chats_router.py#L176) |
| `POST chats` | JSON `CreateChatRequest` | [`create_chat`](../backend/creator_interface/chats_router.py#L137) |
| `PUT chats/{chat_id}` | `path chat_id string`<br>Optional JSON `UpdateChatRequest` | [`update_chat`](../backend/creator_interface/chats_router.py#L291) |

## School news

[`routes/+page.svelte`](../frontend/svelte-app/src/routes/+page.svelte) is a starting point for the client flow. The landing page requests an article in the selected language.

Validate the language before looking up the article. Keep the last readable article for this language if the refresh fails.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET news/{lang}` | `path lang string` | [`get_news`](../backend/creator_interface/accounts/news_cache.py#L117) |

## Summaries of the documents

[`lib/components/admin/OrgDocumentSummaries.svelte`](../frontend/svelte-app/src/lib/components/admin/OrgDocumentSummaries.svelte) is a starting point for the client flow. The administrator allows or stops sending the text of imported documents to the organization’s fast model.

Resolve the selected organization and verify the administrator. Return the provider and model that would receive the text, never their key or address.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/org-admin/settings/document-summaries` | `org? string or null` | [`get_summaries`](../backend/creator_interface/organizations/summaries.py#L25) |
| `PUT admin/org-admin/settings/document-summaries` | `org? string or null`<br>JSON `SummarySetting` | [`set_summaries`](../backend/creator_interface/organizations/summaries.py#L33) |

## Teams

[`lib/services/teams.ts`](../frontend/svelte-app/src/lib/services/teams.ts) is a starting point for the client flow. Creator distinguishes personal and Team sessions. Organization administrators can browse hosted Teams and their current members in Settings.

The administrator directory returns Team names, counts, display names and roles only. Check the host on both lists. Entering a Team requires membership. Only the owner can publish, share externally and manage members.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `DELETE teams/session` | No declared inputs | [`leave_team`](../backend/creator_interface/teams_router.py#L109)<br>`require_workspace` |
| `DELETE teams/{team_id}/invitation` | `path team_id integer` | [`withdraw_invitation`](../backend/creator_interface/teams_router.py#L124) |
| `DELETE teams/{team_id}/members/{member_id}` | `path team_id integer`<br>`path member_id integer` | [`remove_member`](../backend/creator_interface/teams_router.py#L134) |
| `GET admin/org-admin/settings/teams` | `org? string or null` | [`settings`](../backend/creator_interface/teams_router.py#L46) |
| `GET admin/org-admin/teams/{team_id}/members` | `path team_id integer >= 1 < 9223372036854775808`<br>`org? string or null`<br>`limit? integer >= 1 <= 100 = 20`<br>`offset? integer >= 0 < 9223372036854775808 = 0` | [`organization_team_members`](../backend/creator_interface/teams_router.py#L76) |
| `GET admin/org-admin/teams` | `org? string or null`<br>`search? string length <= 100 or null`<br>`limit? integer >= 1 <= 100 = 20`<br>`offset? integer >= 0 < 9223372036854775808 = 0` | [`organization_teams`](../backend/creator_interface/teams_router.py#L69) |
| `GET teams/session` | No declared inputs | [`team_session`](../backend/creator_interface/teams_router.py#L104)<br>`require_workspace` |
| `GET teams/{team_id}/history` | `path team_id integer`<br>`before? integer >= 1 or null` | [`changes`](../backend/creator_interface/teams_router.py#L139) |
| `GET teams/{team_id}` | `path team_id integer` | [`team_members`](../backend/creator_interface/teams_router.py#L114) |
| `GET teams` | No declared inputs | [`my_teams`](../backend/creator_interface/teams_router.py#L84) |
| `POST teams/join` | JSON `JoinCode` | [`join_team`](../backend/creator_interface/teams_router.py#L94) |
| `POST teams/{team_id}/invitation` | `path team_id integer`<br>No body | [`invite`](../backend/creator_interface/teams_router.py#L119) |
| `POST teams/{team_id}/session` | `path team_id integer`<br>No body | [`enter_team`](../backend/creator_interface/teams_router.py#L99) |
| `POST teams` | JSON `NewTeam` | [`create_team`](../backend/creator_interface/teams_router.py#L89) |
| `PUT admin/org-admin/settings/teams` | `org? string or null`<br>JSON `Creation` | [`set_creation`](../backend/creator_interface/teams_router.py#L51) |
| `PUT teams/{team_id}/members/{member_id}/co-owner` | `path team_id integer`<br>`path member_id integer`<br>JSON `Creation` | [`set_co_owner`](../backend/creator_interface/teams_router.py#L129) |

## Transcription

[`lib/services/transcription.ts`](../frontend/svelte-app/src/lib/services/transcription.ts) is a starting point for the client flow. The personal file view selects a provider, its current revision and a recording.

Check the organization and configured provider again. Require the active revision, declared audio type and byte limit before contacting the service.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET transcription/providers` | No declared inputs | [`list_providers`](../backend/creator_interface/transcription_router.py#L26) |
| `POST transcription/{provider_id}` | `path provider_id string`<br>`kind string matches ^[a-z0-9]{2,6}$`<br>`language? string matches ^[a-z]{2}$ or null`<br>`header X-Transcription-Revision string matches ^[a-f0-9]{64}$`<br>Raw audio bytes and the provider revision header. Check content type, size and current provider. | [`transcribe`](../backend/creator_interface/transcription_router.py#L32) |

## Usage totals and quotas

[`routes/admin/+page.svelte`](../frontend/svelte-app/src/routes/admin/+page.svelte) is a starting point for the client flow. The dashboards request school or site totals. A quota change names an assistant.

Check the scope of each dashboard and preserve the assistant and Team owner rules when interpreting usage.

| Operation under `/creator/` | Request | Handler and direct checks |
| --- | --- | --- |
| `GET admin/cost-overview` | No declared inputs | [`get_cost_overview`](../backend/creator_interface/organizations/stats.py#L401)<br>`verify_admin_access` |
| `GET admin/org-admin/dashboard` | `org? string or null` | [`get_organization_dashboard`](../backend/creator_interface/organizations/stats.py#L19)<br>`check_organization_api_status`, `verify_organization_admin_access` |
| `GET admin/system-stats` | No declared inputs | [`get_system_stats`](../backend/creator_interface/organizations/stats.py#L166)<br>`verify_admin_access` |
| `GET admin/users/{user_id}/profile` | `path user_id integer` | [`get_user_profile`](../backend/creator_interface/organizations/stats.py#L328) |
| `PUT admin/assistant/{assistant_id}/quota` | `path assistant_id integer`<br>JSON `QuotaUpdate` | [`update_assistant_quota`](../backend/creator_interface/organizations/stats.py#L506)<br>`verify_admin_access` |

## Body models

| Model | Fields and declared limits |
| --- | --- |
| `AckBody` | `ids [string]` |
| `AdminKeyBody` | `label? string length <= 100 or null`, `assistant_ids [integer] items >= 1 items <= 200`, `expires_in_days integer >= 1.0 <= 365.0` |
| `AnalysisReportInput` | `title string length >= 1 length <= 250`, `content string length >= 1 length <= 100000`, `reviewed_chat_ids [string]` |
| `ApprovalPreferencesBody` | `advanced_mode boolean`, extra fields refused |
| `AvailabilityChange` | `enabled boolean`, extra fields refused |
| `BulkUserActionRequest` | `user_ids [integer]`, extra fields refused |
| `ConfirmContinuation` | `revision string length >= 64 length <= 64 matches ^[a-f0-9]+$`, extra fields refused |
| `ConnectBody` | `token? string password or null`, `passport? string password or null`, extra fields refused |
| `Create` | `title string`, `content? string = ""`, `links? object or null` |
| `CreateChatRequest` | `assistant_id integer`, `title? string or null` |
| `CreateKeyBody` | `label? string length <= 100 or null`, `expires_in_days? integer >= 1.0 <= 365.0 or null`, `assistant_ids? [integer] items <= 200 or null` |
| `Creation` | `enabled boolean`, extra fields refused |
| `CreatorCodeState` | `enabled boolean` |
| `Document` | `name string length >= 1 length <= 120`, `pages [Page] items <= 1000`, extra fields refused |
| `DocumentCommandBody` | `session string`, `command string`, `confirm? string or null`, extra fields refused |
| `Documents` | `library_id string`, `item_ids [string] items >= 1 items <= 200` |
| `Edit` | `name string length >= 1 length <= 120`, `pages [Page] items <= 1000`, `revision integer >= 1.0`, extra fields refused |
| `EmailRoleUpdate` | `email string email`, `role string` |
| `EmbeddingChoice` | `provider openai / ollama`, `model? string length <= 200 = ""` |
| `FigureModel` | `provider  / openai / ollama`, `model? string length <= 200 = ""` |
| `ItemCorrection` | `title? string or null`, `figures? map of string or null or null`, `summary? string or null` |
| `JoinCode` | `code string length >= 1 length <= 96`, extra fields refused |
| `KBTestRequest` | `url string`, `api_key string` |
| `KbEmbeddingsConfigUpdate` | `vendor? string or null`, `model? string or null`, `api_endpoint? string or null`, `apikey? string or null`, `apply_to_all_kb? boolean or null = false` |
| `KnowledgeBaseQuery` | `query_text string`, `plugin_params? object = {}` |
| `KnowledgeBaseUpdate` | `name? string or null`, `description? string or null` |
| `LibraryCreate` | `name string`, `description? string = ""` |
| `LibraryShareToggle` | `is_shared boolean` |
| `LibraryUpdate` | `name? string or null`, `description? string or null` |
| `LmsWhitelist` | `whitelist_enabled? boolean = false`, `allowed_instances? [string] items <= 100` |
| `LtiCreatorKeySettings` | `oauth_consumer_key? string or null`, `oauth_consumer_secret? string or null`, `enabled? boolean or null` |
| `MigrationRequest` | `target_organization_slug string`, `conflict_strategy? rename / skip / fail = "rename"`, `preserve_admin_roles? boolean = false`, `delete_source? boolean = false` |
| `MigrationValidateRequest` | `target_organization_slug string` |
| `NewCreatorCode` | `label? string length <= 120 = ""`, `expires_at? integer or null`, `max_uses? integer >= 1.0 or null` |
| `NewKnowledgeBase` | `name string`, `description? string = ""`, `passage_bytes? integer or null` |
| `NewTeam` | `name string length >= 1 length <= 100`, extra fields refused |
| `NoteRequest` | `name string length >= 1 length <= 120`, `content string length <= 65536`, `revision integer >= 0.0`, `references? [string] items <= 64`, extra fields refused |
| `OnboardingPageText` | `page_text? string length <= 4000 = ""` |
| `OpenRequest` | `source_ref string length >= 32 length <= 32 matches ^[a-f0-9]+$`, extra fields refused |
| `OrgAdminApiAccessSettings` | `api_access boolean` |
| `OrgAdminApiSettings` | `openai_api_key? string or null`, `openai_base_url? string or null`, `ollama_base_url? string or null`, `ollama_context_windows? object or null`, `available_models? [string] or null`, `model_limits? object or null`, `selected_models? map of [string] or null`, `default_models? map of string or null`, `global_default_model? map of string or null`, `small_fast_model? map of string or null` |
| `OrgAdminKBSettings` | `url string`, `api_key? string or null`, `embedding_model? string or null`, `collection_defaults? object or null` |
| `OrgAdminPasswordChange` | `new_password string` |
| `OrgAdminSignupSettings` | `signup_enabled boolean`, `signup_key? string or null` |
| `OrgAdminUserCreate` | `email string`, `name string`, `password string`, `enabled? boolean = true`, `user_type? 'creator' = "creator"` |
| `OrgAdminUserUpdate` | `name? string or null`, `enabled? boolean or null` |
| `OrgMediaSettings` | `creator_uploads_enabled? boolean or null`, `extra_sites? [string]`, `uploads_enabled? boolean = false`, `upload_limit_bytes? integer >= 1.0 <= 52428800.0 or null` |
| `OrganizationCreate` | `slug string`, `name string`, `config? object or null` |
| `OrganizationCreateEnhanced` | `slug string`, `name string`, `signup_enabled? boolean = false`, `signup_key? string or null`, `use_system_baseline? boolean = true`, `config? object or null`, extra fields refused |
| `OrganizationLock` | `locked_instances? [string] items <= 100` |
| `OrganizationUpdate` | `name? string or null`, `status? string or null`, `config? object or null` |
| `Page` | `title string length >= 1 length <= 120`, `text string length >= 1 length <= 100000`, extra fields refused |
| `PromptTemplateCreate` | `name string length >= 1 length <= 255`, `description? string length <= 1000 or null`, `system_prompt? string or null`, `prompt_template? string or null`, `is_shared? boolean = false`, `metadata? object or null` |
| `PromptTemplateDuplicate` | `new_name? string or null` |
| `PromptTemplateExportRequest` | `template_ids [integer]` |
| `PromptTemplateShareToggle` | `is_shared boolean` |
| `PromptTemplateUpdate` | `name? string length >= 1 length <= 255 or null`, `description? string length <= 1000 or null`, `system_prompt? string or null`, `prompt_template? string or null`, `is_shared? boolean or null`, `metadata? object or null` |
| `PublishRequest` | `publish_status boolean` |
| `PurgeOriginalsBody` | `confirm 'purge-private-originals'`, extra fields refused |
| `QuotaUpdate` | `enabled boolean`, `cost_limit_usd? number >= 0.0 or null`, `alert_thresholds? [number] or null` |
| `Rebuild` | `passage_bytes? integer or null` |
| `Recipient` | `provider string`, `model string` |
| `RetrievedImages` | `enabled boolean` |
| `Selection` | `scenario_id? string or null` |
| `SettingsBody` | `enabled? boolean = false`, `base_url? string = "configured"`, `mode? string = "readonly"`, `write_groups? [string] = []`, `allow_grade_write? boolean = false`, extra fields refused |
| `SiteMediaSettings` | `max_upload_bytes? integer >= 1.0 <= 52428800.0 or null`, `sites [string]`, `upload_limit_bytes? integer >= 1.0 <= 52428800.0 = 2097152` |
| `SourceRequest` | `kind submission / moodle / library / kb / assistant / upload`, `id? integer > 0.0 or string uuid or null`, `course? integer > 0.0 or null`, `user? integer > 0.0 or null`, `offset? integer >= 0.0 = 0`, extra fields refused |
| `SummarySetting` | `enabled boolean` |
| `Switch` | `accept_missing? boolean = false` |
| `TaskBody` | `command string`, extra fields refused |
| `URLImportRequest` | `url string`, `plugin_name? string = "url_import"`, `title? string or null`, `plugin_params? object or null` |
| `Update` | `revision integer`, `title? string or null`, `content? string or null`, `links? object or null` |
| `UpdateChatRequest` | `title? string or null`, `archived? integer or null` |
| `UpdateMemberRole` | `role string` |
| `UpdateSharesRequest` | `user_emails [string]`, `expected_user_ids? [integer] or null` |
| `YouTubeImportRequest` | `video_url string`, `language? string = "en"`, `title? string or null`, `plugin_name? string = "youtube_transcript_import"` |
| `creator_interface__knowledge_router__Sharing` | `is_shared boolean` |
| `creator_interface__notepads_router__Sharing` | `revision integer >= 1.0`, `is_shared boolean`, extra fields refused |
