# Deploy LLM access for courses

[Student setup](../llm-access/student.md) · [Instructor guide](../llm-access/instructor.md)

LLM access gives each student of an activity a personal API key for a course model, with token limits and a timetable set by the teacher. Students' requests do not go through LAMB. They go through a LiteLLM proxy that LAMB controls. Three services run next to LAMB:

| Service | What it does | Image |
|---------|--------------|-------|
| `token-dealer-proxy` | Checks every request's key, budgets and blocks, forwards it to the model | `ghcr.io/berriai/litellm:v1.102.1` (pinned by digest, amd64 and arm64) |
| `token-dealer-db` | The proxy's database: keys, teams, spend logs | `postgres:16.10-alpine` (pinned by digest) |
| `token-dealer-worker` | Applies access changes every 30 s and after each minute boundary, reads usage every 60 s by default | the LAMB image |

They are off by default. They start only when you add `docker-compose.token-dealer.yaml`.

## 1. Proxy configuration

```bash
cp token-dealer/config.example.yaml token-dealer/config.yaml
```

List the models students may use under `model_list`. The `model_name` is what students type in their tools; organization admins pick from these names. Keep the three prices on every model:

```yaml
      input_cost_per_token: 0.000001
      output_cost_per_token: 0.000001
      cache_read_input_token_cost: 0.000001
```

LAMB counts budgets in tokens by pricing one token at 0.000001. A model without a price skips every budget check, and unpriced cached tokens are not counted.

Provider keys go in `token-dealer/proxy.env` (for example `OPENAI_API_KEY=…`), read by the config as `os.environ/OPENAI_API_KEY`. Both `token-dealer/config.yaml` and `token-dealer/proxy.env` are ignored by git.

Keep `callbacks: lamb_token_messages.proxy_handler_instance`. That plugin (`backend/lamb/token_dealer/proxy/lamb_token_messages.py`, mounted by the Compose file) words refusals in tokens ("Token limit for this time slot reached: 3,112 of 3,000 tokens …"). Without it students see dollar amounts.

### Connect an upstream model

Start with the hosted provider example in [config.example.yaml](../../token-dealer/config.example.yaml). Set `OPENAI_API_KEY` in the proxy's private environment file for that provider. Use the actual provider identifier in `litellm_params.model` and a stable course name in `model_name`. LAMB's Creator provider keys are separate. Changing a Creator setting does not provision this gateway.

For an institution-operated endpoint, choose one of the following entries or both. Add them to the same `model_list` and keep the other top-level sections of the example configuration. Replace the host, model identifiers and key variable with those of the campus service. See LiteLLM's [OpenAI-compatible endpoint guide](https://docs.litellm.ai/docs/providers/openai_compatible) and [Ollama guide](https://docs.litellm.ai/docs/providers/ollama).

```yaml
model_list:
  - model_name: campus-chat
    litellm_params:
      model: openai/campus-model
      api_base: https://models.example.org/v1
      api_key: os.environ/CAMPUS_MODEL_KEY
      input_cost_per_token: 0.000001
      output_cost_per_token: 0.000001
      cache_read_input_token_cost: 0.000001
  - model_name: campus-ollama
    litellm_params:
      model: ollama_chat/campus-model
      api_base: https://ollama.example.org
      input_cost_per_token: 0.000001
      output_cost_per_token: 0.000001
      cache_read_input_token_cost: 0.000001
```

The first example expects a Chat Completions server. The second uses Ollama's native API behind an institution-controlled address. Restrict its network access to the gateway. A model on the host needs an address reachable from the proxy container. Loopback inside that container refers to the proxy itself.

After changing a provider or the proxy's environment file, recreate the proxy with the same Compose files and check readiness. In the system administrator view open the school's LLM access settings and check the returned model names. Ask the organization administrator to select the approved names, limits, timetable zone and notice text before enabling the activity. Test with a disposable student account and one small request. Confirm the model, token count and block behavior before class. Test tool calling, streaming and the Messages API separately if a course depends on them.

## 2. Variables

Add these values to the site’s private `.env` file. [Compose requires nonempty values](https://docs.docker.com/reference/compose-file/interpolation/) for both secrets and the public address. The production overlay also requires the public hostname.

| Variable | Required | Meaning |
|----------|----------|---------|
| `TOKEN_DEALER_MASTER_KEY` | yes | The proxy's master key, starting with `sk-`. LAMB uses it to create and block keys. Generate it, for example `echo "sk-$(openssl rand -hex 24)"`. |
| `TOKEN_DEALER_DB_PASSWORD` | yes | Password of the proxy's Postgres. Generate a random hexadecimal string with `openssl rand -hex 32` so it works inside the database URL. |
| `TOKEN_DEALER_PUBLIC_URL` | yes | The address students paste into their tools, ending in `/v1`, for example `https://llm.lamb.example.com/v1`. |
| `TOKEN_DEALER_PROXY_URL` | no | How LAMB reaches the proxy's admin API. Default `http://token-dealer-proxy:4000`. |
| `TOKEN_DEALER_PORT` | no | Development only. Loopback port of the proxy, default `4000`. |
| `TOKEN_DEALER_CONFIG` | no | Another path for the proxy configuration. Default `./token-dealer/config.yaml`. |
| `LLM_PUBLIC_HOST` | production | Host name of the students' endpoint, for Caddy, for example `llm.lamb.example.com`. |
| `TOKEN_DEALER_RECONCILE_SECONDS` | no | How often the worker re-checks every live key against timetables, default `30`. It also runs right after each minute mark, so timetables open and close on time whatever this is. Teachers' Block, Unblock, Close and Open reach the proxy at once and do not wait for it. |
| `TOKEN_DEALER_INGEST_SECONDS` | no | How often the worker copies usage from the proxy into LAMB, default `60`. Only the freshness of the usage figures depends on it; the proxy enforces every limit itself. |
| `TOKEN_DEALER_INGEST_OVERLAP_SECONDS` | no | How far back each copy re-reads, default `600`. Spend logs carry the start time of their request, so it must exceed your longest request (long agent requests with large contexts). Larger values re-read more rows. |
| `TOKEN_DEALER_BUDGET_RESET_MIN_SECONDS`, `…_MAX_SECONDS` | no | How often LiteLLM refills expired slot budgets, default `10` and `15`. Longer means students wait longer after a slot boundary. |

These variables are the default connection of every organization. The system administrator can override them per organization in Org Admin → Settings → LLM access.

## 3. Start

These commands are for a new installation. On an existing one, run `scripts/deploy-native.sh --existing` with a `-f` option for each token dealer file. It backs up the school first and keeps the old KB Server if there is one.

```bash
docker compose -f docker-compose.next.yaml -f docker-compose.token-dealer.yaml up -d
```

Production, with Caddy and TLS:

```bash
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml \
  -f docker-compose.token-dealer.yaml -f docker-compose.token-dealer.prod.yaml up -d
```

The production overlay publishes only Caddy's ports. It forwards `/v1/` at `LLM_PUBLIC_HOST` and returns 404 for other paths on that host. Point the DNS name at the server first. Only the proxy and Postgres join the [internal database network](https://docs.docker.com/reference/compose-file/networks/). The access network connects LAMB, its worker, Caddy and the proxy. The KB server and the library manager stay on the application network.

If you use Apache or nginx on the host instead, the development overlay provides a loopback binding on port `TOKEN_DEALER_PORT`. Supply the production settings and protections for your own front end, including TLS. Forward only `/v1/` and disable response buffering for streams. Do not expose port 4000 to students. When using the four files above, the [production override](https://docs.docker.com/reference/compose-file/merge/) removes the host binding.

On upgrade, check model server addresses before changing networks. The proxy can still reach upstream hosts and published services. A service name on the default Compose network alone will no longer resolve from the proxy. Use a provider address reachable from the gateway and preserve isolation from other application containers.

## 4. Check

| Check | Expect |
|-------|--------|
| `docker compose … ps` | Database, proxy and worker healthy |
| `docker compose … exec token-dealer-worker python -m lamb.token_dealer.heartbeat` | Exit status 0 once both scheduled jobs have finished successfully |
| Org Admin → Settings → LLM access, as system administrator | "Proxy: connected, reachable" and the models from `config.yaml` |
| `docker compose … logs token-dealer-worker` | no repeated errors |
| `curl -s https://<llm host>/key/list` | 404 (admin routes are not public) |

The worker starts after LAMB and the gateway are healthy. Its [health check](https://docs.docker.com/reference/compose-file/services/#healthcheck) verifies both jobs independently. A failed cycle reports an error until the affected job succeeds. A cycle that takes more than three intervals or 90 seconds, whichever is longer, is overdue. Docker applies its configured retry count before marking the service unhealthy. Inspect the worker logs and gateway availability. A manual `--once` run does not update the daemon's status.

The organization admin can now enable LLM access and choose the permitted models.

## 5. Operation

- **One worker per deployment.** It holds a lock on the ledger; a second worker exits at once. For a single pass by hand (after a restore, for example), stop it first: `docker compose … stop token-dealer-worker`, `docker compose … run --rm --no-deps token-dealer-worker --once`, `docker compose … start token-dealer-worker`.
- **Timing.** Defaults are production values. Development and test rigs may set `TOKEN_DEALER_RECONCILE_SECONDS=10` and `TOKEN_DEALER_INGEST_SECONDS=20` for quick results. **Usage figures** reach the teacher's page up to the ingest interval plus 30 seconds after a request (90 s by default): the proxy writes spend logs in batches, 10 to 30 s after the request. The teacher's page states the delay from the same setting.
- **Cost of a worker cycle.** One query reads the live keys of active activities and the keys of archived activities not yet closed; the proxy is called only for keys whose state must change. Measured on synthetic data (21 October 2026): 34 ms per quiet cycle with 60,000 keys, of which 6,000 in active activities.
- **The ledger** is `token_dealer_usage.db` in LAMB's data volume, next to LAMB's database. Back it up with it.
- **More than one proxy instance** needs Redis, or each instance keeps its own view of budgets and blocks. Uncomment `coordination_redis` and `enable_redis_auth_cache` in `config.yaml` and add a Redis service.
- **Slot budgets** refill within seconds of the slot boundary because the Compose file sets `PROXY_BUDGET_RESCHEDULER_MIN_TIME=10` and `MAX_TIME=15`. Without them the proxy checks about every ten minutes.

### When a school changes the slot length

The teacher's last saved activity controls the slot on each key, including new keys for that activity. The teacher sees a warning before saving with a different school default. Earlier activities that have no saved interval use the school's current default until it changes. Check the effective interval with the teacher if the organization already changed its default before this upgrade.

The worker now groups new usage by the minute so one ledger can serve different slot lengths. Old ten-minute entries keep their totals. They cannot be split retrospectively at a five-minute boundary. Allow a full slot to pass before comparing a short window after upgrading, and account for delayed spend logs.

### When a usage scan fails

A successful scan advances each gateway's read position even when no requests were served. The worker re-reads the configured overlap to catch late spend logs. Keep the overlap longer than the longest request plus the time the proxy needs to publish the record. A late record outside this window can still be missed. The first run on a new ledger starts one hour back plus the overlap.

The worker processes up to 500 records at a time. If a later page fails, it keeps the earlier scan position and reuses request receipts on the next pass. An invalid usage record also holds the position. Other reachable gateways can continue. Check the worker logs and correct the gateway or configuration error. Watch ledger disk space during a prolonged outage because the worker keeps deduplication receipts until a complete scan succeeds. A manual `--once` run exits with a nonzero status on reported reconciliation or ingestion errors.

Keep the activity database and usage ledger together in backups. An upgrade reads existing receipts and uses key-specific request digests for new receipts. It cannot reconstruct missing rows or correct totals already double counted. Compare questionable historical records with the original gateway logs before adjusting a course budget.

## 6. Upgrades

- **LAMB:** rebuild or pull the LAMB image and recreate `lamb` and `token-dealer-worker` together; they must run the same version.
- **LiteLLM:** the image is pinned to the version LAMB was load-tested against (v1.102.1). Before changing the pin, check in a test deployment that the slot, total and pool limits still refuse, that the refusal is still worded in tokens (the plugin uses the proxy's failure hook), and that blocking a key takes effect within 10 seconds. Back up the proxy's database first: LiteLLM migrates its schema on start.
- **Postgres:** a minor version change (16.x) needs nothing; a major version change needs a dump and restore.

## Reading usage reports

An instructor opens the activity to see the class total, current slot, failed requests, number of current keys at or above 90% of a student limit and the latest 14 UTC days with requests. For individual support and key management, choose **Show individual usage**. The download contains daily counts across the activity, including earlier days. A failed request can be a provider error. A gateway rejection that the gateway did not log cannot appear in the report.

An organization administrator opens **Settings > LLM access**. Use **Refresh usage** to reread the ledger. The report groups activities when the verified LMS installation and course identifier match. The reference number is the first activity in the group. Activities without a verified match stay separate. Historical use includes archived activities. Only active activities count toward current teacher commitments.

The organization CSV has a row per activity and logged model. Add the total tokens column once. A pending row holds the extra balance seen when a key retired, until individual requests arrive with dates and models. An empty row represents an unused activity. Neither download contains student identifiers. Small classes can still be recognizable, so distribute the files only to authorized staff.

### Optional cost estimates

The proxy's budget prices count tokens. Keep them unchanged. A system operator can supply two USD rates per million tokens in LAMB's existing `model_pricing` table, with the deployment's table prefix. Use `token-dealer:<numeric organization ID>` as `provider` and the exact model alias shown in that organization's usage report as `model_name`. Set `input_per_1m`, `output_per_1m` and the Unix timestamp `updated_at`. An explicit zero rate is valid for a local model. An alias alone cannot identify its provider across schools.

A missing or invalid rate, an unknown alias or a pending token balance makes the affected total unavailable. Empty CSV cost fields mean unavailable. Estimates apply today's rates to all recorded input and output tokens. They omit cache discounts, negotiated pricing, taxes and other provider charges. Check provider invoices for actual spend. On upgrade, the ledger creates an index for organization reports. Allow time and disk space for that operation on large histories.

## The student handoff

The LLM access pages include their own styles. They send a no-store response and a no-referrer policy. The student page shows the new key once. Copy it separately. The [Clipboard API](https://developer.mozilla.org/en-US/docs/Web/API/Clipboard/writeText) may be unavailable in an embedded tool. Students can select and copy the text manually. The Bash examples prompt for the key without putting it into the command text. Only offer the Claude Code workflow when the gateway and model support the required [Messages API](https://code.claude.com/docs/en/llm-gateway-connect).

In **Organization settings > LLM access**, set the institution's retention description and the contact for questions. Keep approved copies of the wording with their effective dates. LAMB records the acknowledgement time and the notice revision with each key. The revision includes a digest of the school wording when present. A student who opened an older revision must read the current one before taking or replacing a key. An existing key remains in place. Editing notice text does not delete records, change the gateway's logging policy or impose a retention period.

The institution should verify the gateway, tool and provider settings against the notice. Keep prompt storage off in the gateway spend log. A software client can include file contents and identity information in a request. The client and provider can each have their own storage policy. Do not enable collection of prompt or response content for this course under this acknowledgement.
