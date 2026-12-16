# Browser policy for LAMB pages

LAMB starts in **report-only** mode. Existing restrictions on individual pages stay in force.
In particular, an unlisted Moodle origin can still open an activity in a frame during the trial.
Review the browser console and the backend warnings before changing modes.

Set these variables in the backend environment, or in the root environment for the next Compose stack.
Restart the backend after changes.

| Variable | Default | Meaning |
| --- | --- | --- |
| `LAMB_CSP_MODE` | `report-only` | Use `enforce` to block violations or `off` to keep just the pre-existing page policies. |
| `LAMB_CSP_FRAME_ANCESTORS` | empty | An empty value forbids embedding under enforcement. For framed LTI launches, list each permitted parent origin, including any portal enclosing the LMS. Use `'self'` for same-origin frames. |
| `LAMB_CSP_CONNECT_ORIGINS` | empty | The page can connect to its own origin. List any additional API origins the deployment requires. |

Use space-separated HTTPS origins with explicit non-default ports. Local development can also use
HTTP on loopback. Paths, broad patterns and additional directives are rejected at startup.
This deployment example permits two parents and uses one origin for LAMB and its APIs.

```dotenv
LAMB_CSP_MODE=report-only
LAMB_CSP_FRAME_ANCESTORS=https://campus.example.edu https://portal.example.edu
```

The [frame ancestor check](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/frame-ancestors)
applies to the full chain of parents. Check a teacher and a student launch from every LMS,
including the disclosure, second tab, uploads, downloads and grade return. Test the LTI 1.3
platform redirect and the Creator login before enforcement. Keep report-only mode if legitimate
requests still trigger warnings. Changing the mode back to `report-only` rolls back enforcement.

## What loads

- Creator, native chat and Supervised Assessment load scripts from their own origin. LAMB computes
  a SHA-256 hash of each inline Svelte bootstrap from the three fixed build files. Rebuild and
  serve those files together. A proxy that rewrites the HTML can invalidate the hashes.
  [Whitespace counts when calculating the hash](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/script-src).
- Styles allow inline declarations. Image previews use local, data and blob URLs. The chat
  activity keeps its school media list and its permitted YouTube player. Other pages gain no
  permission to load those sites. Ordinary external links can still be opened by the user.
- LTI and LLM Access handoffs keep their own per-response script permissions and form targets.
  The waiting page uses local styles. Before enforcing on an older build, replace any legacy
  templates that still load the Tailwind script from a CDN.
- Development-only Swagger and ReDoc use FastAPI's jsDelivr assets, favicon and Google fonts.
  Only the framework documentation handlers have those exceptions. Production disables them.
- JSON, streams and ordinary binary downloads keep their existing headers. CSP complements
  HTML sanitization, existing page policies and the deployment's access checks.
  [Browsers apply multiple policies together](https://www.w3.org/TR/CSP3/#multiple-policies).

## Reports and verification

Forward `/csp-report` to the backend without logging request bodies. Browser reports may contain
private URLs. LAMB accepts the two browser report formats up to 32 KiB and logs only a known
directive and disposition, at most once per minute per pair per process. Treat these unauthenticated
warnings as diagnostic hints. They can be missing, delayed or repeated.
The [report-only header](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy-Report-Only)
uses the same-origin reporting endpoint and a legacy fallback.

Run `python -m pytest -q tests/test_browser_policy.py tests/test_media_policy.py` from the backend
test environment. In a built deployment inspect the response to a full-page load and review the
browser console in both modes. A separate static host must serve equivalent headers itself.
