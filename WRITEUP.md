# TMview Live Data Bridge: write-up

> Lines marked ⟨TO FILL⟩ are filled in only after the live test; nothing here is claimed before it is checked.

**Live:** `⟨TO FILL: https://…/search?q=nike&page=1⟩` · `⟨TO FILL: https://…/health⟩` · Code: `⟨TO FILL: GitHub link⟩`

## a. How I found the data endpoint

I opened TMview, searched `nike`, and watched DevTools → Network (Fetch/XHR). The page
itself is an Angular shell; the results arrive from a separate JSON call (the filter
panels and thumbnails are other calls beside it):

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

`criteria: "C"` is the "Contains" option; `page`/`pageSize` are sent as strings, as the app
does; changing `page` in the page's URL showed the same call with `"page":"2"`. My server
sends the same request, asking only for the fields it returns, plus `User-Agent`,
`Accept-Language` and `Accept-Encoding: gzip`. Cookies: the browser carried `session_id`,
`traefik_persistence`/`sticky-cookie` (load-balancer stickiness) and `TS0…` cookies (F5
BIG-IP firewall). My server gets them the way a browser does, one `GET /tmview/` per
proxy, and reuses that proxy's cookie jar for 10 minutes. No login, token or captcha
is involved; all data is public.

## b. What broke first and how I fixed it

A bare server-side POST (no cookies, Python's default User-Agent) came back **HTTP 200
with an HTML "Request Rejected … support ID" page** from TMview's F5 firewall, not JSON.
Two lessons: the status code cannot be trusted, so the client detects that page and
treats it as "blocked" (retry once on a different proxy, else 502). Next I did what a
browser does: load `/tmview/` first, then search with that session's cookies. The page
loaded, but the search was still rejected (support ID 2174310248258569366), from the same
home connection on which my browser had just received results. So the firewall judges the
client, not the IP: a proxy alone cannot fix it. ⟨TO FILL: decision and why⟩. Smaller fixes: `applicantName` is a list (joined with "; "), `niceClass` is
sometimes missing (→ `[]`), dates come as `2002-01-10T12:00:00.000Z` (→ `2002-01-10`).

## c. Proxy

⟨TO FILL: provider and plan⟩: a list of static exit IPs, chosen because each proxy keeps
one IP, so the IP I report is provably the one TMview saw. **Rotation:** round robin over
the pool with a random start per Lambda container; each inbound request uses ONE proxy
for the session GET, the search and the IP echo (`api.ipify.org`, fallback
`icanhazip.com`), and the next request moves on. A failing proxy rests 60 s. One retry
at most, on a different proxy, only for proxy failures or firewall blocks. I deliberately
do **not** rotate around a 429: that would be dodging TMview's rate limit, so the API
returns 503 with `Retry-After`. With no proxy the service refuses to call TMview at all.
**Evidence:** ⟨TO FILL: three `/health` calls showing different exit IPs; the same
search direct vs via proxy from `scripts/evidence.py`; Lambda's own IP vs `egress_ip`⟩.

## d. Deployment and secrets

AWS Lambda (Python 3.13, arm64, standard library only) behind an API Gateway HTTP API,
defined in `template.yaml` (SAM), region eu-central-1 (close to TMview). The proxy list
lives in **Secrets Manager**; the function's role may read only that one secret, and
reads it once per container. Nothing secret is in the repo (`.env` and `proxies*.txt`
are git-ignored) or in plain environment variables, and logs show a proxy only as
`host:port`. Politeness is enforced in layers: API Gateway throttle (2 req/s, burst 5),
at least 1 s between TMview requests per instance, page size 30 like the UI, only the
needed fields, gzip, and session reuse. Logs keep no query text or results (7-day retention).

## e. Limitations and what I would do next

- The 1 s gap is per Lambda instance, not global; next: a shared token bucket
  (DynamoDB) or reserved concurrency of 1–2 (new AWS accounts cannot reserve any).
- Datacenter proxies may be blocked by TMview's firewall later; I would add a
  residential pool behind the same interface and watch the block rate.
- Each search costs one extra IP-echo call; with static proxies it could be cached per proxy.
- The session priming depends on TMview's current cookie behaviour and could change.
- Only the "Contains" search, no filters or sorting; `MAX_PAGE` is 1000.
- No live test in CI on purpose (it would hit TMview on every push); the 34 unit tests
  use fake transports and synthetic rows.
- ⟨TO FILL: anything not finished⟩
