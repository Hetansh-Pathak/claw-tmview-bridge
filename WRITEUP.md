# TMview Live Data Bridge: write-up

Hetansh Pathak · CSPIT, CHARUSAT University · 4 December 2026

**Live:** https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/search?q=nike&page=1 ·
https://fn0u0sjrre.execute-api.ap-southeast-2.amazonaws.com/health · **Code:**
https://github.com/Hetansh-Pathak/claw-tmview-bridge (also attached as a zip)

**Status, plainly:** `/health` works through a rotating proxy pool. `/search` sends the live
TMview request through the proxy on every call, but TMview's firewall rejects it. I chose not
to disguise my client to get past that firewall (section b), so `/search` returns an honest
502 with TMview's support ID, the egress IP and the time, not trade marks.

## a. How I found the data endpoint

I searched `nike` on TMview with DevTools → Network (Fetch/XHR) open. The page is an Angular
shell; the results come from a separate JSON call (filter panels and thumbnails are others):

```
POST https://www.tmdn.org/tmview/api/search/results?translate=true
Accept: application/json
Content-Type: application/json; charset=utf-8
{"page":"1","pageSize":"30","criteria":"C","basicSearch":"nike",
 "fields":["ST13","markImageURI","tmName","tmOffice","applicationNumber",
           "applicationDate","tradeMarkStatus","niceClass","applicantName"]}
→ {"tradeMarks":[{"ST13":"CR500002002000163","tmName":"NIKE","tmOffice":"CR",…}],
   "page":1,"totalPages":534,"totalResults":15997}
```

`criteria:"C"` is "Contains"; `page`/`pageSize` are strings, as the app sends them; changing
the page in the URL showed the same call with `"page":"2"`. The browser also carried cookies:
`session_id`, `traefik_persistence`/`sticky-cookie` (load balancer) and `TS0…` (F5 BIG-IP).
My server sends this same request (asking only for the fields it returns) with an identifying
`User-Agent`, after one `GET /tmview/` per proxy for the session cookies, reused for 10 minutes.

## b. What broke first, and where I stopped

1. A bare server POST got **HTTP 200 with an HTML "Request Rejected … support ID" page** from
   the F5 firewall, not JSON. So the status code can't be trusted: the client detects that
   page and reports `upstream_blocked`.
2. I then did what a browser does: load `/tmview/` first, search with that session. The page
   loaded; the search was still rejected (support ID 2174310248258569366), **from the same
   home connection on which my browser had just received results**. The firewall judges the
   client, not the IP, so a proxy alone cannot fix it.
3. The remaining step was to disguise the script as a browser. Before that I read the terms
   TMview links to ([EUIPO legal notice](https://www.euipn.org/en/info/legal-notices)):
   access is "for consultation"; EUIPO opts out of text and data mining and web scraping
   by bots or other automated processes (Art. 4(3) Directive (EU) 2019/790,
   `TDM-RESERVATION: 1`); the research allowance requires respecting its security measures;
   extracting substantial parts is forbidden. The firewall is such a measure, so I stopped
   there. The bridge still makes the real request honestly, once per call, and shows the
   result. If Claw holds EUIPO's permission, only `tmview.py` would change.

Smaller fixes: `applicantName` is a list (joined with "; "), `niceClass` can be missing
(`[]`), dates arrive as `2002-01-10T12:00:00.000Z` (returned as `2002-01-10`).

## c. Proxy

Webshare's free plan: 10 static datacenter proxies, chosen because each keeps one exit IP, so
the IP I report is provably the one TMview saw (a provider's rotating gateway can switch IP
between two connections), and it needed no card. **Rotation:** round robin with a random start per Lambda
container; each inbound request uses ONE proxy for the session GET, the search and the IP echo
(`api.ipify.org`, fallback `icanhazip.com`); the next request moves on. A proxy that fails to
connect rests 60 s and the request tries one other proxy. Nothing else is retried: not a
firewall block (another IP gets the same answer), not a 429 (rotating around a rate limit is
dodging it; we return 503 + `Retry-After`), not a 5xx. With no proxy the service refuses to
call TMview at all. **Evidence:** three calls in a row to the deployed `/health` left AWS from
`191.96.254.138`, `198.46.161.42` and `64.137.10.153`. The same search sent direct from home
(egress `152.59.x.x`) and via the pool (egress `104.164.49.38`) was rejected the same way
(support IDs …258569366 and …264530129): the block is about the client, not the IP.

## d. Deployment and secrets

AWS Lambda (Python 3.13, arm64, standard library only) behind an API Gateway HTTP API,
defined in `template.yaml` (SAM), in ap-southeast-2 (the one region my new AWS account allows;
eu-central-1 would sit nearer TMview). The proxy list lives in
**Secrets Manager**; the function's role may read only that secret, once per container.
Nothing secret is in the repo (`.env`, `proxies*.txt` git-ignored) or in plain environment
variables; logs show a proxy only as `host:port` (checked in CloudWatch after deploying). Politeness in layers: API Gateway throttle
(2 req/s, burst 5), ≥1 s between TMview requests per instance, one attempt per call, page
size 30 like the UI, only needed fields, gzip, session reuse. Logs keep no query text or
results; 7-day retention.

## e. Limitations, and what I would do next

- `/search` **returns no results**, for the reason in b. The mapping, pagination and response
  shape are built and unit-tested against TMview's real field names (seen in my browser), but
  not proven end to end from the server. That is the main gap.
- Next, the legitimate routes: ask EUIPO for permission, or use EUIPO's official Trademark
  search API for EU marks (OAuth, approval-gated; it does not cover the national registers).
- The 1 s gap is per instance, not global: a shared token bucket would fix that.
- Datacenter proxies; each search spends one extra IP-echo call (cacheable for static proxies).
- No live test in CI on purpose (it would send requests to TMview on every push); GitHub
  Actions runs the 35 unit tests (fake transports, synthetic rows) on Python 3.11 to 3.13.
