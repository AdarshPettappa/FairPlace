# Deploy FairPlace from GitHub

FairPlace now has a production entry point, persistent jobs, bounded caches,
hostname/HTTPS checks, and request limits. This deployment supports a **small public
research demo on one instance**, with one analysis worker and four road-download
workers. It is not a horizontally scaled service or an operational food-service system.

GitHub stores the code and runs CI. The Flask backend needs a Python/container host;
GitHub Pages can host static files but cannot run this application.

## 1. Review the repository before publishing

The Git root is `EECS598`; the application is in `fairplace/`. The configured remote
is `https://github.com/AdarshPettappa/FairPlace.git`.

Review changes before committing. Include the Python modules, `static/`, inventory,
generated research report/results, study snapshots needed by tests, requirements,
Dockerfile, this guide, and `.github/workflows/checks.yml`. Do not add dependency
folders, runtime databases, worker locks, or downloaded cache files. Study archives
are research evidence, separate from disposable runtime caches.

The existing `.env` is tracked at the user's earlier request. Production does not
load it, and the Docker build excludes it. Before making a repository public,
review that credential explicitly; move secrets into hosting settings and rotate
any key that was publicly exposed. This preparation does not change the existing
Git tracking preference, create a commit, or push to the remote.

## 2. Check the build

The GitHub workflow runs Python tests, browser component tests, the real-server
restart check, and a container build. It requires no real Census key or external
data downloads for the application tests. The container build installs packages.

Local commands from `fairplace/`:

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
npm.cmd install --prefix .test-deps --no-save --ignore-scripts linkedom@0.18.12
node --test tests/components.test.cjs
python tests/probe_production.py
```

The production probe launches its own Waitress process on a temporary loopback
port, recovers an interrupted synthetic job, runs an API analysis, restarts the
server, verifies identical persisted results and signed tokens, and checks limits.
Its temporary HTTP exception is confined to that test; public HTTPS stays required.

## 3. Create the hosted service

Choose a host supporting a long-running container and persistent disk. Use:

| Setting | Value |
|---|---|
| Repository directory / Docker build context | `fairplace` |
| Dockerfile | `fairplace/Dockerfile` from repo root; `Dockerfile` within that context |
| Native Python alternative | Install `requirements.txt`; run `python serve.py` from `fairplace/` |
| Instance count | **1**; no extra WSGI processes or replicas |
| Internal port | `8080`, or the platform's `PORT` |
| Health path | `/api/health` using an allowed Host header |
| Persistent disk mount | `/var/lib/fairplace` |
| Disk capacity | Allow at least 5 GB for caches, SQLite/WAL, and operating headroom |
| Container user | UID/GID `10001`; the mounted path must be writable by that user |

The Dockerfile runs as a non-root user, installs only runtime dependencies, and
ships the prebuilt research report. No key is baked into the image. A named Docker
volume inherits the image directory ownership; a host bind mount may need its
ownership set before launch. An ephemeral filesystem does not preserve results.

If starting from the Git root locally:

```powershell
docker build -t fairplace:local fairplace
```

Connect the chosen hosting service to the GitHub repository and select the branch
to deploy. Enable deployment only after its CI checks pass. Hosting charges and
public deployment are separate steps to review with the user.

## 4. Set runtime configuration

Use the hosting platform's environment/secret settings. `deployment.env.example`
contains field names and deliberately unusable placeholders.

| Variable | Required value |
|---|---|
| `FAIRPLACE_ENV` | `production` |
| `FAIRPLACE_ALLOWED_HOSTS` | Exact public hostname(s), comma-separated; no scheme, port, or wildcard |
| `FAIRPLACE_SECRET` | A random stable signing secret, at least 32 characters |
| `CENSUS_API_KEY` | Saved as a hosting secret for live US analyses |
| `FAIRPLACE_DATA_DIR` | `/var/lib/fairplace`, on the persistent mount |
| `PORT` | Usually supplied by the host; otherwise `8080` |

Generate the signing secret locally with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep the signing secret stable across restarts. Rotating it invalidates existing
area tokens. Without a Census key, the example and research report still work;
live US analyses show a setup error. Production never reads a checked-in `.env`.

## 5. Configure HTTPS and the reverse proxy

Let the host terminate HTTPS. Preserve the public Host header and forward the
original client address and protocol. Set:

```text
FAIRPLACE_TRUSTED_PROXY=<actual proxy peer IP>
FAIRPLACE_PROXY_COUNT=1
```

Waitress trusts `X-Forwarded-For`, `X-Forwarded-Proto`, and `X-Forwarded-Host` only
from that configured peer. Adjust the count for the actual proxy chain; do not
enable a second ProxyFix layer.

Some platforms do not publish stable proxy addresses. Only when their network
restricts the application port to the hosting proxy, use both:

```text
FAIRPLACE_TRUSTED_PROXY=*
FAIRPLACE_PRIVATE_INGRESS=1
```

The flag is an explicit assertion, not a firewall. Never use wildcard trust on a
port reachable directly by arbitrary clients: they could spoof client addresses
and HTTPS headers. Choose exact trust or proxy-only ingress first. Leave
`FAIRPLACE_REQUIRE_HTTPS` at its default `1`. A loopback-only `/api/health` check
may use HTTP; public requests still require HTTPS. Docker health checks set the
configured Host header and use this local readiness exception.

## 6. What persists and what is limited

* SQLite stores job inputs, progress, results, and request counters in the data
  directory. On startup, queued/running jobs resume through the one analysis worker.
  Downloads already cached can be reused; interrupted parsing or routing is rerun.
  Requested cancellations are honored. OS locking rejects a second process using
  the same data directory; it does not coordinate separate volumes or replicas.
* Terminal jobs expire 24 hours after their last status/result write. Storage
  retains at most 100 jobs and 128 MB of serialized job payloads, with a 16 MB
  per-job cap. Old completed/failed/cancelled jobs are evicted first. SQLite file
  pages and WAL add disk overhead beyond those logical payload limits.
* Road cache: 1 GB; prepared matrices: 256 MB; population rasters: 256 MB; other
  public-data JSON: 128 MB. Road/prepared/population expiry stays 23–24 hours.
  The generic JSON cache has its existing per-source TTL and evicts oldest files.
* Per client per minute: 240 API requests, 6 area searches, and 12 POST requests.
  Global limits: 60 area searches and 30 newly admitted jobs per minute. At most
  two searches use HTTP threads at once, and at most three analyses/preparations
  are queued/running. Exceeding a request limit returns 429 with `Retry-After`.
  Health checks bypass rate limits. Counters survive restarts and are bounded;
  client addresses are stored as keyed hashes rather than raw IP addresses.

Job IDs act as unguessable access links; there are no user accounts or private
workspaces. Use public, source-documented facility data only. This is a limited
research demo, not a service for uploading confidential household information.
External public APIs can still be slow, unavailable, or incomplete. Request limits
do not guarantee availability during an attack or replace hosting-level controls.

## 7. Verify the hosted service

1. Open the HTTPS URL, Blog, and `/research/dearborn/`; verify the report downloads.
2. Run the synthetic example and export JSON/CSV.
3. Restart the hosted service, then use the same result URL to confirm persistence.
4. Check `/api/health`: `persistent_jobs` and `request_limits` should be true.
5. Confirm the proxy reports distinct client addresses correctly and direct ingress
   is blocked. Verify plain HTTP redirects at the proxy or is rejected by the app.
6. Run one small live area with the hosted key, checking inventory, progress, and
   the 4-worker road-download limit. Preload the presentation area before a demo.
7. Back up the SQLite database using SQLite's backup API and back up the data volume;
   do not copy only the main database while ignoring an active WAL. Monitor errors,
   queue capacity, disk usage, restarts, and provider failures through hosting logs.

Scale beyond this design by moving jobs and admission control to a shared queue,
using a shared result store and coordinated provider limits, and adding load tests.
Do not simply increase WSGI process count or deploy multiple replicas.

## References

* [Flask production deployment](https://flask.palletsprojects.com/en/stable/deploying/)
* [Flask and Waitress](https://flask.palletsprojects.com/en/stable/deploying/waitress/)
* [Waitress proxy arguments](https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html)
* [GitHub Pages is static hosting](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)
