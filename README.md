# TMview Live Data Bridge

[![tests](https://github.com/Hetansh-Pathak/claw-tmview-bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/Hetansh-Pathak/claw-tmview-bridge/actions/workflows/tests.yml)

A small API that serves **live** trade mark search results from
[TMview](https://www.tmdn.org/tmview/) as JSON. Every call fetches from TMview at that
moment, and every outbound request leaves through a **rotating proxy pool**: never
from the cloud provider's own IP.

| Endpoint | What it does |
|---|---|
| `GET /search?q=<term>&page=<n>` | Live TMview search ("contains" match), 30 rows a page, `page` defaults to 1 |
| `GET /health` | `{"status": "ok", "egress_ip": "<proxy exit IP>"}`, found through the same proxy path (does not call TMview) |

**Live (AWS, ap-southeast-2):**
- https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/health
- https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/search?q=nike&page=1

> **Status.** `/health` works through the proxy pool. `/search` sends the real TMview request
> live on every call, but TMview's firewall (F5) rejects requests that do not come from its own
> web app, and EUIPO's terms opt out of scraping by automated tools. This bridge does not
> disguise itself to get past that, so today `/search` answers with the rejection (below), not
> results. The full reasoning is in [`WRITEUP.md`](WRITEUP.md), section b.

## Quick start (about 2 minutes, no accounts needed)

You need Python 3.11 or newer and nothing else: the code uses only the standard library,
so there is no `pip install`.

**1. Try the deployed service** (no download):
```
curl https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/health
curl "https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/search?q=nike&page=1"
```
Or open the two links above in a browser.

**2. Get the code and run the tests** (they never call TMview):
```
git clone https://github.com/Hetansh-Pathak/claw-tmview-bridge.git
cd claw-tmview-bridge
python -m unittest discover -s tests -t .
```
Expected last line: `OK` (35 tests). On macOS and Linux use `python3` if `python` is not found.

**3. Run the service on your machine.** Without a proxy it refuses to call TMview (by design),
so for a quick try allow direct calls from your own IP:

Windows (PowerShell):
```powershell
$env:REQUIRE_PROXY="false"; python run_local.py
```
macOS / Linux:
```bash
REQUIRE_PROXY=false python3 run_local.py
```
Then open http://127.0.0.1:8000/health (shows your own public IP as `egress_ip`) and
http://127.0.0.1:8000/search?q=nike (one live request to TMview from your IP; today it shows
the firewall answer described above). Stop the server with Ctrl+C.

**4. With proxies** (as deployed): copy `env.example` to `.env`, put your proxy list in
`proxies.txt` (one per line, `host:port:user:pass` or `http://user:pass@host:port`; the file is
git-ignored), set `PROXY_FILE=proxies.txt` in `.env`, and run `python run_local.py`.
Each call to `/health` then shows the next proxy's exit IP.

## What the live endpoints return today

`GET /health` (three calls in a row, three proxy exit IPs):
```json
{"status": "ok", "egress_ip": "191.96.254.138"}
{"status": "ok", "egress_ip": "198.46.161.42"}
{"status": "ok", "egress_ip": "64.137.10.153"}
```

`GET /search?q=nike&page=1` (HTTP 502):
```json
{
  "query": "nike",
  "page": 1,
  "error": {
    "code": "upstream_blocked",
    "message": "TMview's firewall rejected the request (support ID 16866655629950193332). This bridge does not disguise its requests to get past it."
  },
  "egress_ip": "104.164.49.38",
  "fetched_live_at": "2026-12-04T09:45:00.494Z"
}
```

## The shape it returns when TMview answers

```
GET /search?q=nike&page=1
```
```json
{
  "query": "nike",
  "page": 1,
  "total_results": 15997,
  "count": 30,
  "results": [
    {
      "name": "NIKE",
      "office": "CR",
      "status": "Registered",
      "application_number": "2002-000163",
      "nice_classes": [9],
      "applicant": "NIKE INNOVATE C.V.",
      "application_date": "2002-01-10",
      "st13": "CR500002002000163",
      "source_url": "https://www.tmdn.org/tmdsview-cdc/trademark/data/CR500002002000163"
    }
  ],
  "egress_ip": "<proxy exit IP>",
  "fetched_live_at": "<ISO timestamp>"
}
```
(`results` shortened to one row. The values are what TMview's JSON held for "nike" in my
browser on 4 Dec 2026, mapped by `mapping.py`; this server has not received them itself.)

Errors are JSON too: `{"error": {"code": "...", "message": "..."}}`, plus `query`, `page`,
`egress_ip` and `fetched_live_at` when a live TMview attempt was made. Statuses: 400 (bad
input), 502 (TMview unreachable or its firewall rejected us), 503 (no proxy configured,
or TMview rate limited us: with `Retry-After`).

## How it works

```
caller ─► API Gateway (2 req/s, burst 5) ─► Lambda
                                              │ picks ONE proxy (round robin)
                                              ├─► GET  tmdn.org/tmview/            (once per proxy per 10 min: session cookies)
                                              ├─► POST tmdn.org/tmview/api/search/results?translate=true   (≥1 s apart)
                                              └─► GET  api.ipify.org               (same proxy → egress_ip)
```

* **The data endpoint.** The TMview page is an Angular app; the results come from a
  separate JSON call, `POST /tmview/api/search/results?translate=true`, found in the
  browser's Network tab. `src/tmview_bridge/tmview.py` makes that same call.
* **One proxy per request.** Session priming, the search and the IP echo all go through
  the same proxy, so `egress_ip` is the IP TMview really saw. The next request uses the
  next proxy (rotation). A failed proxy is skipped for 60 s.
* **Retries are limited.** At most one retry, through a different proxy, and only when the
  proxy itself failed to connect. A firewall block is not retried (it judges the client,
  not the IP, so another IP gets the same answer). A 429 is never retried through another
  IP (that would dodge TMview's rate limit): we answer 503 with `Retry-After`. 5xx from
  TMview is not retried either.
* **Fails closed.** With no proxy configured the service refuses to call TMview.
* **Nothing is cached or stored.** Results go straight from TMview to the caller.
  Logs hold only route, status, timing, row count and the proxy's host, never the query
  text or the results.

## Configuration

Everything is an environment variable; see [`env.example`](env.example).

| Variable | Default | Meaning |
|---|---|---|
| `PROXY_URLS` / `PROXY_FILE` / `PROXY_SECRET_ID` | none | The proxy list: inline, a git-ignored file, or a Secrets Manager secret (AWS) |
| `PROXY_ROTATION` | `round_robin` | or `random` |
| `REQUIRE_PROXY` | `true` | refuse to call TMview without a proxy |
| `PROXY_COOLDOWN_SECONDS` / `MAX_ATTEMPTS` | `60` / `2` | skip a failed proxy; proxies tried per request |
| `TMVIEW_MIN_INTERVAL_SECONDS` | `1.0` | minimum gap between two TMview requests from one instance |
| `TMVIEW_TIMEOUT_SECONDS` | `20` | per outbound request |
| `TMVIEW_PRIME_SESSION` / `TMVIEW_SESSION_TTL_SECONDS` | `true` / `600` | load the TMview page once per proxy and reuse its cookies |
| `TMVIEW_USER_AGENT` / `TMVIEW_EXTRA_HEADERS` | identifying UA / none | request headers |
| `TMVIEW_PAGE_SIZE` / `MAX_PAGE` | `30` / `1000` | page size sent to TMview; highest page accepted |

Proxy entries can be `http://user:pass@host:port` or `host:port:user:pass` (the format
proxy providers' download lists use).

## Run it locally

See [Quick start](#quick-start-about-2-minutes-no-accounts-needed) above. Configuration errors
(for example a `PROXY_FILE` that does not exist) stop the server with one clear line. The
tests use fake transports and synthetic rows: they never call TMview. GitHub Actions runs
them on Python 3.11, 3.12 and 3.13 on every push.

## Deploy to AWS (Lambda + API Gateway)

Needs the AWS CLI and AWS SAM CLI, signed in to your AWS account.

```powershell
# 1. Put the proxy list in Secrets Manager (from the git-ignored file; it never enters the repo)
aws secretsmanager create-secret --region ap-southeast-2 --name tmview-bridge/proxies --secret-string file://proxies.txt

# 2. Deploy (prints ApiUrl, SearchExample and HealthUrl)
sam deploy --region ap-southeast-2 --stack-name tmview-bridge --resolve-s3 --capabilities CAPABILITY_IAM --parameter-overrides ProxySecretArn=<ARN printed by step 1>
```

`template.yaml` creates the HTTP API (rate limited), the function (Python 3.13, arm64,
29 s timeout), a role that may read only that one secret, and a 7-day log group.
Any region works. Mine is `ap-southeast-2` because my new AWS account allows only that one;
`eu-central-1` would be closer to TMview's servers in the EU.

## Layout

```
src/tmview_bridge/
  tmview.py      the TMview request (URL, headers, body), firewall-page detection
  service.py     /search and /health: proxy choice, retry rules, egress IP
  proxy.py       proxy pool, rotation, cooldown, credential masking
  transport.py   urllib through one proxy, one cookie jar per proxy
  mapping.py     TMview JSON -> response shape
  api.py         routing and input validation
  aws_lambda.py  Lambda handler, proxy list from Secrets Manager
  server.py      local server
tests/           unit tests (fake transports, synthetic rows; no network)
template.yaml    AWS SAM template
.github/workflows/tests.yml  runs the tests on every push
scripts/evidence.py  direct vs proxy comparison for the write-up (a few requests)
```
