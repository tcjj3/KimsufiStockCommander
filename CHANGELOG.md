# Changelog

## v0.25.8-dev

Historical regression recovery and order-state durability hardening.

Highlights:

- reconstruct historical failure modes from the original watcher through v0.25.x and pin them to executable regression tests;
- make safety-marker and success-receipt publication atomic (same-directory temp + fsync + replace), eliminating partial final-file crash windows;
- validate historical success receipts before using them for quota or budget accounting; malformed legacy receipts force persistent REVIEW and global AutoOrder disarm;
- add explicit REVIEW resolution: `no_order` vs `order_confirmed`; confirmed orders without a durable success receipt are reconstructed from the surviving active marker before safety locks can be removed;
- reconcile receipt-derived budget entries transactionally before clearing REVIEW, and remove stale ledger entries when resolving malformed legacy receipts;
- make budget-ledger append/rebuild copy-on-write so failed persistence cannot leave RAM claiming a ledger entry is durable;
- restore account-level AutoOrder disarm when REVIEW/active markers are recovered after restart, and converge receipt-complete targets immediately to `quota_reached`;
- treat active-marker writes, pre-run audit-log writes, and provable CLI spawn failures as deterministic precheckout failures rather than false financial REVIEW;
- preserve active marker + REVIEW for unknown Commander/child-process failures that cannot prove checkout did not begin;
- enforce validated-receipt quota accounting across startup, target re-add, and post-success updates;
- add end-to-end regressions for exact duration/mode price preflight, capped unknown configuration price, mandatory option families, delayed 72H availability, Eco/VPS aggregate no-fanout behavior, snapshot stale-write races, stable `-d` notifier contract, post-payment persistence, and legacy malformed receipt migration;
- add a second CI pass that discovers and executes every zero-argument `test_*` function so regression functions cannot silently exist without being run.


## v0.25.7-dev

Regression sweep for authentication, pricing fallbacks, examples and test continuity.

Highlights:

- restore fail-closed startup: `authEnabled=true` now refuses to start when none of the explicitly configured Token variables contains a valid credential, instead of silently disabling authentication;
- keep new single-token configs isolated from stale `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` User variables while preserving explicit legacy-config compatibility;
- classify only HTTP 401 as an invalid Token in Tray authentication probing; HTTP 403 is reported as an authenticated request being refused rather than a bad credential;
- update the remote Tray example to `KSC_API_TOKEN`;
- when the public pricing cart/API is unavailable, derive a clearly labeled display-only projection from catalog monthly price where possible; mandatory option pricing remains incomplete and `complete=false`, so unattended-order price preflight stays fail-closed;
- replace obsolete Admin-verification regressions with single-token/network-semantics regressions;
- add a Windows GitHub Actions regression workflow so the complete script suite is exercised after changes;
- synchronize current-version and authentication documentation with the actual main-line behavior.


## v0.25.6-dev

Authentication-model completion and legacy-token cleanup.

Highlights:

- complete the v0.25.3 single-boundary migration across backend, browser, Tray, helper scripts, tests and documentation;
- new server/Tray configurations use only `KSC_API_TOKEN`; legacy `KSC_READ_TOKEN` / `KSC_ADMIN_TOKEN` are read only when an older configuration explicitly names them;
- change `generate-api-token.ps1` to generate one Token without modifying persistent User environment by default; persistence now requires explicit `-SetUserEnvironment`, and `-ClearUserEnvironment` removes historical KSC API variables;
- remove browser Admin-elevation dialog/buttons and collapse authenticated UI state to full-control vs unauthenticated;
- remove Tray Read/Admin elevation/demotion machinery and use the configured single API Token directly;
- change Tray notification polling from full `/api/state` to lightweight `/api/state/core`;
- add safe auth diagnostics to startup and `/api/health` (configuration requested, effective mode, credential variable names only);
- strictly parse `authEnabled` booleans instead of treating a string such as `"false"` as truthy;
- fix `adminAvailable` compatibility reporting so every accepted full-control credential is represented consistently;
- update regressions so obsolete Read/Admin step-up behavior cannot be accidentally restored by future test-fixing changes.

## v0.25.5-dev

Product price projection and kimsufi-notifier single-datacenter compatibility.

Highlights:

- when VPS/Bare Metal does not expose the globally selected checkout profile (for example P1Y/upfront12), compute a clearly labeled reference projection from the real P1M/default monthly price instead of showing `base_price_missing`;
- keep projected prices `complete=false` / `estimateOnly=true`, so comparison UI improves without weakening unattended-order price preflight;
- preserve projection source, month multiplier and option-completeness metadata for target rows;
- classify OVH HTTP 400 `Custom field dedicated_datacenter is duplicated` as deterministic `upstream_configuration_rejected` instead of financial REVIEW;
- add `fix-kimsufi-notifier-datacenter.ps1`, which backs up the configured executable, patches upstream auto-configuration to skip `dedicated_datacenter`, rebuilds with Go and reinstalls the binary at the same path;
- add live-transcript regressions for the KS-B duplicated-datacenter failure and VPS 2027 monthly-to-annual reference projection.

## v0.25.4-dev

Control-plane responsiveness and OVH request-storm fix.

Highlights:

- make `/api/state/core` non-blocking: when `state_lock` is temporarily busy, return the last complete lightweight snapshot immediately with contention/stale markers instead of timing out behind background persistence;
- prewarm the lightweight core snapshot before the worker starts;
- replace Eco per-plan raw-availability fanout with one aggregate `/dedicated/server/datacenter/availabilities` request and in-memory grouping;
- replace standard Bare Metal per-plan availability requests with the same aggregate-read pattern;
- stop VPS catalog refresh from falling back to one request per plan when the aggregate datacenter endpoint fails;
- reduce public GET retries from three to two and bound automatic price-cart creation to a short connection window;
- treat automatic pricing cart failures as per-plan pricing errors instead of HTTP 500 tracebacks;
- move pricing-cache JSON writes outside `state_lock`;
- do not auto-price VPS/Bare Metal rows when those product families are disabled.

## v0.25.3-dev

Split UI transport, automatic product pricing, and trusted-zone auth simplification.

Highlights:

- replace the browser's monolithic `/api/state` dependency with independent async section APIs for core state, Eco catalog, Eco pricing, and each VPS/Bare Metal/Public Cloud catalog;
- keep the high-frequency loop on `/api/state/core` only, so a large Bare Metal catalog or pricing rebuild no longer blocks the whole page;
- automatically estimate visible VPS/Bare Metal period pricing in the background through a read-only batched pricing API; no manual estimate click is required;
- cache stock-history episode reconstruction and refresh analytics immediately on history changes plus a low-frequency 60s timer instead of rescanning every 15s;
- collapse application authentication to one optional full-control token boundary: any configured `KSC_*_TOKEN` is full-control, and no token means no application auth;
- remove Read→Admin elevation prompts from normal operation and prevent Enter in the legacy dialog from silently closing it;
- preserve the old `/api/state` endpoint for compatibility, but the current browser no longer calls it.

## v0.25.2-dev

Product-view field alignment.

Highlights:

- align VPS and standard Bare Metal rows with the Eco operational field set;
- add payment policy, period estimate, order-configuration readiness, datacenter strategy result, Watch Index, budget occupancy and target state columns;
- keep Public Cloud read-only with explicit placeholders instead of pretending checkout fields exist;
- separate catalog locations from current stock in the product table;
- reuse the same datacenter strategy policy across Eco, VPS and Bare Metal UI decisions;
- distinguish Bare Metal immediate stock from delayed delivery in the aligned stock column;
- widen the product table for the 18-column operational layout and add a static regression for the schema.

## v0.25.1-dev

Eco raw-availability semantics correction.

Highlights:

- stop treating `kimsufi-notifier check`'s collapsed `available` label as authoritative stock;
- read OVH raw Eco datacenter availability directly and preserve `unknown`, `unavailable`, delayed states and immediate `1H-*` stock separately;
- count only immediate `1H-*` datacenters from a current, cart-representable configuration as effective stock;
- keep retired/out-of-catalog targets observable while preventing raw availability residue from creating AVAILABLE/DC_CHANGE events or unattended orders;
- keep raw availability on targets/catalog rows for diagnostics without promoting it to purchasability;
- classify live checkout `plan ... was not found in the catalog 'ecoProd'` as a deterministic catalog rejection rather than a financial REVIEW;
- rename Web UI “可下单性” to order-configuration validity and show raw availability diagnostics separately from effective stock;
- add regressions for KS-A-style `1H-low`, sold-out `unavailable`, `unknown` ghost availability, orphan targets and retired-plan checkout rejection.

## v0.24.0-dev

Public Cloud Compute/GPU availability development line.

Highlights:

- add `publicCloud` as an opt-in product family while preserving Eco-only defaults for existing installations;
- read project-scoped INSTANCE availability from OVH v2 `productAvailability`;
- merge availability with project flavor references to expose flavor ID, vCPU, RAM, disk, ephemeral storage and GPU count;
- flatten region / availability-zone stock into the existing product portfolio view;
- preserve stock, quota and region-activation as separate states instead of collapsing them into one boolean;
- surface `quota_blocked` when the project has insufficient quota and `region_inactive` when the product region is not activated;
- prioritize GPU rows in the normalized catalog for easier scarce-capacity inspection;
- support `cloudProjectService` in settings with `OVH_CLOUD_PROJECT_SERVICE` as an environment fallback;
- keep Public Cloud strictly read-only in this version: signed GET only, no instance create POST and no Cloud AutoOrder/AutoCreate;
- add a Public Cloud project compatibility audit that cross-checks availability, flavor and image references before any future AutoCreate work;
- report actionable candidate rows and GPU-specific availability while preserving quota/region/stock distinctions;
- regression-test the adapter and audit against mocked v2 reference payloads; the audit test rejects any non-GET OVH call.

## v0.23.0-dev

OVH multi-product server adapter development line.

Highlights:

- introduce product-family adapters for `eco`, `vps`, and `baremetalServers`;
- preserve the existing Eco cache-key and target behavior for backward compatibility;
- add an OVH VPS catalog/read layer using the `vps` cart product and VPS Plan×Datacenter availability rules;
- add VPS Watch/AutoOrder targets with OS selection, global datacenter strategy, pricing, budget, persistent REVIEW/active markers, receipts and desired-quantity enforcement;
- add standard Bare Metal discovery from `baremetalServers` plus exact `/dedicated/server/datacenter/availabilities` configurations;
- cover standard dedicated ranges such as Advance, Storage, Game, Scale and High Grade through the common Bare Metal adapter;
- resolve exact Bare Metal memory/storage cart options and uniquely decidable mandatory option families; fail closed on ambiguity;
- add Bare Metal Watch/AutoOrder through the same generic OVH cart workflow and existing budget/REVIEW safety core;
- align VPS/Bare Metal order transactions with OVH's generic provider flow: create cart, assign, add/configure/options, checkout, then pay;
- add authenticated OVH API signing using environment-only credentials and OVH server time;
- dynamically surface datacenters discovered from Eco, VPS and Bare Metal product data;
- treat delayed dedicated availability separately from immediate stock: ≤1H is eligible by default, while 24H/72H/longer requires an explicit opt-in;
- keep auxiliary product failures isolated so VPS/Bare Metal discovery cannot stop existing Eco monitoring;
- regression-test every live transaction path with mocks only; CI never submits a real OVH order.

## v0.22.0-dev

OVH Eco multi-category development line.

Highlights:

- monitor Kimsufi, So you Start and Rise simultaneously in one Commander;
- keep legacy Kimsufi target IDs stable for receipt/REVIEW/history compatibility;
- namespace new So you Start / Rise target IDs by category;
- add category-aware catalog aggregation, target persistence and Web UI filtering;
- preserve the existing pricing, orderability, budget, datacenter and fail-closed order pipeline;
- normalize legacy single-category settings into the new multi-category model;
- restore UTF-8 BOM consistency for all PowerShell scripts covered by the Windows PowerShell 5.1 regression test;
- preserve sold-out category catalogs when upstream `list` prints valid rows but exits with code 1;
- preflight So you Start / Rise required item configurations before AutoOrder is allowed;
- block non-interactive ordering when upstream would otherwise prompt on stdin for unresolved multi-value required configurations;
- invalidate/disarm non-Kimsufi configuration preflight state when CLI/Endpoint/Country changes;
- probe upstream `version` and command capabilities at runtime;
- treat official kimsufi-notifier v1.3.0+ as the trusted multi-category classification baseline;
- allow version-unknown custom builds when required flags are actually present, while surfacing the uncertainty in Web runtime status;
- add a bounded real-environment OVH Eco compatibility audit covering catalog, availability, required configurations, public pricing/options and orderability;
- expose the audit through the Web UI and a read-capability API endpoint;
- make the audit safety boundary explicit: anonymous public carts may be created, but no OVH credentials, account assignment, checkout or payment are used.

## v0.21.11

Memory-pressure hardening and storage-recovery rollup.

Highlights:

- integrates the v0.21.10 storage-exhaustion recovery path and the datacenter CLI hotfix (`--datacenter` -> `-d`);
- streams `/api/state` JSON instead of retaining full string + UTF-8 byte copies;
- adds lightweight `/api/state?light=1` polling for the 3-second Web UI refresh path;
- avoids whole-history copies on cache hits;
- fails closed on `MemoryError`: auto-order is disarmed and the full snapshot cache is released;
- exposes Python bitness and memory-pressure diagnostics through `/api/health`;
- prefers 64-bit Python from the Windows live launcher and warns when only 32-bit Python is selected;
- adds regression coverage for storage recovery and memory-resilience behavior.

## v0.21.9

Capability-based Read/Admin access-control release.

Highlights:

- separate Read and Admin tokens with legacy single-token compatibility;
- capability-aware API authorization and explicit `403 admin_required` responses;
- Web step-up authorization: one-shot Admin action or session Admin elevation;
- privileged controls remain visible in Read mode and are visually marked;
- remote Tray defaults to Read and supports one-shot/session Admin elevation;
- session Admin can be explicitly dropped back to Read;
- token helper generates Read + Admin tokens by default and is compatible with Windows PowerShell 5.1;
- PowerShell scripts are UTF-8 with BOM and reject smart-quote regressions;
- WinForms Admin dialog uses a native Windows shield icon;
- Tray network traffic is asynchronous and no longer blocks the UI when Commander is slow/offline;
- timeout/network/401/403/5xx semantics are separated;
- Admin verification de-duplicates stale callbacks;
- per-Commander Tray single-instance mutex uses a safe hashed instance key.


## v0.20.3

Authentication and remote-management release.

Highlights:

- optional Web/API Bearer Token authentication;
- fail-closed startup when authentication is enabled but the configured token is unavailable/invalid;
- browser authentication with sessionStorage/localStorage modes;
- authenticated remote Tray requests via environment-provided token;
- secure remote examples and token generation helper;
- browser auth UX cleanup across v0.20.1–v0.20.3:
  - closable management dialog after successful authentication;
  - distinct unauthenticated/stale-token/authenticated states;
  - password-masked token input with show/hide control;
  - Enter-to-submit and disabled empty-token submit;
  - improved layout and remember-token control;
  - dynamic HTTP plaintext-token warning that automatically hides under HTTPS.

The public release keeps environment-neutral paths/addresses and keeps the legacy watcher auto-order switch disabled by default.

## v0.19.0

First public source release.

Highlights:

- visual Kimsufi catalog and exact-configuration monitoring;
- RAM, storage type, availability and price filtering;
- datacenter policy engine;
- payment duration / pricing-mode discovery;
- configuration-level monthly and billing-period price estimates;
- fail-closed auto-order flow with quantity tracking, REVIEW state, persistent safety markers and finite-budget protection;
- Windows tray integration, desktop/Telegram notifications and autostart helper;
- stock history, Watch Index, replay and Pareto strategy optimizer;
- availability/orderability separation for availability-only configurations;
- remote Tray/backend decoupling with independent host/port configuration;
- state snapshot and UI pending-state fixes for long-running unattended operation.

### Public-release hygiene changes

The public v0.19 source uses environment-neutral example paths/addresses and disables auto-order in the legacy PowerShell reference script by default. Core v0.19 behavior is otherwise retained.