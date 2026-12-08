# Regression Incident Ledger

This file records **why** critical behavior exists.

Kimsufi Stock Commander evolved from a small watcher into a multi-product order controller. Several safeguards were introduced only after real failure modes were observed. Git history begins after some of the earliest incidents, so source code and ordinary changelogs are not sufficient institutional memory.

The rule for future changes is simple:

> Do not remove or weaken an invariant merely because its implementation looks redundant. First identify the historical incident and the executable regression that replaces the protection.

## Inventory / orderability

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Availability/configuration data was mistaken for actual buyable stock | Availability and orderability are separate; availability-only rows may be observed but never automatically purchased | `test_orderability_v015.py`, `test_raw_availability_semantics_v0251.py` |
| Delayed delivery such as 72H was at risk of looking like immediate stock | Only immediate-stock windows enter `rawStockDatacenters`; delayed availability never emits an unattended-order trigger | `test_raw_availability_semantics_v0251.py` |
| Temporarily absent catalog rows made configured targets disappear or become unsafe to edit | Catalog absence is not permission to order; preset/orphan targets remain configurable but cannot buy until current catalog/preflight returns | `test_preset_targets_v026.py`, `test_orphan_target_review_v025.py` |
| Upstream `list` may print a valid sold-out catalog while exiting 1 | Exit 1 with parseable catalog output is retained; absence of current stock must not erase the catalog | `test_multi_category_v022.py` |

## Pricing / budget

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Plan base price was treated as configured RAM/storage price | Configured price is derived from exact plan + required options; unknown option price is not zero | `test_pricing_v011.py`, `test_pricing_mapping_v012.py` |
| Default-option parsing lost the trailing boolean/default marker | Catalog parser preserves the upstream default flag and does not reinterpret it as description text | `test_catalog_default_parser_v014.py` |
| Only RAM/storage were counted while mandatory bandwidth/other families could add cost | Every mandatory option family contributes to the estimate/budget; ambiguous mandatory families fail closed | `test_pricing_mapping_v012.py`, `test_product_adapters_v023.py` |
| Invalid/unsupported P1Y/upfront12 could fall back to a monthly/default price path | Checkout preflight must match **exact duration + mode**; projections are display-only and never satisfy order preflight | `test_exact_price_preflight_v0258.py`, `test_projection_notifier_compat_v0255.py` |
| A monthly price cap could be bypassed by an unknown configured price | With a finite cap enabled, unknown configured monthly price blocks checkout | `test_monthly_price_cap_unknown_v0258.py` |
| AutoPay without a finite aggregate budget could run indefinitely | Unattended AutoPay requires an enabled finite total budget unless explicitly configured otherwise | `test_order_safety_v018.py` |

## Checkout / quantity / financial ambiguity

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| A checkout success followed by local persistence failure could reopen a duplicate-purchase window | A durable success receipt is written before quota is considered complete; active/REVIEW hard-stops survive any later persistence failure | `test_order_safety_v018.py`, `test_postpayment_persistence_v0258.py` |
| VPS/Bare Metal were added after the original Eco safety model | The same post-payment persistence invariants apply to all order-capable product families | `test_postpayment_persistence_v0258.py` |
| REVIEW originally had one ambiguous “clear” action | Operator must explicitly choose `no_order` or `order_confirmed`; confirmed orders are durably reconciled before markers are removed | `test_postpayment_persistence_v0258.py`, `test_review_resolution_v0258.py` |
| A confirmed order could lack a success receipt if receipt persistence itself failed | `order_confirmed` reconstructs an operator-confirmed receipt from the surviving active marker before clearing REVIEW | `test_postpayment_persistence_v0258.py` |
| REVIEW/active recovered on restart only froze one target while account-level uncertainty remained | Recovering financial ambiguity disarms the **global** AutoOrder switch; monitoring may continue | `test_order_safety_v018.py` |
| A completed receipt quota could be restored after restart while AutoOrder remained visually/persistently armed | Receipt-complete targets converge immediately to `quota_reached` and `autoOrder=false` | `test_order_safety_v018.py` |
| A removed target could be re-added and forget durable purchase quota | Re-added targets restore quota from validated success receipts before AutoOrder can arm | `test_order_safety_v018.py`, `test_malformed_receipt_recovery_v0258.py` |

## Durable evidence / crash recovery

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Safety text used direct final-file writes; a crash could leave a truncated file that merely *looked* durable | Active/REVIEW/success files are published through same-directory temp + fsync + atomic replace | `test_atomic_safety_text_v0258.py` |
| Old versions may have left a truncated `*-success-*.txt` | Quota/budget count only validated historical receipts; malformed receipt forces REVIEW + global disarm | `test_malformed_receipt_recovery_v0258.py` |
| A truncated legacy receipt may already have been counted into `completedQty` or budget ledger | Explicit malformed-receipt resolution corrects stale quota and transactionally removes stale ledger accounting | `test_malformed_receipt_recovery_v0258.py` |
| Budget ledger append/rebuild mutated RAM before durable write | Ledger operations are copy-on-write: disk atomic write succeeds before in-memory state is published | `test_postpayment_persistence_v0258.py`, `test_malformed_receipt_recovery_v0258.py` |
| Clearing REVIEW could remove hard stops before financial reconciliation completed | Receipt/ledger/quota persistence completes first; REVIEW/active marker deletion is last | `test_postpayment_persistence_v0258.py` |

## Precheckout vs REVIEW classification

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Deterministic local failures were sometimes mislabeled as financially ambiguous REVIEW | Failures proven to occur before any transaction do not create REVIEW | `test_active_marker_precheckout_v0258.py`, `test_orphan_target_review_v025.py` |
| Active marker persistence can fail before any cart exists | No cart/CLI is invoked; target AutoOrder turns off; ENOSPC enters storage-degraded, not financial REVIEW | `test_active_marker_precheckout_v0258.py` |
| Eco order audit-log append can fail before notifier starts | Pre-run log failure never invokes notifier and never manufactures REVIEW | `test_active_marker_precheckout_v0258.py` |
| Notifier executable/spawn can fail before child execution | Provable spawn `OSError` is deterministic precheckout | `test_order_safety_v018.py` |
| An unknown Commander/child-process exception does **not** prove checkout never started | Preserve active marker, persist REVIEW, disarm globally, and propagate the exception | `test_order_safety_v018.py` |
| 180s timeout originally discarded useful partial output | Timeout retains partial stdout; before-cart vs after-`cart assigned` determines deterministic failure vs ambiguity | `test_preset_targets_v026.py` |

## Upstream CLI / API contracts

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Upstream notifier changed datacenter argument and `--datacenter` caused false REVIEW | Real Eco order path uses stable `-d <dc>`; `--datacenter` must not return | `test_order_safety_v018.py` |
| Upstream duplicated `dedicated_datacenter` configuration returned deterministic HTTP 400 | Known upstream configuration rejection is not financial REVIEW | `test_projection_notifier_compat_v0255.py` |
| VPS catalog discovery could explode into per-plan requests | Bulk catalog refresh uses aggregated availability and never fans out on aggregate failure | `test_product_adapters_v023.py`, `test_vps_aggregate_failure_v0258.py` |
| Eco availability refresh could become an N-plan request storm | Eco catalog uses one aggregate datacenter-availability request | `test_eco_aggregate_availability_v0258.py` |
| VPS catalog included non-order-funnel plans and used the wrong modern EU host | Catalog filters `order-funnel:show`; v1/v2 EU calls use `api.eu.ovhcloud.com` | `test_product_adapters_v023.py` |

## State transport / UI consistency

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Settings controls were overwritten by periodic state refresh while the user was editing | Dirty sections are preserved until the save/refresh boundary | `test_ui_state_v016.py` |
| Target checkbox save was visually reverted by an older snapshot | Optimistic pending state is reconciled against server truth; stale snapshot cannot overwrite a newer generation | `test_target_ui_pending_v019.py`, `test_snapshot_generation_v019.py` |
| A slow full state snapshot could queue/pile up and block control-plane updates | Core state is lightweight/non-blocking; split catalog/pricing sections refresh independently | `test_state_transport_resilience_v024.py`, `test_split_state_auto_pricing_v0253.py` |
| Browser code swallowed state HTTP errors into `{}` and then crashed elsewhere | State payload shape/errors remain explicit and old state is retained on failure | `test_state_transport_resilience_v024.py` |
| Large catalog/history state could exhaust 32-bit Python | Launcher prefers 64-bit Python and memory pressure disarms AutoOrder fail-closed | `test_memory_resilience_v02111.py` |

## Tray / authentication

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| Tray network calls could freeze WinForms when backend stalled | Runtime network I/O is async; completion pump handles results on UI thread | `test_tray_async_network_v0216.py` |
| Network timeout/403 was misreported as a bad Token | 401 means invalid credential; 403/timeout/network/server errors retain distinct semantics | `test_tray_network_error_semantics_v0217.py` |
| Hidden duplicate Tray instances produced duplicate dialogs/actions | One Tray instance per backend endpoint via mutex | `test_tray_mutex_v0219.py` |
| Read/Admin step-up state survived after auth was simplified | Current application auth is one optional full-control Token boundary; removed elevation state must not return | `test_tray_auth_v020.py`, `test_tray_stepup_v0212.py`, `test_tray_admin_verify_dedup_v0218.py` |
| `authEnabled=true` could silently fall open when configured Token was absent | Explicit auth configuration is fail-closed; stale legacy User variables do not satisfy new config | `test_auth_startup_v021.py`, `test_server_auth_config_v020.py` |

## Storage / runtime degradation

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| ENOSPC/logging failure could threaten order-state persistence | Storage-capacity failure disarms AutoOrder, avoids recursive logging failure, keeps worker alive, and does not re-arm automatically after recovery | `test_storage_recovery_v02110.py` |
| Memory pressure could leave an armed controller with incomplete state | Memory fault disarms AutoOrder and drops heavyweight snapshot cache while keeping lightweight health state | `test_memory_resilience_v02111.py` |

## Regression harness integrity

| Historical incident | Required invariant | Regression coverage |
| --- | --- | --- |
| A `test_*` function existed in a script but was never called from `__main__`, so CI silently did not execute it | CI runs every test file as a script **and** performs a second pass that discovers and invokes every zero-argument `test_*` function | `tests/run_discovered_test_functions.py`, `.github/workflows/regression.yml` |

## Maintenance rule

When fixing a new incident:

1. record the incident and its invariant here;
2. add a behavioral regression that reproduces the failure boundary, not only a source-string assertion;
3. prefer an end-to-end gate test when the bug depended on ordering between safety checks;
4. keep evidence classification explicit: **proven precheckout**, **confirmed success**, and **ambiguous REVIEW** are different states;
5. never weaken an existing invariant just to make a new product family, API fallback, or UI shortcut easier to implement.
