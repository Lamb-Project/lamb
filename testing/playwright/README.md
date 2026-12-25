# LAMB Playwright Tests

Automated browser tests for the LAMB platform.

## Test Suites

### Automated Test Suite (Playwright Test)

| Test File                                        | Description                                                                             |
| ------------------------------------------------ | --------------------------------------------------------------------------------------- |
| `tests/admin_and_sharing_flow.spec.js`           | Combined admin & sharing flow: user/org CRUD + assistant sharing                        |
| `tests/admin_role_lifecycle.spec.js`              | Admin role lifecycle (issue #245): create admin, verify capabilities, disable, cleanup   |
| `tests/creator_flow.spec.js`                      | Creator flow: Import a file → create KB → add the document → ask → create assistant                        |
| `tests/moodle_lti.spec.js`                        | Moodle LTI integration: login via Moodle, click LTI activity and verify redirect to OWI |
| `tests/org_no_admin_and_role_promotion.spec.js`  | Org without admin + role promotion (issue #249): create org without admin, promote/demote members |
| `tests/access_control_and_user_dashboard.spec.js` | Access control & admin user dashboard: read-only view, owner full access, profile API validation |

### Libraries in Creator

Use a disposable organization and a test Creator account with permission to
create and share a library. Set `LAMB_LIBRARY_SERVER_ENABLE` on the backend, enable
`features.enableLibraries` in the frontend configuration and allow
`simple_import`. The test uses the normal global login and its saved session.
It creates a uniquely named library, imports a text file, reads the metadata,
downloads the original, checks validation, toggles sharing and removes its data.

From `testing/playwright`, with the usual test login environment, run

```sh
npm test -- tests/library_ui.spec.js --workers=1
```

By default only the denied URL import uses a simulated 403 so a general test
organization can run the check without contacting an outside site. The spec
skips when Libraries are disabled.

For the full permissions check, use a test organization whose
`allowed_import_plugins` contains only `simple_import`. This mode requires
Libraries to be enabled and checks the real refusal of `url_import`.
Run five times with no retries using

```sh
LAMB_LIBRARY_RESTRICTED=1 npm test -- tests/library_ui.spec.js --workers=1 --repeat-each=5 --retries=0
```

### Moodle LTI test

The `tests/moodle_lti.spec.js` file checks the LTI activity flow by pre-authenticating a Moodle user (saved to `.auth/moodle-state.json`), visiting the course/activity and ensuring the LTI launch redirects to the expected OWI host and shows the assistant text.

Required environment variables in `tests/.env`:

- `MOODLE_URL` (e.g. `https://moodle.ikasten.io/`)
- `MOODLE_LOGIN` and `MOODLE_PASSWORD`
- `LTI_ACTIVITY_ID` (e.g. `15`)
- `COURSE_ID` (optional, used to find the activity on the course page)

Run the test directly:

```bash
# from repository root
cd testing/playwright
npx playwright test tests/moodle_lti.spec.js -g "Clicking LTI activity redirects to OWI and shows assistant"
```

The `admin_and_sharing_flow.spec.js` includes 14 tests covering:

- **Part 1 (Admin)**: Create user, create org, disable user, delete org
- **Part 2 (Sharing)**: Create users/org, create assistant, share, verify access, cleanup

See `tests/ASSISTANT_SHARING_FLOW.md` for detailed test documentation.

Run with:

```bash
npm test          # Run all tests
npm run test:ui   # Interactive mode
npm run report    # View HTML report
```

Remember to install dependencies first:

```bash
npm install
npx playwright install
# you might need to install some dependencies for Playwright browsers:
npx playwright install-deps
```
