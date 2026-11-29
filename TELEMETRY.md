# Telemetry — Bastet Shelter backend

The backend exports **logs, traces and metrics** with [OpenTelemetry](https://opentelemetry.io/) over OTLP/HTTP. Telemetry is **off by default** and turns on when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

| Where | Backend | Cost | Extra infrastructure |
|---|---|---|---|
| Local | `grafana/otel-lgtm` container (Grafana + Loki + Tempo + Prometheus) | Free | Optional compose file |
| Production (Render) | [Grafana Cloud](https://grafana.com/pricing/) free tier | Free | None, just two env vars |

---

## Why this setup

The goal was the cheapest option that is still useful for a project this size.

- **OpenSearch / ELK: no.** It needs 1–2 GB of RAM just to idle, has no free hosted tier, and can't run on Render's free plan (512 MB, no persistent disk). A self-hosted log database would cost more than the app itself.
- **A logs table in Postgres: no.** It would fill the free 1 GB Render database and has no search or UI.
- **Render's built-in logs:** fine for a quick look, but short retention, no search across deploys, and no traces or metrics.
- **Grafana Cloud free tier: yes.** Always free: 50 GB of logs, 50 GB of traces and 10k metric series per month, with 14-day retention. This app produces a tiny fraction of that. It accepts OTLP directly, so the app talks to it with no collector or extra service.

Because the app only speaks standard OTLP, switching vendors later (Better Stack, Honeycomb, SigNoz, a self-hosted stack…) only means changing the two env vars.

```mermaid
flowchart LR
  subgraph Local
    A1[backend container] -- OTLP/HTTP :4318 --> L[otel-lgtm<br/>Grafana · Loki · Tempo · Prometheus]
  end
  subgraph Production
    A2[Render web service] -- OTLP/HTTP + token --> G[Grafana Cloud<br/>free tier]
  end
```

---

## What gets collected

| Signal | Source | Notes |
|---|---|---|
| **Logs** | Every Python `logging` call at INFO or above | Logs written during a request carry its `trace_id`, so you can jump from a log line to the trace |
| **Traces** | Every HTTP request (FastAPI) and every SQL query (SQLAlchemy) | Root `/` is excluded: the uptime monitor pings it every few minutes |
| **Metrics** | Request count, latency and size per route; DB connection pool usage | Exported every 60 s |

Every signal carries `service.name=bastet-backend` and `deployment.environment` (`local` / `production`).

### Privacy rules (enforced in code)

Logs and traces leave our infrastructure, so they must never contain secrets or personal data:

- **Query strings are stripped from traces** (`redact_query_string` in `backend/app/core/telemetry.py`). The adoptant magic-link token travels as `?token=...`; without this it would be stored in every trace. Covered by `tests/core/test_telemetry.py`.
- **Logs use IDs, never emails, names or passwords.** E.g. `Login failed | reason=wrong_password login_id=7`. Covered by `test_failed_login_is_logged_without_credentials`.
- **`httpx` request logging is silenced** below WARNING because the geo API key is sent in the URL.
- **The test suite never exports**: the `test` compose service and CI leave `OTEL_EXPORTER_OTLP_ENDPOINT` empty.

---

## Local usage

Start the normal stack plus the telemetry container:

```powershell
./scripts/dev.ps1
```

That wraps the plain Compose command, which also works outside PowerShell:

```bash
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml up -d --build
```

Open Grafana at <http://localhost:3000> (no login needed locally).

Stop it with the same `-f` flags and `down`. Telemetry data is not persisted between restarts; that's fine for local debugging.

Running the backend outside Docker? Start only the telemetry container and point the app at it:

```bash
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml up -d otel-lgtm
# in backend/.env
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

### Check that it works

1. Look for this line in `docker compose logs backend`:
   `Telemetry enabled | endpoint=otel-lgtm:4318 service=bastet-backend environment=local`
2. Generate some events: log in from the web/mobile app, or
   ```bash
   docker compose run --rm seed
   curl -X POST http://localhost:8000/auth/login -d "username=d@gmail.com&password=d"
   curl -X POST http://localhost:8000/auth/login -d "username=d@gmail.com&password=wrong"
   ```
3. In Grafana → **Explore**:
   - **Loki**: `{service_name="bastet-backend"}` should show `Bastet backend started`, `Login succeeded ...`, `Login failed | reason=wrong_password ...`.
   - **Tempo**: Search → Service Name `bastet-backend` should show `POST /auth/login` traces, each with its SQL queries as child spans.
   - **Prometheus**: `sum by (http_target, http_status_code) (http_server_duration_milliseconds_count)` shows requests per route and status.

Logs are batched, so allow ~5 seconds; metrics take up to 60 seconds.

---

## Production setup (Grafana Cloud)

Nothing extra to deploy on Render. This works with both the current native Python runtime and the future Docker runtime ([RENDER_DOCKER_DEPLOY.md](RENDER_DOCKER_DEPLOY.md)).

1. Create a free account at <https://grafana.com/auth/sign-up>. It creates a **stack** (pick the region closest to your Render region, e.g. EU).
2. In the Grafana Cloud Portal open your stack → **OpenTelemetry** tile → **Configure**.
3. Generate a token. The page shows the values to copy:
   - `OTEL_EXPORTER_OTLP_ENDPOINT`, like `https://otlp-gateway-prod-eu-west-2.grafana.net/otlp`
   - `OTEL_EXPORTER_OTLP_HEADERS`, like `Authorization=Basic%20<base64 instance-id:token>` (a plain space after `Basic` also works)
4. In Render → `bastet-backend` → **Environment**, set those two variables plus `ENVIRONMENT=production`. Render doesn't apply `backend/render.yaml` to this service, so without it production data is tagged `local`.
5. Redeploy and check the Render logs for `Telemetry enabled | endpoint=otlp-gateway-...`.
6. In Grafana Cloud → **Explore** (or **Application Observability**, which builds RED dashboards from the traces automatically), select `service_name="bastet-backend"`.

Keep the Grafana Cloud token **only in Render**, not in `backend/.env`, so local runs never send data to the production stack.

To turn telemetry off, delete `OTEL_EXPORTER_OTLP_ENDPOINT` in Render and redeploy.

---

## Useful queries

**Loki (LogQL)**

```logql
{service_name="bastet-backend"}                                    # everything
{service_name="bastet-backend"} | detected_level=~"warn|error"     # problems only
{service_name="bastet-backend", deployment_environment="production"}  # production only
{service_name="bastet-backend"} |= "Login failed"                  # failed logins
{service_name="bastet-backend"} |= "Treatment reset job"           # hourly background job
```

**Tempo (TraceQL)**

```traceql
{ resource.service.name = "bastet-backend" && duration > 500ms }   # slow requests
{ resource.service.name = "bastet-backend" && status = error }     # failed requests
```

**Prometheus (PromQL)**

```promql
# p95 latency per route over the last 5 minutes
histogram_quantile(0.95, sum by (le, http_target) (rate(http_server_duration_milliseconds_bucket[5m])))
```

Suggested Grafana Cloud alert (free): notify by email when `{service_name="bastet-backend", deployment_environment="production"} |= "Treatment reset job failed"` appears, or when the 5xx rate goes above 0.

---

## Logs that exist today

These are the "canary" events: if they show up, the whole pipeline works.

| Event | Level | Where |
|---|---|---|
| `Telemetry enabled \| ...` / `Telemetry disabled \| ...` | INFO | `app/core/telemetry.py` |
| `Bastet backend started \| environment=...` | INFO | `app/main.py` (lifespan) |
| `Staff account registered \| user_id=...` | INFO | `app/routers/auth_router.py` |
| `Login succeeded \| user_id=... role=... shelter_id=...` | INFO | `app/routers/auth_router.py` |
| `Login failed \| reason=unknown_email\|wrong_password\|inactive_account` | WARNING | `app/routers/auth_router.py` |
| `Magic link requested \| adoptant_id=...` | INFO | `app/services/adoptant_auth_service.py` |
| `Magic link rejected \| reason=unknown_token\|expired` | WARNING | `app/services/adoptant_auth_service.py` |
| `Adoptant signed in via magic link \| adoptant_id=...` | INFO | `app/services/adoptant_auth_service.py` |
| `Treatment reset job finished \| checked=... reset=...` | INFO | `app/jobs/treatment_reset_job.py` (hourly) |
| `Treatment reset job failed` (with stack trace) | ERROR | `app/jobs/treatment_reset_job.py` |
| `Queueing email \| subject=... recipient_count=...` | INFO | `app/core/email/email_senders.py` |
| `Provinces updated successfully` / `Error fetching provinces` | INFO / ERROR | `app/services/geo_service.py` |

## Adding new logs

Use the standard library logger; it is exported automatically:

```python
import logging

logger = logging.getLogger(__name__)

logger.info("Animal adopted | animal_id=%s shelter_id=%s", animal.id, shelter.id)
```

- Format: `What happened | key=value key=value`, so lines are easy to filter in Loki.
- Use `%s` placeholders, not f-strings (formatting is skipped when the level is disabled).
- Log **IDs only**. Never emails, names, phone numbers, tokens, passwords or full URLs with query strings.
- `logger.exception(...)` inside an `except` block attaches the stack trace.

## Configuration reference

| Variable | Default | Description |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty (disabled) | Base OTLP/HTTP URL; `/v1/traces`, `/v1/metrics`, `/v1/logs` are appended |
| `OTEL_EXPORTER_OTLP_HEADERS` | empty | Comma-separated `key=value` headers, e.g. Grafana Cloud's `Authorization=Basic%20...` |
| `OTEL_SERVICE_NAME` | `bastet-backend` | `service.name` on every signal |
| `ENVIRONMENT` | `local` | `deployment.environment` on every signal; `production` on Render |

## Troubleshooting

- **No `Telemetry enabled` line:** `OTEL_EXPORTER_OTLP_ENDPOINT` isn't reaching the process. In Docker, check `docker compose exec backend env | grep OTEL`.
- **`Failed to export ... 401/403` in the app logs:** wrong or expired Grafana Cloud token; regenerate it on the OpenTelemetry tile.
- **`Failed to export ... connection refused` locally:** the `otel-lgtm` container isn't running, or you started the backend without the telemetry compose file.
- **Logs show up but traces don't:** traces are only created for HTTP requests (not `/`). Make a real API call.
