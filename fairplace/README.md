# FairPlace

A local, guided website for exploring new community food-distribution locations.
Enter an area, confirm its boundary, choose a site budget and access priority,
and compare the resulting recommendations on a map.

## Run

For a hosted service, see [DEPLOYMENT.md](DEPLOYMENT.md). Production runs with
`python serve.py`, explicit allowed hosts and a stable secret, one persistent
analysis worker, and SQLite-backed jobs. The Dockerfile and GitHub CI workflow
are included. `python app.py` retains the local-only development workflow below.

Requires Python 3.10+ and Flask. No Node build or paid service is required.
The example works without an account or API key. Live population data requires
a **free Census API key**; current Census requests without a key redirect to a
"Missing Key" page.

```powershell
cd C:\Users\padarsh\EECS598\fairplace
python -m pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5050**. If Flask is already installed, skip installation.
The server deliberately binds to loopback and is intended for local use.
Set `PORT` to change the port. Do not expose this development server publicly.

To enable live analysis, request a free key at
https://api.census.gov/data/key_signup.html and set it in the shell before startup:

```powershell
$env:CENSUS_API_KEY = "your-census-key"
python app.py
```

You can also save `CENSUS_API_KEY=your-key` in the local `.env` file. Both launchers
load this file automatically; an existing environment variable takes precedence.
The `.env` file can be tracked by Git. Keys are not returned to the browser or
included in analysis exports. Cache filenames hash request parameters. Do not
commit API keys. Without a key, live area search and boundary preview still work,
and the website explains the missing setup before submitting an analysis.

Alternatively, run `python start_local.py` and enter the key at the masked prompt.
This launcher changes to the correct project folder and, when no saved or
environment key is available, prompts for a key kept only in the running process.
Press Enter without a key to use example mode.

## Two explicit data modes

**Explore example** runs offline using a deterministic synthetic dataset in an
illustrative Ann Arbor boundary. Every population, facility, boundary, and travel
estimate in this mode is synthetic. It demonstrates the entire analysis flow;
it does not make real Ann Arbor recommendations. Example times are haversine
distance × 1.35 / assumed speed + a 2-minute access allowance.

**Find area** searches worldwide boundaries with Nominatim on explicit submission only. International analysis is experimental and depends on country population-grid coverage, road coverage, and existing-service inventories.
Select a result to confirm its actual boundary. The US pipeline retrieves:

- 2024 ACS 5-year population (`B01003_001E`) and household vehicle ownership
  (`B08201_001E`, `B08201_002E`). No vehicle ownership is not an individual travel-mode assignment.
- Matching 2024 TIGERweb tract representative coordinates. Only tracts whose
  representative points lie inside the chosen polygon are included. Full tract
  populations are used; these are not exact clipped municipal populations.
- OpenStreetMap roads, food-bank/pantry/soup-kitchen listings, and candidate
  libraries, community centers, town halls, and places of worship. All listings
  and candidate availability remain unverified.

Live errors are shown to the user. Live analysis never falls back to synthetic
data. If no existing food-assistance facilities are mapped, it stops rather than
fabricating a baseline. Public directories can be incomplete: this is a research
pilot, not an operational site inventory.

### Selected Ann Arbor existing-service inventory

`data/inventory/ann_arbor_services.json` adds seven geocoded programs from the
Food Gatherers directory and linked operator websites, reviewed December 2, 2026:
Back Door Food Pantry, St. Andrews' breakfast program, Trinity Lutheran's food
distribution, Bryant Community Center, Packard Health Main and West, and the
University of Michigan Maize & Blue Cupboard. This is a selected, source-documented
inventory, not a complete inventory or a field survey.

The live baseline now models **grocery pickup**. Five directory locations can
contribute to it. St. Andrews' prepared meals and the university-restricted
cupboard are shown for context but excluded from general-population access.
Bryant access is credited only to Washtenaw County tract IDs (prefix `26161`).
Trinity's unspecified eligibility is an explicit public-access assumption;
periodic schedules, household visit limits, and capacity are not optimized.

All seven appear under **Existing food services** after choosing the Ann Arbor
area, before road downloads or population requests. Source links, eligibility,
and baseline/context status are visible and included in JSON results. Directory
records supplement OSM listings, with nearby name/alias matching to remove
duplicates and prevent known service venues being suggested as new sites.

Six coordinates use Census address-range interpolation. Packard West uses an
OSM mapped-address lookup after Census returned no match. Neither method verifies
the pickup entrance. Geocoding provenance is retained per record. The opt-in
`python scripts/geocode_inventory.py --osm-fallback` helper skips records with
coordinates and resolves outstanding public addresses one at a time; it does not
need or read a Census population API key.

The base map and fonts are optional online enhancements. Leaflet loads from
unpkg, map tiles from OpenStreetMap, and fonts from Google Fonts. A local SVG
geographic schematic and system fonts remain available offline. Search, Census,
and road-network downloads require internet access. Browser tile-provider
traffic is distinct from the server's public-data requests.

## Models and routing

- **Average-time baseline:** exact population-weighted p-median over the retained candidates.
- **Your chosen priority:** exact minimization of `(1 - lambda) mean + lambda CVaR_0.9`.
  The weighted CVaR includes fractional population mass at the tail cutoff.
- **Coverage baseline:** greedy incremental coverage, ties broken by mean travel time.

New sites supplement existing sites. Every resident point uses the nearest
available modeled site. All models use identical demand, facilities, and matrices.
Assignments and metrics are included in JSON exports. CSV exports include the
selected sites for all three models, data mode, and verification status.

Live routing uses directed OSM road graphs and Dijkstra shortest paths. Driving
respects mapped one-way restrictions and uses numeric posted speeds when
available, otherwise documented highway-class assumptions in `providers.py`.
Walking uses 4.8 km/h and its own network. Both include straight-line connectors
from representative points/facilities to their nearest network node, at walking
speed. Snaps over 2 km fail explicitly. Buffered road downloads allow routes to
cross the study boundary. This simplified router does not model turn restrictions,
traffic, transit, elevation, service hours, or capacity.

Unreachable routes and trips of 240+ minutes receive an explicit 240-minute
optimization penalty. The comparison reports the affected population; metrics
that include such penalties must not be interpreted as observed travel times.
Vehicle-access group comparisons use a fixed 15% no-vehicle-household cutoff.

## Scope and runtime

This initial implementation supports boundary bounding boxes up to 2,500 km²
and 180 tract demand points. More than 16 mapped candidates are reduced to a
deterministic geographically spread subset, which is disclosed in the results.
The optimizer enumerates combinations for budgets 1, 2, 3, or 5. Its exactness
applies only to that subset. Exhaustive enumeration keeps this pilot inspectable
and avoids a solver dependency; a larger production study should replace it
with an integer solver and stronger candidate selection.

Analyses run on a single background worker, with up to three queued/running
jobs. Results are retained in bounded process memory (100 jobs) and reset when
the server restarts. Download JSON/CSV to preserve results. Public-data responses
are cached on disk in `data/cache` for one day, search results for seven days,
and road sections for 23-24 hours. Prepared demand/site travel matrices persist in
`data/cache/prepared` for 23-24 hours. Their keys include the selected area, travel
mode, routing source code, and the existing-service inventory. Changing the site
budget, equity priority, or coverage threshold reuses the same matrix. Changing
inventory/routing inputs invalidates it. Raw road downloads and prepared snapshots
carry separate freshness limits; results expose the snapshot creation time.
Road JSON files are capped at 1 GB (1,000,000,000 bytes), and prepared snapshots
at 256 MB (256,000,000 bytes). Each directory evicts its least recently used
entries when full. Each new road or prepared entry gets a fixed expiry of 24 hours
minus a uniformly random 0-1 hour jitter, stored in the file. Successful reads
update recency without changing that expiry. Older files without an expiry field
retain their original 24-hour TTL until replaced.
Oversized individual entries are used for the current request without being
cached. Limits cover these two caches, excluding diagnostics and other data caches.
`NOMINATIM_URL` and `OVERPASS_URL` replace the public providers.
Nominatim requests are serialized and limited to at most one per 1.1 seconds.
The live road provider defaults to Dresel's North America Overpass endpoint, using
native system certificate validation through `truststore`. Downloads use four
workers and the tested 13-section layout (three strips with 4, 4, and 5 sections).
Larger areas subdivide sections exceeding 0.06 × 0.06 degrees. The study-area
buffer is applied once, before splitting. All valid cached sections are loaded
first; missing sections download concurrently and are saved immediately. Walking
and driving use distinct cache keys. Cache files include timestamps and hashes;
invalid, stale, or incomplete responses are not reused.

Live progress reports cached/downloaded section counts. A download pass stops
after three consecutive completed-request failures or five minutes; already
running requests finish and save their results. Incomplete coverage produces
an explicit error explaining how many sections are saved; retrying the same area
resumes from those sections. The optimizer never receives a partial road download.
Setting `OVERPASS_URL` selects another compatible endpoint, retaining the same
four-worker/cache policy. Dresel permits at most four parallel queries per IP
and region, including a short cooldown for completed queries:
https://ovp.dresel.systems/en/faq.html. No parallel provider fallback is used.

The website starts preparation after area selection while users choose their
preferences. Mode changes stop superseded preparation at the next progress update,
preserving downloaded sections. Identical pending analyses share a task rather
than adding duplicate jobs to the one-worker queue. A cold new area still needs
an initial download from its provider; this work cannot be eliminated by caching.

Before a presentation, preload a supported area through the running server:

```powershell
python scripts/preload_area.py "Ann Arbor, Michigan" --mode drive
```

Prepared data, including travel matrices, persists across server restarts. Analysis
results themselves remain session-local. Loading a prepared snapshot avoids Census
requests, raw-road parsing, graph building, and routing for that run.

## Validation

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
```

Tests cover weighted CVaR, independent brute-force verification, efficiency/equity
differences, existing facilities, monotonicity, directed routing, polygon holes,
live-provider fixture integration, API validation, visible provider failures,
background jobs, exports, resumable road downloads, offline cache reuse, and
separate walking/driving caches. They do not claim public APIs are always available.

### Smaller downloads and cache diagnostic

`python tests/probe_cached_tiles.py` tests the VK Overpass endpoint using Windows'
native certificate validation (`truststore` must be installed). It divides the
same buffered Ann Arbor extent into 49 tiles, applies the routing buffer only once,
and makes one request at a time. Successful responses are saved immediately in
`data/cache/road-tiles`, so interrupted tests can resume without redownloading them.
Partial responses with server error remarks are not cached.
Road queries request a 30-second server execution budget, and the HTTP client
uses a 30-second network timeout. These are separate limits, not a guaranteed
30-second total wall-clock deadline. Adjusting only the execution budget preserves
valid previously cached road sections.

After downloading, the diagnostic reopens the cache and replays successful tiles
with networking explicitly forbidden. It verifies identical merged data and
reports cache hits, request counts, graph statistics, and sample routes. Results
are in `data/diagnostics/road-tiles-cached.json`. The test stops after three
consecutive failures or a five-minute budget; partial coverage is labeled.
This diagnostic does not switch the website's provider or enable partial-area
recommendations.

`python tests/probe_road_concurrency.py` compares one and two workers on the same
four small tiles. It runs phases in order 1, 2, 2, 1 with reversed tile order in
the second half. All 16 requests bypass local cache reads and have no automatic
retries; valid responses still update the cache. The report records observed
concurrency, successes/failures, wall time, and throughput in
`data/diagnostics/road-concurrency.json`. This small experiment cannot control
provider-side caching or changes in public-service load.

## Next research steps

The implemented MVP supports interactive area selection and deterministic model
comparisons. The proposal's uncertainty experiments, manually vetted inventories,
capacity constraints, finer-grained demand, and broad geographic validation remain
future research work for the general website. The separate Dearborn pilot below
now evaluates assumed uncertainty; it does not make operational robustness claims.

## Dearborn research pilot

The Detroit-area case study is Dearborn, selected for a clear municipal boundary,
geographic spread, tract data and a city-published food-assistance inventory.
Open `/research/dearborn/` or use the link in Blog to read the report and download
results. This is a separate frozen study; searching Dearborn in the planner still
uses the general website pipeline and does not automatically load the study inventory.

`data/studies/dearborn/protocol.json` records sources, selection rationale,
budgets 1/2/3/5, five equity weights, 15-minute coverage, fixed seed and 50
replicates for each of demand-only, travel-only and joint stress. Raw snapshots
retain matrices and source/code hashes. Analysis credits five geocoded,
source-documented services; an unconfirmed OSM food-bank listing is excluded.
One community-fridge address could not be reliably geocoded. Library branches
listed closed for renovation are screened before the 16-candidate reduction.
Other venues remain unapproved candidates. The selected inventory is incomplete.

Install research-only plotting dependencies with `requirements-study.txt`.
This machine also supports isolated dependencies in `.study-deps`.

```powershell
python scripts/prepare_dearborn_study.py
python scripts/run_dearborn_study.py
```

Preparation downloads public data and loads the existing local Census key; it
never overwrites a frozen mode snapshot. Preserve an old snapshot separately
before deliberately removing it to acquire refreshed inputs. The second command
is offline and writes HTML, CSV, JSON and charts under the study's `results/`.
Source inputs and protocol hashes must match. Result timestamps and measured
runtime vary; mathematical outputs reproduce with the same inputs and environment.

The suite includes 56 nominal comparisons, 120 stress summaries (2 modes x 3
stress types x 4 budgets x 5 weights), per-site selection frequencies, conservative
inventory and doubled low-vehicle-weight sensitivities. Frozen nominal selections
are evaluated against reoptimized decisions under the same perturbed inputs.
Ranges are analyst stress assumptions, not confidence intervals. A routing audit
found that one walking tract point representing 3,046 residents snapped to an
isolated golf-cart path. Walking graphs now exclude `golf=cartpath` unless explicit
`foot=yes/designated/permissive` access is mapped. The same point then connects to
a residential road about 78 m away using the existing straight-line connector
assumption. The corrected snapshot retains all 107,423 represented residents and
all 25 points have a modeled route to at least one site. Entrances, barriers, and
actual pedestrian access still require local confirmation.

Original snapshots and results are preserved in
`data/studies/dearborn/revisions/before-walking-correction`. The original diagnosis
and correction audit remain alongside the snapshots. Frozen walking OSM elements
are stored in `walk-road-elements.json.gz`; the correction reroutes the original
demand, candidates, and inventory against those same roads, with no new population
or road downloads. `python scripts/correct_dearborn_walk.py` is idempotent after
the correction. The acquisition script never overwrites existing snapshots.

`data/studies/dearborn/study-amendments.json` and the report document deviations
from the proposal: Dearborn replaces the proposed Washtenaw County case study at
the user's request; exhaustive enumeration replaces OR-Tools for the bounded
candidate subset; ACS population remains a demand proxy without USDA food-access
indicators; and the requested guided website replaces the proposed React dashboard.
Capacity and candidate permission remain unverified. The uncertainty checks are
stress evaluation, not a robust-optimization formulation or statistical guarantee.

## Sources and service policies

- https://www.census.gov/programs-surveys/acs/data/data-via-api.html
- https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_ACS2024/MapServer
- https://www.openstreetmap.org/copyright
- https://operations.osmfoundation.org/policies/nominatim/
- https://wiki.openstreetmap.org/wiki/Overpass_API
- https://operations.osmfoundation.org/policies/tiles/

The local application has no hosting charges or paid APIs. A future public
deployment needs appropriate hosting, provider capacity, authentication, and
persistent job infrastructure.


## International pilot

Worldwide search removes the US-only restriction. Results retain country metadata
and select the Dresel endpoint using Geofabrik continent-extract polygons, including
checks that the selected bounding box fits a single supported region. Areas crossing
the date line, polar areas, areas larger than 2,500 km?, and unsupported regions
are rejected. A successful search does not establish that a service inventory or
population grid exists: those are checked during preparation. Antarctica is not supported.

The US keeps ACS 2024 and TIGERweb. Other countries use WorldPop 2020 population
counts, constrained UN-adjusted ~1 km grids, release R2025A v1, CC BY 4.0. The exact
asset and year are exported. These are modeled historical populations, not current
census counts. Only positive finite cells whose centers fall inside the polygon are
included. Adjacent cells are aggregated into at most 180 groups, preserving modeled
population and choosing an actual populated cell as the representative. Boundary
inclusion and grouped locations are approximations. Missing household vehicle data
is null, and both vehicle-group comparisons remain unavailable rather than invented.

WorldPop assets are discovered through https://api.stac.worldpop.org/ and downloaded
only from its official data.worldpop.org assets. TIFF readers decode intersecting
tiles rather than loading entire countries into memory. Downloaded rasters have a
128 MB per-file limit and a separate 256 MB LRU disk cache with 23?24 hour jittered
expiry; large country files fail explicitly. The prepared snapshot and road cache
limits remain 256 MB and 1 GB respectively. Initial country-grid downloads can add
latency. The project-local `.deps` directory is loaded when present; install the
international dependencies using requirements.txt on another machine.

The optional **Add existing food-assistance sites** panel accepts a UTF-8 CSV under
50 KB with up to 50 existing services. Required columns are `name`, `latitude`,
`longitude`, and `source_url`. Optional `service_type` is `grocery_pickup` (default)
or `prepared_meals`; `access_group` is `general_public` (default) or `restricted`.
A public HTTP(S) source link and a location inside or immediately near the selected
area are required. Uploaded records are not independently verified. Meals and
restricted services remain context-only. Uploads supplement OSM listings and local
inventories, suppress duplicate candidate venues, and are included in signed area
state and prepared-cache keys. They do not create new candidate venues. A credible
before/after analysis still requires eligible existing grocery-pickup sites.

The international end-to-end pilot is `python tests/probe_international.py`; its
report is `data/diagnostics/international-oxford.json`. Unit tests also cover global
search, region selection, population units and clipping, aggregation conservation,
missing vehicle data, CSV validation, cache identity, and international routing.
One city passing does not validate all countries; local inventory and road checks
remain necessary for research or operational use.


## Full feature audit

Install the isolated DOM component-test dependency once:

```powershell
npm.cmd install --prefix .test-deps --no-save --ignore-scripts linkedom@0.18.12
```

With the local website running, refresh live-system checks in both travel modes:

```powershell
python tests/probe_website_smoke.py --mode drive
python tests/probe_website_smoke.py --mode walk
python tests/run_feature_audit.py
```

The runner executes all Python unit/integration tests, page/asset contracts, and
Node DOM component tests, then consolidates the dated live-system reports into
`data/diagnostics/feature-audit.json`. It does not claim that an earlier live run
was executed again. Public APIs are mocked in deterministic tests, while the live
checks use real Census, WorldPop, and OpenStreetMap data. The isolated `.test-deps`
folder is excluded from Git and is not part of the website runtime.

Coverage includes optimization and fractional-tail CVaR; geography and routing;
all 48 budget/mode/priority/threshold combinations; source inventories and CSV
validation; queue bounds, deduplication, preparation and cancellation; errors and
exports; cache integrity, TTL jitter, LRU limits and four-request concurrency;
worldwide search, population-grid clipping/aggregation and missing vehicle data;
page links, themes and persisted preferences; UI state changes and stale-response
races; and schematic-map fallback when the basemap library cannot load.

The live checks cover the synthetic example, Ann Arbor, and Oxford in walking and
driving modes. They do not validate every country, browser, mobile device, public
API outage, or production-scale load. The website remains a local research pilot.


### Styled vector background map

The visual basemap uses locally hosted FairPlace light/dark styles derived from
OpenFreeMap Liberty and Dark, displayed through MapLibre GL 4.7.1 and the Leaflet
adapter 0.0.22. Styles use softer land, park and water colors, less POI clutter,
and theme-specific road/label colors. Research markers, demand overlays and
boundaries remain Leaflet layers. The fit-area control resets the view without
requesting the user's location or re-running analysis.

Vector tiles, glyphs and sprites come from OpenFreeMap; this display service is
separate from Dresel's road-analysis downloads. No additional API key is needed.
If the vector libraries, WebGL or vector tiles fail, the map falls back to the
standard OSM raster background. The SVG schematic remains the last fallback when
Leaflet cannot load. Provider and style attribution is visible on the map, with
full style notices at `static/maps/licenses.txt` and vendored library notices in
`static/vendor`. Rebuild pinned map assets with `python scripts/build_basemap_styles.py`.
