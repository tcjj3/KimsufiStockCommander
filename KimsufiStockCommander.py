#!/usr/bin/env python3
"""
Kimsufi Stock Commander v0.25.7-dev
Windows-first local web dashboard for TheoBrigitte/kimsufi-notifier.

Design goals:
- Standard library only.
- Bind to 127.0.0.1 by default.
- Low-frequency full catalog discovery; high-frequency polling only for watched variants.
- Preserve conservative order semantics:
  * only "order completed:" is success;
  * a clean "datacenter ... not available" stock race is retryable;
  * every other uncertain checkout enters REVIEW and is not retried.
- Desired quantity means final desired count. Orders are submitted one at a time.
"""

from __future__ import annotations

import argparse
import csv
import errno
import gc
import hashlib
import hmac
import json
import io
import math
import statistics
import struct
import shutil
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import permutations
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen
import uuid

APP_VERSION = "0.25.7-dev"
CATALOG_OPTION_CACHE_SCHEMA = 2
DEFAULT_PORT = 8765
PYTHON_BITS = struct.calcsize("P") * 8
KNOWN_DCS = ["bhs", "fra", "gra", "hil", "lon", "par", "rbx", "sbg", "sgp", "syd", "vin", "waw", "ynm", "yyz"]
OVH_API_BASES = {
    "ovh-eu": "https://eu.api.ovh.com/1.0",
    "ovh-ca": "https://ca.api.ovh.com/1.0",
    "ovh-us": "https://api.us.ovhcloud.com/1.0",
}
# OVH's modern v1/v2 reference APIs use the ovhcloud.com hosts.  The legacy
# /1.0 catalog/order API remains on the historical endpoint above.
OVH_MODERN_API_BASES = {
    "ovh-eu": "https://api.eu.ovhcloud.com",
    "ovh-ca": "https://api.eu.ovhcloud.com",
    "ovh-us": "https://api.us.ovhcloud.com",
}
SUPPORTED_CATEGORIES = ("kimsufi", "soyoustart", "rise")
CATEGORY_LABELS = {
    "kimsufi": "Kimsufi",
    "soyoustart": "So you Start",
    "rise": "Rise",
}
SUPPORTED_PRODUCT_FAMILIES = ("eco", "vps", "baremetalServers", "publicCloud")
PRODUCT_FAMILY_LABELS = {
    "eco": "OVH Eco",
    "vps": "OVH VPS",
    "baremetalServers": "OVH Bare Metal",
    "publicCloud": "OVH Public Cloud",
}


def normalize_product_families(values: Any) -> list[str]:
    raw = values if isinstance(values, (list, tuple, set)) else ([values] if values not in (None, "") else [])
    out: list[str] = []
    for value in raw:
        key = str(value or "").strip()
        if key in SUPPORTED_PRODUCT_FAMILIES and key not in out:
            out.append(key)
    if "eco" not in out:
        out.insert(0, "eco")
    return out or ["eco"]


def normalize_category_key(value: Any) -> str:
    key = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    return key if key in SUPPORTED_CATEGORIES else ""


def normalize_categories(values: Any, legacy: Any = "kimsufi") -> list[str]:
    raw = values if isinstance(values, (list, tuple, set)) else ([values] if values not in (None, "") else [])
    out: list[str] = []
    for value in raw:
        key = normalize_category_key(value)
        if key and key not in out:
            out.append(key)
    if not out:
        fallback = normalize_category_key(legacy) or "kimsufi"
        out = [fallback]
    return out



def _availability_token_orderable(value: Any) -> bool:
    token = str(value or "").strip()
    return bool(token) and token.lower() not in {"unavailable", "unknown", "comingsoon", "coming_soon", "none", "null"}


def _availability_token_immediate(value: Any) -> bool:
    """True only for the immediate-stock 1H availability family."""
    return bool(re.match(r"(?i)^1H(?:-|$)", str(value or "").strip()))


def classify_availability_config(cfg: dict[str, Any] | None) -> str:
    """Summarize raw OVH availability without inventing a binary stock answer."""
    if not cfg:
        return "missing"
    if list(cfg.get("inStockDatacenters", []) or []):
        return "immediate"
    if list(cfg.get("orderableDatacenters", []) or []):
        return "delayed"
    tokens = {
        str(x.get("availability") or "").strip().lower()
        for x in (cfg.get("datacenters", []) or [])
        if isinstance(x, dict)
    }
    if "unknown" in tokens:
        return "unknown"
    if "comingsoon" in tokens or "coming_soon" in tokens:
        return "coming_soon"
    if tokens and tokens <= {"unavailable"}:
        return "unavailable"
    return "unknown"


def normalize_vps_datacenter_rules(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        rows = raw.get("datacenters")
        if not isinstance(rows, list):
            rows = raw.get("result")
        if not isinstance(rows, list):
            rows = [raw] if any(k in raw for k in ("code", "dcCode", "datacenter")) else []
    elif isinstance(raw, list):
        rows = raw
    else:
        rows = []
    out: list[dict[str, Any]] = []
    available: list[str] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or item.get("dcCode") or item.get("datacenter") or item.get("name") or "").strip()
        if not code:
            continue
        linux_obj = item.get("linux") if isinstance(item.get("linux"), dict) else {}
        windows_obj = item.get("windows") if isinstance(item.get("windows"), dict) else {}
        linux = str(item.get("linuxStatus") or linux_obj.get("status") or item.get("status") or "").strip()
        windows = str(item.get("windowsStatus") or windows_obj.get("status") or item.get("status") or "").strip()
        global_status = str(item.get("status") or "").strip().lower()
        unavailable_tokens = {"unavailable", "out-of-stock", "out_of_stock", "soldout", "sold-out"}
        is_available = (
            linux.lower() == "available"
            or windows.lower() == "available"
            or (bool(global_status) and global_status not in unavailable_tokens)
        )
        row = {"code": code.lower(), "rawCode": code, "linuxStatus": linux, "windowsStatus": windows, "status": global_status, "available": is_available}
        out.append(row)
        if is_available and row["code"] not in available:
            available.append(row["code"])
    return {"datacenters": out, "availableDatacenters": available}



def _catalog_public_plans(catalog: Any, required_tag: str = "") -> list[dict[str, Any]]:
    if not isinstance(catalog, dict):
        return []
    out: list[dict[str, Any]] = []
    for item in catalog.get("plans") or []:
        if not isinstance(item, dict) or not str(item.get("planCode") or "").strip():
            continue
        if required_tag:
            blobs = item.get("blobs") if isinstance(item.get("blobs"), dict) else {}
            tags = {str(x) for x in (blobs.get("tags") or [])}
            if required_tag not in tags:
                continue
        out.append(dict(item))
    return out


def normalize_vps_aggregated_datacenter_rules(raw: Any) -> dict[str, dict[str, Any]]:
    models = raw.get("models") if isinstance(raw, dict) else []
    if not isinstance(models, list):
        models = []
    out: dict[str, dict[str, Any]] = {}
    for item in models:
        if not isinstance(item, dict):
            continue
        plan = str(item.get("planCode") or "").strip()
        if not plan:
            continue
        out[plan] = normalize_vps_datacenter_rules({"datacenters": item.get("datacenters") or []})
    return out


def _catalog_public_monthly_price(catalog: Any, plan: dict[str, Any]) -> tuple[float | None, str]:
    locale = catalog.get("locale") if isinstance(catalog, dict) and isinstance(catalog.get("locale"), dict) else {}
    currency = str(locale.get("currencyCode") or "").upper()
    candidates: list[tuple[int, float]] = []
    for pricing in plan.get("pricings", []) or []:
        if not isinstance(pricing, dict):
            continue
        raw_price = pricing.get("price")
        try:
            amount = float(raw_price) / 100000000.0
        except (TypeError, ValueError):
            continue
        if amount < 0:
            continue
        score = 0
        if str(pricing.get("mode") or "").lower() == "default":
            score += 4
        if int(pricing.get("interval") or 0) == 1 and str(pricing.get("intervalUnit") or "").lower() == "month":
            score += 4
        capacities = {str(x).lower() for x in (pricing.get("capacities") or [])}
        if "renew" in capacities:
            score += 2
        if str(pricing.get("type") or "").lower() in {"rental", "purchase"}:
            score += 1
        candidates.append((score, amount))
    if not candidates:
        return None, currency
    candidates.sort(key=lambda x: (-x[0], x[1]))
    return candidates[0][1], currency


def _catalog_config_values(catalog: Any, plan_code: str, label: str) -> list[str]:
    values: list[str] = []
    plan = str(plan_code or "")
    target = str(label or "")

    def add(value: Any) -> None:
        if isinstance(value, str):
            s = value.strip()
            if s and s not in values:
                values.append(s)
        elif isinstance(value, dict):
            for k in ("value", "code", "name", "id"):
                if isinstance(value.get(k), str):
                    add(value.get(k))
                    break
        elif isinstance(value, list):
            for x in value:
                add(x)

    def walk(node: Any, active_plan: bool = False) -> None:
        if isinstance(node, dict):
            here_plan = active_plan or str(node.get("planCode") or node.get("code") or "") == plan
            node_label = str(node.get("label") or node.get("name") or node.get("key") or "")
            if here_plan and node_label == target:
                for key in ("values", "allowedValues", "choices", "options", "value"):
                    if key in node:
                        add(node.get(key))
            for key, value in node.items():
                if here_plan and key == target:
                    add(value)
                if isinstance(value, (dict, list)):
                    walk(value, here_plan)
        elif isinstance(node, list):
            for value in node:
                walk(value, active_plan)

    walk(catalog, False)
    return values


def classify_baremetal_range(plan_code: str) -> str:
    pc = str(plan_code or "").lower()
    if "advance" in pc or "adv" in pc:
        return "Advance"
    if "scale" in pc:
        return "Scale"
    if "highgrade" in pc or "hgr" in pc:
        return "High Grade"
    if "game" in pc:
        return "Game"
    if "stor" in pc:
        return "Storage"
    if "hci" in pc:
        return "HCI"
    if "sds" in pc:
        return "SDS"
    return "Bare Metal"


def normalize_baremetal_availability(raw: Any, *, plan_code: str = "") -> list[dict[str, Any]]:
    rows = raw if isinstance(raw, list) else []
    result: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        plan = str(item.get("planCode") or plan_code or "").strip()
        if plan_code and plan and plan != plan_code:
            continue
        memory = str(item.get("memory") or "")
        storage = str(item.get("storage") or "")
        system_storage = str(item.get("systemStorage") or "")
        fqn = str(item.get("fqn") or "")
        dcs: list[dict[str, str]] = []
        orderable: list[str] = []
        in_stock: list[str] = []
        for dc in item.get("datacenters", []) or []:
            if not isinstance(dc, dict):
                continue
            code = str(dc.get("datacenter") or dc.get("code") or "").strip().lower()
            status = str(dc.get("availability") or dc.get("status") or "").strip()
            if not code:
                continue
            dcs.append({"code": code, "availability": status})
            if _availability_token_orderable(status):
                orderable.append(code)
                if _availability_token_immediate(status):
                    in_stock.append(code)
        result.append({
            "fqn": fqn or "|".join((plan, memory, storage, system_storage)),
            "planCode": plan,
            "memory": memory,
            "storage": storage,
            "systemStorage": system_storage,
            "datacenters": dcs,
            "orderableDatacenters": list(dict.fromkeys(orderable)),
            "inStockDatacenters": list(dict.fromkeys(in_stock)),
        })
    return result


def find_eco_availability_config(
    raw: Any, *, plan_code: str, memory: str = "", storage: str = ""
) -> dict[str, Any] | None:
    """Return the exact Eco configuration from OVH's raw availability feed."""
    target_memory = str(memory or "")
    target_storage = str(storage or "")
    for cfg in normalize_baremetal_availability(raw, plan_code=plan_code):
        if (
            str(cfg.get("memory", "")) == target_memory
            and str(cfg.get("storage", "")) == target_storage
        ):
            return cfg
    return None



def _cloud_stock_status(raw: Any, quota_status: str, region_activated: bool) -> str:
    quota = str(quota_status or "").upper()
    if quota == "INSUFFICIENT":
        return "quota_blocked"
    if not region_activated:
        return "region_inactive"
    token = str(raw or "").strip()
    if not token:
        return "unknown"
    normalized = re.sub(r"[^a-z0-9]+", "_", token.lower()).strip("_")
    if normalized in {"available", "in_stock", "instock", "ok"}:
        return "available"
    if normalized in {"unavailable", "out_of_stock", "outofstock", "no_stock", "nostock"}:
        return "unavailable"
    return normalized or "unknown"


def flatten_cloud_instance_availability(raw: Any, flavors: Any, project_id: str) -> list[dict[str, Any]]:
    """Flatten OVH v2 productAvailability INSTANCE rows into Commander display rows."""
    groups = raw if isinstance(raw, list) else []
    flavor_rows = flavors if isinstance(flavors, list) else []
    by_name_region: dict[tuple[str, str], dict[str, Any]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for flavor in flavor_rows:
        if not isinstance(flavor, dict):
            continue
        name = str(flavor.get("name") or "").strip()
        loc = flavor.get("location") if isinstance(flavor.get("location"), dict) else {}
        region = str(loc.get("region") or loc.get("name") or "").strip()
        if name and region:
            by_name_region[(name.lower(), region.lower())] = flavor
        if name:
            by_name.setdefault(name.lower(), []).append(flavor)

    instance_models: list[dict[str, Any]] = []
    for group in groups:
        if isinstance(group, dict) and str(group.get("type") or "").upper() == "INSTANCE":
            instance_models.extend(x for x in (group.get("models") or []) if isinstance(x, dict))

    rows: list[dict[str, Any]] = []
    for model in instance_models:
        name = str(model.get("name") or "").strip()
        if not name:
            continue
        for location in model.get("locations", []) or []:
            if not isinstance(location, dict):
                continue
            region = str(location.get("name") or location.get("region") or "").strip()
            region_activated = bool(location.get("regionActivated"))
            quota_status = str(location.get("quotaStatus") or "")
            quota_limited_by = list(location.get("quotaLimitedBy") or [])
            stock_obj = location.get("stockStatus")
            stock_map = stock_obj if isinstance(stock_obj, dict) else {}
            zones = [str(x) for x in (location.get("availabilityZones") or []) if x is not None and str(x)]
            if not zones and stock_map:
                zones = [str(x) for x in stock_map.keys() if str(x)]
            if not zones:
                zones = [""]

            flavor = by_name_region.get((name.lower(), region.lower()))
            if flavor is None:
                candidates = by_name.get(name.lower(), [])
                flavor = candidates[0] if len(candidates) == 1 else {}
            flavor = flavor if isinstance(flavor, dict) else {}
            flavor_location = flavor.get("location") if isinstance(flavor.get("location"), dict) else {}
            for az in zones:
                raw_stock = stock_map.get(az) if stock_map else (stock_obj if isinstance(stock_obj, str) else "")
                status = _cloud_stock_status(raw_stock, quota_status, region_activated)
                locator = az or region
                rows.append({
                    "id": f"publicCloud|{project_id}|{name}|{region}|{az or '-'}",
                    "productFamily": "publicCloud",
                    "productLabel": PRODUCT_FAMILY_LABELS["publicCloud"],
                    "projectId": project_id,
                    "planCode": name,
                    "name": name,
                    "flavorId": str(flavor.get("id") or ""),
                    "region": region,
                    "availabilityZone": az,
                    "regionActivated": region_activated,
                    "quotaStatus": quota_status,
                    "quotaLimitedBy": quota_limited_by,
                    "stockStatus": raw_stock,
                    "status": status,
                    "datacenters": [locator] if locator else [],
                    "vcpus": int(flavor.get("vcpus") or 0),
                    "ramMB": int(flavor.get("ram") or 0),
                    "diskGB": int(flavor.get("disk") or 0),
                    "ephemeralGB": int(flavor.get("ephemeral") or 0),
                    "gpus": int(flavor.get("gpus") or 0),
                    "isPublic": flavor.get("isPublic"),
                    "flavorLocation": flavor_location,
                    "monthlyPrice": None,
                    "currency": "",
                    "links": list(model.get("links") or []),
                })
    rows.sort(key=lambda x: (
        0 if int(x.get("gpus") or 0) > 0 else 1,
        str(x.get("name", "")), str(x.get("region", "")), str(x.get("availabilityZone", "")),
    ))
    return rows


DEFAULT_SETTINGS: dict[str, Any] = {
    "exe": str(Path.home() / "go" / "bin" / "kimsufi-notifier.exe"),
    "endpoint": "ovh-eu",
    "country": "IE",
    "category": "kimsufi",  # legacy single-category compatibility
    "categories": ["kimsufi"],
    "productFamilies": ["eco"],
    "cloudProjectService": "",
    "pollIntervalSeconds": 30,
    "catalogRefreshSeconds": 900,
    "catalogWorkers": 4,
    "autoOrderArmed": False,
    "orderDefaults": {
        "priceDuration": "P1Y",
        "priceMode": "upfront12",
        "autoPay": True,
        "catalogMonthlyPriceCap": 30.0,
    },
    "budgetPolicy": {
        "enabled": False,
        "currency": "EUR",
        "totalLimit": 0.0,
        "baselineReserved": 0.0,
        "perOrderReserveCap": 0.0,
        "bufferPercent": 10.0,
        "bufferFixed": 0.0,
        "requireFiniteForAutoPay": True,
    },
    "notifications": {
        "enabled": True,
        "desktop": True,
        "telegramEnabled": False,
        "telegramChatId": "",
        "telegramTokenEnv": "KSC_TELEGRAM_BOT_TOKEN",
        "heartbeatHours": 6.0,
        "events": [
            "AVAILABLE", "DC_CHANGE", "ORDER_SUCCESS", "ORDER_REVIEW",
            "BUDGET_BLOCKED", "PRICE_BLOCKED", "CREDENTIALS_MISSING"
        ],
        "silentEvents": ["HEARTBEAT"],
    },
    "dcStrategy": {
        "mode": "priority",
        "fixed": "gra",
        "selected": ["gra", "rbx", "sbg"],
        "priority": KNOWN_DCS,
        "fallback": "wait",
    },
}

DEMO_LIST_OUTPUT = """planCode          category    name                             price        status         datacenters
--------          --------    ----                             -----        ------         -----------
26skle01          Kimsufi     KS-LE-1                          13.99 EUR    available      gra, rbx
26skle02          Kimsufi     KS-LE-2                          15.99 EUR    available      sbg
26skle03          Kimsufi     KS-LE-3                          19.99 EUR    available      waw, bhs
26skle04          Kimsufi     KS-LE-4                          21.99 EUR    unavailable
26skle05          Kimsufi     KS-LE-5                          24.99 EUR    available      gra, fra
26skle06          Kimsufi     KS-LE-6                          26.99 EUR    unavailable
27sys01           SoYouStart  SYS-DEMO-1                       29.99 EUR    available      rbx
27rise01          Rise        RISE-DEMO-1                      39.99 EUR    available      gra
"""

DEMO_CHECKS = {
    "26skle01": "26skle01    ram-16g-ecc-1333     softraid-2x480ssd      available      gra, rbx\n",
    "26skle02": "26skle02    ram-32g-ecc-1333     softraid-2x480ssd      available      sbg\n",
    "26skle03": "26skle03    ram-32g-ecc-2666     softraid-2x4000sa      available      waw, bhs\n",
    "26skle04": "26skle04    ram-32g-ecc-2400     softraid-2x4000sa      unavailable\n26skle04    ram-32g-ecc-2400     softraid-2x450nvme    unavailable\n",
    "26skle05": "26skle05    ram-64g-ecc-2400     softraid-2x450nvme    available      gra, fra\n",
    "26skle06": "26skle06    ram-128g-ecc-2400    softraid-2x4000sa     unavailable\n26skle06    ram-128g-ecc-2400    softraid-2x512nvme   unavailable\n",
    "27sys01": "27sys01    ram-64g-ecc-2666     softraid-2x960ssd      available      rbx\n",
    "27rise01": "27rise01    ram-128g-ecc-3200    softraid-2x1920nvme    available      gra\n",
}

DEMO_PRICES = {
    plan: "price-duration    price-mode    price         description\n"
          "--------------    ----------    -----         -----------\n"
          + ("P1M               default       26.99 EUR     Monthly billing\n" if plan == "26skle06" else "P1M               default       24.99 EUR     Monthly billing\n")
          + ("P3M               upfront3      79.49 EUR     3 months paid upfront\n" if plan in {"26skle05", "26skle06"} else "")
          + ("P6M               upfront6      156.99 EUR    6 months paid upfront\n" if plan == "26skle06" else "")
          + ("P1Y               upfront12     299.88 EUR    12 months paid upfront\n" if plan == "26skle05" else ("P1Y               upfront12     323.88 EUR    12 months paid upfront\n" if plan == "26skle06" else "P1Y               upfront12     287.88 EUR    12 months paid upfront\n"))
          + ("P2Y               upfront24     575.76 EUR    24 months paid upfront\n" if plan == "26skle06" else "")
    for plan in DEMO_CHECKS
}



def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def durable_write_text(path: Path, text: str) -> None:
    """Atomically publish a small safety marker/receipt after fsync.

    Safety files are logical records, not append streams. Writing directly to the
    final path leaves a crash window where a truncated success receipt exists and
    is later counted as durable quota while lacking the fields needed to rebuild
    financial accounting. Publish through a same-directory unique temporary file
    so readers see either the previous complete record or the new complete record.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(
        f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}"
    )
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Use a unique temporary path so concurrent writers can never delete or
    # replace each other's partial file while recovering from ENOSPC.
    tmp = path.with_name(
        f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}"
    )
    payload = json.dumps(obj, ensure_ascii=False, indent=2)
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _storage_capacity_error(exc: BaseException) -> bool:
    """Return True for disk-full/quota-full errors, including Windows variants."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    capacity_errnos = {errno.ENOSPC}
    if hasattr(errno, "EDQUOT"):
        capacity_errnos.add(errno.EDQUOT)
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, OSError):
            if getattr(cur, "errno", None) in capacity_errnos:
                return True
            if getattr(cur, "winerror", None) in {39, 112}:  # ERROR_HANDLE_DISK_FULL / ERROR_DISK_FULL
                return True
        cur = cur.__cause__ or cur.__context__
    return False


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:
        broken = path.with_suffix(path.suffix + ".broken")
        try:
            path.replace(broken)
        except Exception:
            pass
        return default


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(base))
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class ExclusiveFileLock:
    """Cross-process advisory lock held on one byte."""

    def __init__(self, path: Path, nonblocking: bool = False):
        self.path = path
        self.nonblocking = nonblocking
        self.file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(self.path, "a+b")
        if self.file.tell() == 0:
            self.file.write(b"\0")
            self.file.flush()
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            mode = msvcrt.LK_NBLCK if self.nonblocking else msvcrt.LK_LOCK
            try:
                msvcrt.locking(self.file.fileno(), mode, 1)
            except OSError:
                self.file.close()
                self.file = None
                raise
        else:
            import fcntl
            flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if self.nonblocking else 0)
            try:
                fcntl.flock(self.file.fileno(), flags)
            except OSError:
                self.file.close()
                self.file = None
                raise
        return self

    def __exit__(self, exc_type, exc, tb):
        if not self.file:
            return
        try:
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()
            self.file = None


@dataclass
class CommandResult:
    code: int
    output: str
    args: list[str]
    timed_out: bool = False


class Commander:
    def __init__(self, root: Path, demo: bool = False):
        self.root = root
        self.data = root / "data"
        self.ui = root / "ui"
        self.data.mkdir(exist_ok=True)
        (self.data / "locks").mkdir(exist_ok=True)
        (self.data / "receipts").mkdir(exist_ok=True)
        self.settings_path = self.data / "settings.json"
        self.targets_path = self.data / "targets.json"
        self.catalog_path = self.data / "catalog-cache.json"
        self.events_path = self.data / "events.csv"
        self.orders_path = self.data / "orders.log"
        self.error_path = self.data / "errors.log"
        self.budget_ledger_path = self.data / "budget-ledger.json"
        self.notification_history_path = self.data / "notification-history.json"
        self.stock_history_path = self.data / "stock-history.jsonl"
        self.price_cache_path = self.data / "price-cache.json"
        self.config_price_cache_path = self.data / "config-price-cache.json"
        self.ovh_pricing_cache_path = self.data / "ovh-pricing-cache.json"
        self.catalog_option_cache_path = self.data / "catalog-option-cache.json"
        self.product_catalog_path = self.data / "product-catalog-cache.json"

        self.demo = demo
        raw_settings = load_json(self.settings_path, {})
        if not isinstance(raw_settings, dict):
            raw_settings = {}
        self.settings = deep_merge(DEFAULT_SETTINGS, raw_settings)
        if "categories" not in raw_settings and "category" in raw_settings:
            self.settings["categories"] = normalize_categories([raw_settings.get("category")])
        else:
            self.settings["categories"] = normalize_categories(
                self.settings.get("categories"), self.settings.get("category", "kimsufi")
            )
        self.settings["category"] = self.settings["categories"][0]
        self.settings["productFamilies"] = normalize_product_families(self.settings.get("productFamilies"))
        self.settings["cloudProjectService"] = str(self.settings.get("cloudProjectService") or "").strip()
        self.targets: dict[str, dict[str, Any]] = load_json(self.targets_path, {})
        self.catalog: list[dict[str, Any]] = load_json(self.catalog_path, [])
        self.product_catalogs: dict[str, list[dict[str, Any]]] = load_json(self.product_catalog_path, {})
        if not isinstance(self.product_catalogs, dict):
            self.product_catalogs = {}
        self.product_catalog_updated_at: dict[str, str] = {}
        self.product_catalog_errors: dict[str, str] = {}
        self.price_cache: dict[str, dict[str, Any]] = load_json(self.price_cache_path, {})
        if not isinstance(self.price_cache, dict):
            self.price_cache = {}
        self.config_price_cache: dict[str, dict[str, Any]] = load_json(self.config_price_cache_path, {})
        if not isinstance(self.config_price_cache, dict):
            self.config_price_cache = {}
        self.ovh_pricing_cache: dict[str, dict[str, Any]] = load_json(self.ovh_pricing_cache_path, {})
        if not isinstance(self.ovh_pricing_cache, dict):
            self.ovh_pricing_cache = {}
        self.catalog_option_cache: dict[str, dict[str, Any]] = load_json(self.catalog_option_cache_path, {})
        if not isinstance(self.catalog_option_cache, dict):
            self.catalog_option_cache = {}
        else:
            # v0.13 and earlier could parse an empty description as the literal
            # string "true", turning catalog defaults into False.  Never reuse
            # those stale cache entries after the parser fix.
            self.catalog_option_cache = {
                k: v for k, v in self.catalog_option_cache.items()
                if isinstance(v, dict) and int(v.get("schemaVersion", 0) or 0) == CATALOG_OPTION_CACHE_SCHEMA
            }
        self.budget_ledger: list[dict[str, Any]] = load_json(self.budget_ledger_path, [])
        if not isinstance(self.budget_ledger, list):
            self.budget_ledger = []
        self.notification_history: list[dict[str, Any]] = load_json(self.notification_history_path, [])
        if not isinstance(self.notification_history, list):
            self.notification_history = []
        self.notification_history = self.notification_history[-200:]
        self.notification_last_error: str | None = None
        self.stock_history_lock = threading.Lock()
        self._stock_history_cache_key: tuple[int, int] | None = None
        self._stock_history_cache: list[dict[str, Any]] = []
        self._stock_episode_cache_key: tuple[int, int] | None = None
        self._stock_episode_cache: list[dict[str, Any]] = []
        self.analytics_cache_lock = threading.Lock()
        self.started_at = now_iso()
        self.catalog_updated_at: str | None = None

        self.state_lock = threading.RLock()
        # High-frequency state requests must never rescan the potentially huge
        # product catalog.  Rebuild this cache only when a catalog is replaced.
        self._known_datacenters_cache = self._scan_known_datacenters()
        # /api/state is relatively expensive because it derives orderability and
        # configuration pricing for the whole catalog.  Keep that work off the
        # mutable-state lock and never let concurrent browser polls queue a train
        # of identical snapshot builds.  While one build is in progress, callers
        # receive the last completed snapshot immediately (stale-while-revalidate).
        self.snapshot_build_lock = threading.Lock()
        self.snapshot_cache: dict[str, Any] | None = None
        self.snapshot_cache_at = 0.0
        self.snapshot_last_build_ms = 0.0
        self.snapshot_building = False
        # /api/state/core must stay responsive even if a background mutation is
        # temporarily holding state_lock for persistence. Keep the last complete
        # light snapshot as a stale-but-usable fallback.
        self.light_snapshot_cache: dict[str, Any] | None = None
        # Monotonic logical revision for UI-visible mutable state. Mutating APIs
        # increment it so an in-flight snapshot built from older target/settings
        # data can never overwrite the cache after a successful save.
        self.snapshot_generation = 0
        self.snapshot_cache_generation = -1
        self.order_lock = threading.Lock()
        self.cli_semaphore = threading.Semaphore(4)
        self.cli_capability_lock = threading.Lock()
        self.cli_capabilities: dict[str, Any] | None = None
        self._ovh_time_delta_seconds: float | None = None
        self._ovh_time_delta_checked_at = 0.0
        self.stop_event = threading.Event()
        self.catalog_refresh_event = threading.Event()
        self.force_poll_event = threading.Event()
        self.catalog_refreshing = False
        self.last_poll_at: str | None = None
        self.last_catalog_error: str | None = None
        self.worker_thread: threading.Thread | None = None
        self.worker_started_at: str | None = None
        self.worker_last_heartbeat_at: str | None = None
        self.worker_restart_count = 0
        self.worker_last_error: str | None = None
        self.storage_writable = True
        self.storage_error: str | None = None
        self.storage_degraded_at: str | None = None
        self.storage_recovered_at: str | None = None
        self.storage_failure_count = 0
        self.storage_autoorder_disarmed = False
        self.storage_last_probe_at: str | None = None
        self.memory_degraded = False
        self.memory_error: str | None = None
        self.memory_degraded_at: str | None = None
        self.memory_failure_count = 0
        self.memory_autoorder_disarmed = False

        try:
            self._reconcile_persistent_safety_state()
            self._reconcile_budget_ledger()
            self._bootstrap_stock_history()
            self._append_monitor_session_start()
            self._persist_all()
        except Exception as e:
            if _storage_capacity_error(e):
                self._mark_storage_fault(e, "startup persistence")
                self.log_error(f"startup persistence degraded: {e}")
            else:
                raise

    # ---------- persistence / safety ----------

    def _mark_storage_fault(self, exc: BaseException, context: str) -> None:
        detail = f"{context}: {type(exc).__name__}: {exc}"[:2000]
        stamp = now_iso()
        with self.state_lock:
            first = self.storage_writable
            self.storage_writable = False
            self.storage_error = detail
            self.storage_failure_count += 1
            self.storage_last_probe_at = stamp
            if first or not self.storage_degraded_at:
                self.storage_degraded_at = stamp
            if self.settings.get("autoOrderArmed"):
                self.settings["autoOrderArmed"] = False
                self.storage_autoorder_disarmed = True
            self.snapshot_generation += 1
            self.snapshot_cache_at = 0.0
        # stderr is the only output path that remains useful when the data drive is full.
        print(f"[storage-degraded] {detail}", file=sys.stderr, flush=True)

    def _mark_memory_fault(self, exc: BaseException, context: str) -> None:
        """Fail closed when the process cannot allocate memory.

        The control plane must never become blind while live auto-order remains armed.
        Drop the heavyweight snapshot cache first, disarm in memory immediately, then
        make a best-effort durable write of the disarmed setting.
        """
        detail = f"{context}: {type(exc).__name__}: {exc}"[:2000]
        stamp = now_iso()
        persist_needed = False
        with self.state_lock:
            self.memory_degraded = True
            self.memory_error = detail
            self.memory_failure_count += 1
            if not self.memory_degraded_at:
                self.memory_degraded_at = stamp
            if self.settings.get("autoOrderArmed"):
                self.settings["autoOrderArmed"] = False
                self.memory_autoorder_disarmed = True
                persist_needed = True
            # Releasing a cached full state is the fastest useful reclamation step.
            self.snapshot_cache = None
            self.snapshot_cache_at = 0.0
            self.snapshot_cache_generation = -1
            self.snapshot_generation += 1
        gc.collect()
        if persist_needed and self.storage_writable:
            try:
                atomic_write_json(self.settings_path, self.settings)
            except Exception as persist_exc:
                if _storage_capacity_error(persist_exc):
                    self._mark_storage_fault(persist_exc, "memory-fault disarm persistence")
        print(f"[memory-degraded] {detail}; auto-order disarmed", file=sys.stderr, flush=True)

    def _handle_runtime_exception(self, exc: BaseException, context: str) -> bool:
        if isinstance(exc, MemoryError):
            self._mark_memory_fault(exc, context)
            return True
        if _storage_capacity_error(exc):
            self._mark_storage_fault(exc, context)
            return True
        self.worker_last_error = f"{context}: {type(exc).__name__}: {exc}"[:2000]
        self.log_error(f"{context}: {traceback.format_exc()}")
        return False

    def _probe_storage_recovery(self) -> bool:
        """Probe data-dir durability and persist the fail-closed disarm before resuming."""
        probe = self.data / ".storage-health-probe.tmp"
        self.storage_last_probe_at = now_iso()
        try:
            durable_write_text(probe, "KSC storage probe\n")
            probe.unlink(missing_ok=True)
            # A previous ENOSPC may have happened after a checkout marker was created.
            # Reconcile that marker into REVIEW before normal polling resumes.
            self._reconcile_persistent_safety_state()
            self._reconcile_budget_ledger()
            with self.state_lock:
                self.settings["autoOrderArmed"] = False
            atomic_write_json(self.settings_path, self.settings)
        except Exception as e:
            try:
                probe.unlink(missing_ok=True)
            except Exception:
                pass
            if _storage_capacity_error(e):
                self._mark_storage_fault(e, "storage recovery probe")
            else:
                self.storage_error = f"storage recovery probe: {type(e).__name__}: {e}"[:2000]
                print(f"[storage-probe-error] {self.storage_error}", file=sys.stderr, flush=True)
            return False

        with self.state_lock:
            self.storage_writable = True
            self.storage_error = None
            self.storage_recovered_at = now_iso()
            self.snapshot_generation += 1
            self.snapshot_cache_at = 0.0
        self.force_poll_event.set()
        self.catalog_refresh_event.set()
        print("[storage-recovered] data directory is writable again; auto-order remains disarmed", file=sys.stderr, flush=True)
        return True

    def _target_key(self, plan: str, memory: str, storage: str, category: str = "kimsufi") -> str:
        category_key = normalize_category_key(category) or "kimsufi"
        legacy = f"{plan}|{memory}|{storage}"
        return legacy if category_key == "kimsufi" else f"{category_key}|{legacy}"

    def _target_hash(self, target_id: str) -> str:
        return hashlib.sha256(target_id.encode("utf-8")).hexdigest()[:16]

    def _review_lock_path(self, target_id: str) -> Path:
        return self.data / "locks" / f"{self._target_hash(target_id)}.review.lock"

    def _active_order_path(self, target_id: str) -> Path:
        return self.data / "locks" / f"{self._target_hash(target_id)}.active.order"

    def _receipt_glob(self, target_id: str) -> list[Path]:
        h = self._target_hash(target_id)
        return sorted((self.data / "receipts").glob(f"{h}-success-*.txt"))

    def _success_receipt_validation_error(self, receipt: Path, target_id: str) -> str:
        """Return an empty string only for a minimally complete historical receipt."""
        try:
            text = receipt.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return f"unreadable:{type(e).__name__}:{e}"
        lines = text.splitlines()
        if not lines or lines[0].strip() != "SUCCESS":
            return "missing_SUCCESS_header"
        fields: dict[str, str] = {}
        for line in lines[1:]:
            if "=" in line:
                key, value = line.split("=", 1)
                fields[key.strip()] = value.strip()
        if str(fields.get("Target", "")) != str(target_id):
            return "target_mismatch"
        raw_time = str(fields.get("Time", "") or "").strip()
        try:
            datetime.fromisoformat(raw_time)
        except Exception:
            return "time_missing_or_invalid"
        if not str(fields.get("Currency", "")).strip():
            return "currency_missing"
        raw_reserve = str(fields.get("BudgetReserve", "")).strip()
        try:
            reserve = float(raw_reserve)
        except (TypeError, ValueError):
            return "budget_reserve_missing_or_invalid"
        if not math.isfinite(reserve) or reserve < 0:
            return "budget_reserve_invalid"
        if not (
            str(fields.get("Confirmation", "") or "").strip()
            or str(fields.get("OrderId", "") or "").strip()
        ):
            return "success_confirmation_missing"
        return ""

    def _partition_success_receipts(self, target_id: str) -> tuple[list[Path], list[tuple[Path, str]]]:
        valid: list[Path] = []
        malformed: list[tuple[Path, str]] = []
        for receipt in self._receipt_glob(target_id):
            error = self._success_receipt_validation_error(receipt, target_id)
            if error:
                malformed.append((receipt, error))
            else:
                valid.append(receipt)
        return valid, malformed

    def _valid_success_receipts(self, target_id: str) -> list[Path]:
        return self._partition_success_receipts(target_id)[0]

    def _apply_receipt_quota_to_target(
        self, target_id: str, target: dict[str, Any]
    ) -> tuple[list[Path], list[tuple[Path, str]]]:
        valid, malformed = self._partition_success_receipts(target_id)
        target["completedQty"] = max(
            int(target.get("completedQty", 0) or 0), len(valid)
        )
        if malformed:
            details = ", ".join(
                f"{path.name} ({error})" for path, error in malformed
            )
            reason = (
                "Malformed historical success receipt requires manual REVIEW: "
                + details
            )
            review_path = self._review_lock_path(target_id)
            if not review_path.exists():
                durable_write_text(
                    review_path,
                    "REVIEW REQUIRED\n"
                    f"Recovered at={now_iso()}\n"
                    f"Target={target_id}\n"
                    "Malformed historical success receipt detected. Its existence "
                    "cannot safely mean either paid-success or no-order without "
                    "operator verification.\n"
                    f"Receipt(s): {details}\n",
                )
            target["review"] = True
            target["reviewReason"] = reason
            target["autoOrder"] = False
            target["lastOrderResult"] = "review"
            if self.settings.get("autoOrderArmed"):
                self.settings["autoOrderArmed"] = False
                atomic_write_json(self.settings_path, self.settings)
        return valid, malformed

    def _quarantine_malformed_receipt(self, receipt: Path, resolution: str) -> Path:
        quarantine = receipt.with_name(
            f"{receipt.name}.review-{resolution}-{uuid.uuid4().hex}.invalid"
        )
        os.replace(receipt, quarantine)
        return quarantine

    def _reconcile_persistent_safety_state(self) -> None:
        financial_uncertainty = False
        for tid, target in self.targets.items():
            target.setdefault("productFamily", "eco")
            target.setdefault("category", "kimsufi")
            target.setdefault("orderPriority", 50)
            target.setdefault("budgetReserveOverride", 0.0)
            target.setdefault("orderMemoryIncluded", False)
            target.setdefault("orderStorageIncluded", False)
            if "inheritPrice" not in target:
                target["inheritPrice"] = (
                    str(target.get("priceDuration", "")) == str(self.settings["orderDefaults"].get("priceDuration", ""))
                    and str(target.get("priceMode", "")) == str(self.settings["orderDefaults"].get("priceMode", ""))
                )
            receipts, malformed_receipts = self._apply_receipt_quota_to_target(tid, target)
            desired = max(1, int(target.get("desiredQty", 1) or 1))
            if int(target["completedQty"]) >= desired:
                # Startup/recovery reconciliation must converge to the same
                # terminal state as the final checkout gate. Do not leave a
                # completed target visually or persistently armed until a future
                # stock event happens to pass through _sync_persistent_order_state().
                target["autoOrder"] = False
                if not target.get("review"):
                    target["lastOrderResult"] = "quota_reached"
            review_path = self._review_lock_path(tid)
            active_path = self._active_order_path(tid)
            if active_path.exists() and not review_path.exists():
                durable_write_text(
                    review_path,
                    "REVIEW REQUIRED\n"
                    f"Recovered at={now_iso()}\n"
                    "An active-order marker survived a previous process. "
                    "The previous checkout result may be ambiguous.\n",
                )
            if review_path.exists():
                financial_uncertainty = True
                target["review"] = True
                target["autoOrder"] = False
                target["lastOrderResult"] = "review"
                try:
                    target["reviewReason"] = review_path.read_text(encoding="utf-8")[:4000]
                except Exception:
                    target["reviewReason"] = "Persistent review lock exists."

        if financial_uncertainty:
            # REVIEW represents account-level financial uncertainty. A restart
            # must not allow unrelated targets to resume automatic purchases
            # while any prior checkout still requires human verification.
            self.settings["autoOrderArmed"] = False

    def _reconcile_budget_ledger(self) -> None:
        """Rebuild missing budget entries from durable success receipts.

        Build and persist a candidate ledger before publishing it in memory.
        If the atomic write fails, self.budget_ledger remains unchanged so a
        later retry cannot mistake a RAM-only entry for durable accounting.
        """
        candidate = list(self.budget_ledger)
        known = {str(x.get("receipt", "")) for x in candidate if isinstance(x, dict)}
        changed = False
        for receipt in sorted((self.data / "receipts").glob("*-success-*.txt")):
            if receipt.name in known:
                continue
            try:
                fields = {}
                for line in receipt.read_text(encoding="utf-8", errors="replace").splitlines():
                    if "=" in line:
                        k, v = line.split("=", 1)
                        fields[k.strip()] = v.strip()
                target_id = str(fields.get("Target", "") or "")
                if not target_id:
                    continue
                if not receipt.name.startswith(f"{self._target_hash(target_id)}-success-"):
                    self.log_error(
                        f"budget receipt reconcile {receipt.name}: target hash mismatch"
                    )
                    continue
                validation_error = self._success_receipt_validation_error(receipt, target_id)
                if validation_error:
                    self.log_error(
                        f"budget receipt reconcile {receipt.name}: malformed success receipt ({validation_error})"
                    )
                    continue
                entry = {
                    "receipt": receipt.name,
                    "time": fields.get("Time", ""),
                    "targetId": target_id,
                    "currency": fields.get("Currency", ""),
                    "baseAmount": float(fields.get("BasePrice", "0") or 0),
                    "reservedAmount": float(fields.get("BudgetReserve", "0") or 0),
                    "priceDuration": fields.get("PriceDuration", ""),
                    "priceMode": fields.get("PriceMode", ""),
                }
                candidate.append(entry)
                known.add(receipt.name)
                changed = True
            except Exception as e:
                self.log_error(f"budget receipt reconcile {receipt.name}: {e}")
        if changed:
            atomic_write_json(self.budget_ledger_path, candidate)
            self.budget_ledger = candidate

    def _remove_budget_entries_for_receipts(self, receipt_names: set[str]) -> None:
        if not receipt_names:
            return
        candidate = [
            entry for entry in self.budget_ledger
            if not (
                isinstance(entry, dict)
                and str(entry.get("receipt", "")) in receipt_names
            )
        ]
        if len(candidate) == len(self.budget_ledger):
            return
        atomic_write_json(self.budget_ledger_path, candidate)
        self.budget_ledger = candidate

    def budget_summary(self) -> dict[str, Any]:
        policy = self.settings.get("budgetPolicy", {})
        currency = str(policy.get("currency", "EUR") or "EUR").upper()
        baseline = max(0.0, float(policy.get("baselineReserved", 0) or 0))
        ledger_reserved = sum(
            max(0.0, float(x.get("reservedAmount", 0) or 0))
            for x in self.budget_ledger
            if str(x.get("currency", "")).upper() == currency
        )
        foreign = sum(
            1 for x in self.budget_ledger
            if x.get("currency") and str(x.get("currency")).upper() != currency
        )
        used = round(baseline + ledger_reserved, 2)
        limit = max(0.0, float(policy.get("totalLimit", 0) or 0))
        remaining = None if limit <= 0 else round(max(0.0, limit - used), 2)
        return {
            "enabled": bool(policy.get("enabled")),
            "currency": currency,
            "totalLimit": limit,
            "baselineReserved": round(baseline, 2),
            "ledgerReserved": round(ledger_reserved, 2),
            "usedReserved": used,
            "remaining": remaining,
            "foreignEntryCount": foreign,
            "entries": list(reversed(self.budget_ledger[-20:])),
        }

    def _append_budget_entry(
        self, receipt_name: str, target_id: str, base_amount: float,
        reserved_amount: float, currency: str, price_duration: str, price_mode: str
    ) -> None:
        if any(str(x.get("receipt", "")) == receipt_name for x in self.budget_ledger):
            return
        entry = {
            "receipt": receipt_name,
            "time": now_iso(),
            "targetId": target_id,
            "currency": currency,
            "baseAmount": round(float(base_amount), 2),
            "reservedAmount": round(float(reserved_amount), 2),
            "priceDuration": price_duration,
            "priceMode": price_mode,
        }
        candidate = list(self.budget_ledger)
        candidate.append(entry)
        # Publish in RAM only after the durable atomic replace succeeds.
        atomic_write_json(self.budget_ledger_path, candidate)
        self.budget_ledger = candidate

    def _bootstrap_stock_history(self) -> None:
        """Reconcile legacy events.csv into the v0.5 stock-history stream.

        This runs on every start, but only appends stock transitions that are
        missing from stock-history.jsonl. It also repairs the narrow crash
        window where events.csv was flushed but the JSONL append was not.
        """
        if not self.events_path.exists():
            return
        known: set[str] = set()
        if self.stock_history_path.exists():
            try:
                with self.stock_history_path.open("r", encoding="utf-8") as f:
                    for line in f:
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        event = str(obj.get("event", "")).upper()
                        if event in {"AVAILABLE", "SOLD_OUT", "DC_CHANGE"}:
                            known.add(_stock_record_key(obj))
            except Exception as e:
                self.log_error(f"stock history reconcile read: {e}")

        missing: list[dict[str, Any]] = []
        try:
            with self.events_path.open("r", newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    event = str(row.get("Event", "")).strip().upper()
                    if event not in {"AVAILABLE", "SOLD_OUT", "DC_CHANGE"}:
                        continue
                    rec = {
                        "time": str(row.get("Timestamp", "")).strip(),
                        "event": event,
                        "targetId": str(row.get("TargetId", "")).strip(),
                        "datacenters": split_dcs(str(row.get("Datacenters", ""))),
                        "note": str(row.get("Note", "")).strip(),
                        "pollIntervalSeconds": None,
                        "source": "events.csv-reconcile",
                    }
                    key = _stock_record_key(rec)
                    if key not in known:
                        known.add(key)
                        missing.append(rec)
        except Exception as e:
            self.log_error(f"stock history reconcile: {e}")
            return
        if not missing:
            return
        with self.stock_history_lock:
            with self.stock_history_path.open("a", encoding="utf-8") as f:
                for rec in missing:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._stock_history_cache_key = None
            self._stock_history_cache = []

    def _append_monitor_session_start(self) -> None:
        rec = {
            "time": self.started_at,
            "event": "SESSION_START",
            "targetId": "",
            "datacenters": [],
            "note": "Watcher process started; continuity across the preceding offline interval is unobserved.",
            "pollIntervalSeconds": int(self.settings.get("pollIntervalSeconds", 30) or 30),
            "source": "v0.5",
            "sessionId": uuid.uuid4().hex,
        }
        try:
            with self.stock_history_lock:
                with self.stock_history_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._stock_history_cache_key = None
                self._stock_episode_cache_key = None
        except Exception as e:
            self.log_error(f"stock session marker: {e}")

    def _append_stock_observation(
        self, timestamp: str, event: str, target_id: str, dcs: str, note: str
    ) -> None:
        if event not in {"AVAILABLE", "SOLD_OUT", "DC_CHANGE"} or not target_id:
            return
        rec = {
            "time": timestamp,
            "event": event,
            "targetId": target_id,
            "datacenters": split_dcs(dcs),
            "note": note,
            "pollIntervalSeconds": int(self.settings.get("pollIntervalSeconds", 30) or 30),
            "source": "v0.5",
        }
        try:
            with self.stock_history_lock:
                with self.stock_history_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._stock_history_cache_key = None
        except Exception as e:
            self.log_error(f"stock history append: {e}")

    def _read_stock_history(self) -> list[dict[str, Any]]:
        if not self.stock_history_path.exists():
            return []
        try:
            st = self.stock_history_path.stat()
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        with self.stock_history_lock:
            if self._stock_history_cache_key == key:
                # Records are treated as immutable by analytics/replay builders. Returning
                # the cache directly avoids duplicating a potentially large history list.
                return self._stock_history_cache
            out: list[dict[str, Any]] = []
            try:
                with self.stock_history_path.open("r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if str(obj.get("event", "")).upper() not in {"AVAILABLE", "SOLD_OUT", "DC_CHANGE", "SESSION_START"}:
                            continue
                        out.append(obj)
            except Exception as e:
                self.log_error(f"stock history read: {e}")
                return []
            out.sort(key=lambda x: _safe_event_epoch(x.get("time")))
            self._stock_history_cache_key = key
            self._stock_history_cache = out
            return self._stock_history_cache

    def _stock_episodes(self) -> list[dict[str, Any]]:
        """Cache the expensive history->episode reconstruction by file identity."""
        records = self._read_stock_history()
        key = self._stock_history_cache_key
        if key is not None and self._stock_episode_cache_key == key:
            return self._stock_episode_cache
        with self.analytics_cache_lock:
            key = self._stock_history_cache_key
            if key is not None and self._stock_episode_cache_key == key:
                return self._stock_episode_cache
            episodes = build_stock_episodes(records)
            # A concurrent append invalidates the key; never publish the rebuilt
            # episodes under a newer file identity.
            if key is not None and key == self._stock_history_cache_key:
                self._stock_episode_cache_key = key
                self._stock_episode_cache = episodes
            return episodes

    def _analytics_target_label(self, target_id: str) -> str:
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
        if not t:
            return target_id
        parts = [str(t.get("name") or t.get("planCode") or target_id)]
        if t.get("memory"):
            parts.append(humanize_memory(str(t.get("memory"))))
        if t.get("storage"):
            parts.append(humanize_storage(str(t.get("storage"))))
        return " · ".join(x for x in parts if x and x != "—")

    def _prediction_dc_fit(self, episodes: list[dict[str, Any]], now_epoch: float, half_life_days: float) -> float:
        weighted_total = 0.0
        weighted_fit = 0.0
        for ep in episodes:
            dcs = list(ep.get("datacenters", []))
            if not dcs:
                continue
            start_epoch = float(ep.get("startEpoch", 0) or 0)
            age_days = max(0.0, (now_epoch - start_epoch) / 86400.0)
            weight = math.exp(-math.log(2.0) * age_days / max(1.0, half_life_days))
            weighted_total += weight
            dc, _ = self.choose_datacenter(dcs)
            if dc:
                weighted_fit += weight
        if weighted_total <= 0:
            return 50.0
        return round(100.0 * weighted_fit / weighted_total, 1)

    def stock_predictions(
        self, episodes: list[dict[str, Any]], lookback_days: int = 90, now_epoch: float | None = None
    ) -> list[dict[str, Any]]:
        """Build an empirical, explainable Watch Index for each historical target.

        This is deliberately not a probability model. It ranks how attractive the
        current/future time slot is for watching based on observed restock timing,
        cadence, datacenter-policy fit and capture margin versus the polling period.
        """
        now_epoch = float(now_epoch if now_epoch is not None else time.time())
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400
        target_ids = sorted({str(e.get("targetId", "")) for e in episodes if e.get("targetId")})
        poll = max(1, int(self.settings.get("pollIntervalSeconds", 30) or 30))
        half_life_days = 30.0 if lookback_days <= 0 else max(3.0, min(60.0, lookback_days / 2.0))
        out: list[dict[str, Any]] = []

        for tid in target_ids:
            target_eps = [
                e for e in episodes
                if e.get("targetId") == tid
                and (cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff)
            ]
            if not target_eps:
                continue
            target_eps.sort(key=lambda e: float(e.get("startEpoch", 0) or 0))
            dc_fit = self._prediction_dc_fit(target_eps, now_epoch, half_life_days)
            pred = build_watch_prediction(
                target_eps, now_epoch=now_epoch, current_poll_seconds=poll,
                half_life_days=half_life_days, dc_fit_score=dc_fit, horizon_hours=24
            )
            pred["targetId"] = tid
            pred["label"] = self._analytics_target_label(tid)
            out.append(pred)

        out.sort(key=lambda x: (-float(x.get("watchIndex", 0) or 0), -float(x.get("confidence", 0) or 0), str(x.get("targetId", ""))))
        for i, row in enumerate(out, start=1):
            row["rank"] = i
        return out

    def stock_analytics(self, target_id: str = "", lookback_days: int = 30) -> dict[str, Any]:
        episodes = self._stock_episodes()
        now_epoch = time.time()
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400

        all_target_ids = sorted({str(e.get("targetId", "")) for e in episodes if e.get("targetId")})
        if target_id:
            episodes_for_target = [e for e in episodes if e.get("targetId") == target_id]
        else:
            episodes_for_target = episodes

        period = [e for e in episodes_for_target if cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff]
        open_now = [e for e in episodes_for_target if not e.get("closed")]
        closed = [e for e in period if e.get("closed") and e.get("observedSeconds") is not None]
        duration_eligible = [e for e in closed if not e.get("continuityUncertain")]
        durations = [float(e["observedSeconds"]) for e in duration_eligible]

        dc_counts: dict[str, int] = {}
        weekday_counts = [0] * 7
        hour_counts = [0] * 24
        heatmap = [[0] * 24 for _ in range(7)]
        for ep in period:
            for dc in ep.get("datacenters", []):
                dc_counts[dc] = dc_counts.get(dc, 0) + 1
            dt = _parse_event_datetime(ep.get("start"))
            if dt is not None:
                wd = dt.weekday()
                hr = dt.hour
                weekday_counts[wd] += 1
                hour_counts[hr] += 1
                heatmap[wd][hr] += 1

        most_active_dc = ""
        if dc_counts:
            most_active_dc = sorted(dc_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        hottest_slot = None
        best = 0
        for wd in range(7):
            for hr in range(24):
                if heatmap[wd][hr] > best:
                    best = heatmap[wd][hr]
                    hottest_slot = {"weekday": wd, "hour": hr, "count": best}

        latest_seen = max((str(e.get("start", "")) for e in period), default="")
        latest_sold = max((str(e.get("end", "")) for e in closed if e.get("end")), default="")
        recent = sorted(period + [e for e in open_now if e not in period], key=lambda e: float(e.get("startEpoch", 0)), reverse=True)[:60]
        for ep in recent:
            if not ep.get("closed"):
                ep["currentObservedSeconds"] = max(0, int(now_epoch - float(ep.get("startEpoch", now_epoch))))

        target_rows = []
        for tid in all_target_ids:
            count = sum(1 for e in episodes if e.get("targetId") == tid)
            target_rows.append({"id": tid, "label": self._analytics_target_label(tid), "episodeCount": count})

        predictions = self.stock_predictions(episodes, lookback_days=lookback_days, now_epoch=now_epoch)
        selected_prediction = next((x for x in predictions if x.get("targetId") == target_id), None) if target_id else (predictions[0] if predictions else None)

        summary = {
            "episodeCount": len(period),
            "closedEpisodeCount": len(closed),
            "durationEligibleCount": len(duration_eligible),
            "continuityUncertainClosedCount": sum(1 for e in closed if e.get("continuityUncertain")),
            "currentlyOpenCount": len(open_now),
            "totalObservedSeconds": int(sum(durations)),
            "averageObservedSeconds": round(sum(durations) / len(durations), 1) if durations else None,
            "medianObservedSeconds": round(statistics.median(durations), 1) if durations else None,
            "shortestObservedSeconds": int(min(durations)) if durations else None,
            "longestObservedSeconds": int(max(durations)) if durations else None,
            "mostActiveDatacenter": most_active_dc,
            "hottestSlot": hottest_slot,
            "latestAvailableAt": latest_seen or None,
            "latestSoldOutAt": latest_sold or None,
        }
        return {
            "targetId": target_id,
            "lookbackDays": lookback_days,
            "generatedAt": now_iso(),
            "summary": summary,
            "datacenterCounts": dict(sorted(dc_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "weekdayCounts": weekday_counts,
            "hourCounts": hour_counts,
            "heatmap": heatmap,
            "recentEpisodes": recent,
            "targets": target_rows,
            "predictions": predictions,
            "selectedPrediction": selected_prediction,
            "predictionClock": "UTC",
            "predictionModel": {
                "name": "watch-index-v1",
                "horizonHours": 24,
                "weights": {"slotActivity": 0.40, "cadenceDue": 0.30, "dcFit": 0.15, "captureMargin": 0.15},
                "orderIndependent": True,
            },
            "currentPollIntervalSeconds": int(self.settings.get("pollIntervalSeconds", 30) or 30),
            "notes": {
                "duration": "Observed detection-to-detection span; closed windows only are used for duration statistics.",
                "uncertainty": "v0.5+ records polling interval per boundary. Legacy backfilled events may not have historical interval metadata.",
                "prediction": "Watch Index is an empirical ranking, not a probability. Prediction clock uses UTC and never triggers orders.",
            },
        }

    def strategy_replay(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Replay observed stock windows against hypothetical polling/DC strategies.

        The replay is intentionally observational: it only evaluates restock windows
        that were actually observed in history. It cannot infer windows that the
        historical watcher never saw, so faster-than-historical polling is not
        presented as proof that more *unknown* restocks would have been found.
        """
        target_id = str(payload.get("targetId", "")).strip()
        if not target_id:
            raise ValueError("targetId is required for replay")
        try:
            lookback_days = max(0, min(3650, int(payload.get("lookbackDays", 30))))
        except Exception:
            lookback_days = 30
        raw_intervals = payload.get("intervals", [5, 10, 15, 30, 60, 120])
        if not isinstance(raw_intervals, list):
            raw_intervals = [raw_intervals]
        intervals = sorted({max(1, min(3600, int(x))) for x in raw_intervals if str(x).strip()})
        if not intervals:
            intervals = [30]
        retain_percent = max(50.0, min(100.0, float(payload.get("retainPercent", 95) or 95)))
        max_calls_day = max(0, int(payload.get("maxCallsPerDay", 0) or 0))

        scenario = payload.get("dcStrategy")
        if not isinstance(scenario, dict) or str(scenario.get("mode", "current")) == "current":
            with self.state_lock:
                scenario = json.loads(json.dumps(self.settings.get("dcStrategy", {})))
            scenario["source"] = "current"
        else:
            scenario = normalize_replay_dc_strategy(scenario, KNOWN_DCS)
            scenario["source"] = "custom"

        now_epoch = time.time()
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400
        episodes = [
            e for e in self._stock_episodes()
            if e.get("targetId") == target_id
            and e.get("closed")
            and e.get("observedSeconds") is not None
            and (cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff)
        ]
        episodes.sort(key=lambda e: float(e.get("startEpoch", 0) or 0))

        usable: list[dict[str, Any]] = []
        skipped_continuity = 0
        dc_unknown = 0
        for ep in episodes:
            if ep.get("continuityUncertain"):
                skipped_continuity += 1
                continue
            replay_ep = build_replay_episode(ep, scenario)
            if replay_ep.get("dcUnknown"):
                dc_unknown += 1
                if str(scenario.get("mode", "any")) != "any":
                    continue
            usable.append(replay_ep)

        rows: list[dict[str, Any]] = []
        for interval in intervals:
            nominal_probs = []
            lower_probs = []
            upper_probs = []
            bound_known = 0
            dc_eligible = 0
            detail = []
            for ep in usable:
                eligible = bool(ep.get("dcEligible"))
                if eligible:
                    dc_eligible += 1
                nominal = phase_capture_probability(ep.get("nominalSegments", []) if eligible else [], interval)
                nominal_probs.append(nominal)
                lower = upper = None
                if ep.get("boundsKnown"):
                    bound_known += 1
                    lower = phase_capture_probability(ep.get("lowerSegments", []) if eligible else [], interval)
                    upper = phase_capture_probability(ep.get("upperSegments", []) if eligible else [], interval)
                    lower_probs.append(lower)
                    upper_probs.append(upper)
                detail.append({
                    "start": ep.get("start"),
                    "end": ep.get("end"),
                    "observedSeconds": ep.get("observedSeconds"),
                    "datacenters": ep.get("datacenters", []),
                    "dcEligible": eligible,
                    "dcUnknown": ep.get("dcUnknown", False),
                    "nominalCapturePercent": round(100.0 * nominal, 1),
                    "conservativeCapturePercent": round(100.0 * lower, 1) if lower is not None else None,
                    "optimisticCapturePercent": round(100.0 * upper, 1) if upper is not None else None,
                    "startPollSeconds": ep.get("startPollSeconds"),
                    "endPollSeconds": ep.get("endPollSeconds"),
                })

            denom = len(usable)
            nominal_rate = 100.0 * sum(nominal_probs) / denom if denom else 0.0
            conservative_rate = 100.0 * sum(lower_probs) / bound_known if bound_known else None
            optimistic_rate = 100.0 * sum(upper_probs) / bound_known if bound_known else None
            calls_day = int(math.ceil(86400 / interval))
            rows.append({
                "intervalSeconds": interval,
                "callsPerDayPerTarget": calls_day,
                "comparableEpisodeCount": denom,
                "dcEligibleEpisodeCount": dc_eligible,
                "dcEligibleRatePercent": round(100.0 * dc_eligible / denom, 1) if denom else 0.0,
                "nominalExpectedCaptureCount": round(sum(nominal_probs), 2),
                "nominalCaptureRatePercent": round(nominal_rate, 1),
                "conservativeCaptureRatePercent": round(conservative_rate, 1) if conservative_rate is not None else None,
                "optimisticCaptureRatePercent": round(optimistic_rate, 1) if optimistic_rate is not None else None,
                "boundKnownEpisodeCount": bound_known,
                "boundCoveragePercent": round(100.0 * bound_known / denom, 1) if denom else 0.0,
                "details": detail,
                "recommended": False,
            })

        recommendation = choose_replay_interval(rows, retain_percent=retain_percent, max_calls_per_day=max_calls_day)
        if recommendation:
            for row in rows:
                row["recommended"] = row["intervalSeconds"] == recommendation["intervalSeconds"]

        best_rate = max((float(r.get("nominalCaptureRatePercent", 0) or 0) for r in rows), default=0.0)
        return {
            "generatedAt": now_iso(),
            "targetId": target_id,
            "targetLabel": self._analytics_target_label(target_id),
            "lookbackDays": lookback_days,
            "dcStrategy": scenario,
            "episodeCountRaw": len(episodes),
            "comparableEpisodeCount": len(usable),
            "skippedContinuityUncertain": skipped_continuity,
            "dcUnknownExcluded": dc_unknown if str(scenario.get("mode", "any")) != "any" else 0,
            "retainPercent": retain_percent,
            "maxCallsPerDay": max_calls_day,
            "bestNominalCaptureRatePercent": round(best_rate, 1),
            "recommendation": recommendation,
            "rows": rows,
            "model": {
                "name": "strategy-replay-v1",
                "phaseModel": "analytic-uniform-phase",
                "dcTimelineAware": True,
                "boundaryModel": "conservative=trim sold-out boundary; optimistic=extend available-start boundary",
                "orderIndependent": True,
            },
            "notes": {
                "observedOnly": "Replay only evaluates restock windows already observed by the historical watcher; it cannot recover unobserved restocks.",
                "fasterPolling": "A faster hypothetical interval can improve phase capture of known windows, but does not prove historical missed windows would have been found.",
                "dcUnknown": "For DC-specific strategies, historical episodes without DC evidence are excluded rather than guessed.",
                "bounds": "Conservative/optimistic rates use v0.5+ boundary polling metadata when available; nominal rate uses the detected window itself.",
            },
        }

    def portfolio_replay(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Replay current auto-order targets together using their priority/quantity.

        This simulation uses nominal observed stock/DC windows and exact integer
        polling phases. It never calls the order CLI. Budget reserve amounts are
        taken only from already-known target state; when a finite simulated budget
        is requested, targets without a defensible reserve amount are not guessed.
        """
        interval = max(1, min(3600, int(payload.get("intervalSeconds", self.settings.get("pollIntervalSeconds", 30)) or 30)))
        lookback_days = max(0, min(3650, int(payload.get("lookbackDays", 30) or 30)))
        budget_input = payload.get("budget", None)
        if budget_input is None or str(budget_input).strip() == "":
            summary = self.budget_summary()
            budget = float(summary.get("remaining") or 0) if summary.get("enabled") and summary.get("remaining") is not None else 0.0
            budget_source = "current_remaining" if budget > 0 else "unlimited"
        else:
            budget = max(0.0, float(budget_input or 0))
            budget_source = "custom" if budget > 0 else "unlimited"

        with self.state_lock:
            strategy = json.loads(json.dumps(self.settings.get("dcStrategy", {})))
            target_states = {tid: dict(t) for tid, t in self.targets.items() if t.get("autoOrder")}
            budget_policy = dict(self.settings.get("budgetPolicy", {}))
        strategy["source"] = "current"
        currency = str(budget_policy.get("currency", "EUR") or "EUR").upper()

        now_epoch = time.time()
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400
        all_eps = self._stock_episodes()
        episodes_by_target: dict[str, list[dict[str, Any]]] = {}
        for tid in target_states:
            eps = [
                e for e in all_eps
                if e.get("targetId") == tid and e.get("closed") and not e.get("continuityUncertain")
                and (cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff)
            ]
            episodes_by_target[tid] = eps

        sim_targets: dict[str, dict[str, Any]] = {}
        skipped_no_history = []
        for tid, t in target_states.items():
            if not episodes_by_target.get(tid):
                skipped_no_history.append(tid)
                continue
            reserve = simulation_budget_reserve(t, budget_policy, currency)
            sim_targets[tid] = {
                "id": tid,
                "label": self._analytics_target_label(tid),
                "priority": max(0, min(100, int(t.get("orderPriority", 50)))),
                "desiredQty": max(1, min(50, int(t.get("desiredQty", 1)))),
                "reserveAmount": reserve,
            }

        target_acc = {
            tid: {"purchases": 0.0, "phasesWithPurchase": 0, "budgetBlocked": 0.0, "quotaBlocked": 0.0,
                  "capturedOpportunities": 0.0, "reserveUnknownBlocked": 0.0}
            for tid in sim_targets
        }
        portfolio_purchases = 0.0
        portfolio_budget_used = 0.0
        portfolio_captured = 0.0
        same_cycle_groups = 0.0
        phase_count = interval  # exact integer-second phase sweep

        # Build nominal eligible segments once; DC_CHANGE is preserved.
        replay_eps: dict[str, list[dict[str, Any]]] = {}
        for tid, eps in episodes_by_target.items():
            if tid not in sim_targets:
                continue
            replay_eps[tid] = [build_replay_episode(ep, strategy) for ep in eps]

        for phase in range(phase_count):
            opportunities = []
            for tid, eps in replay_eps.items():
                for idx, ep in enumerate(eps):
                    if not ep.get("dcEligible"):
                        continue
                    hit = first_poll_hit(ep.get("nominalSegments", []), interval, phase)
                    if hit is not None:
                        opportunities.append((hit, -sim_targets[tid]["priority"], tid, idx))
            opportunities.sort()
            acquired = {tid: 0 for tid in sim_targets}
            any_purchase = {tid: False for tid in sim_targets}
            remaining = budget
            used = 0.0
            purchases_this_phase = 0
            captured_this_phase = 0

            i = 0
            while i < len(opportunities):
                hit_time = opportunities[i][0]
                group = []
                while i < len(opportunities) and abs(opportunities[i][0] - hit_time) < 1e-6:
                    group.append(opportunities[i]); i += 1
                if len(group) > 1:
                    same_cycle_groups += 1
                # Already sorted by -priority, then target id.
                for _, _, tid, _ in group:
                    captured_this_phase += 1
                    target_acc[tid]["capturedOpportunities"] += 1
                    target = sim_targets[tid]
                    if acquired[tid] >= target["desiredQty"]:
                        target_acc[tid]["quotaBlocked"] += 1
                        continue
                    reserve = target.get("reserveAmount")
                    if budget > 0:
                        if reserve is None:
                            target_acc[tid]["reserveUnknownBlocked"] += 1
                            continue
                        if float(reserve) > remaining + 1e-9:
                            target_acc[tid]["budgetBlocked"] += 1
                            continue
                    acquired[tid] += 1
                    purchases_this_phase += 1
                    target_acc[tid]["purchases"] += 1
                    any_purchase[tid] = True
                    if budget > 0 and reserve is not None:
                        remaining -= float(reserve)
                        used += float(reserve)
            for tid, yes in any_purchase.items():
                if yes:
                    target_acc[tid]["phasesWithPurchase"] += 1
            portfolio_purchases += purchases_this_phase
            portfolio_budget_used += used
            portfolio_captured += captured_this_phase

        rows = []
        for tid, target in sorted(sim_targets.items(), key=lambda kv: (-kv[1]["priority"], kv[0])):
            a = target_acc[tid]
            rows.append({
                **target,
                "historicalEpisodeCount": len(replay_eps.get(tid, [])),
                "averagePurchases": round(a["purchases"] / phase_count, 3),
                "purchasePhaseRatePercent": round(100.0 * a["phasesWithPurchase"] / phase_count, 1),
                "averageCapturedOpportunities": round(a["capturedOpportunities"] / phase_count, 3),
                "averageBudgetBlocked": round(a["budgetBlocked"] / phase_count, 3),
                "averageQuotaBlocked": round(a["quotaBlocked"] / phase_count, 3),
                "averageReserveUnknownBlocked": round(a["reserveUnknownBlocked"] / phase_count, 3),
            })

        return {
            "generatedAt": now_iso(),
            "intervalSeconds": interval,
            "phaseCount": phase_count,
            "lookbackDays": lookback_days,
            "budget": budget,
            "budgetSource": budget_source,
            "currency": currency,
            "dcStrategy": strategy,
            "autoOrderTargetCount": len(target_states),
            "simulatedTargetCount": len(sim_targets),
            "skippedNoHistory": skipped_no_history,
            "averagePortfolioPurchases": round(portfolio_purchases / phase_count, 3) if phase_count else 0.0,
            "averagePortfolioBudgetUsed": round(portfolio_budget_used / phase_count, 2) if phase_count else 0.0,
            "averageCapturedOpportunities": round(portfolio_captured / phase_count, 3) if phase_count else 0.0,
            "averageSameCycleCompetitionGroups": round(same_cycle_groups / phase_count, 3) if phase_count else 0.0,
            "targets": rows,
            "model": {
                "name": "portfolio-replay-v1",
                "phaseModel": "exact-integer-second-phase-sweep",
                "windowModel": "nominal-observed",
                "usesCurrentPriorities": True,
                "usesCurrentDesiredQty": True,
                "usesCurrentDcStrategy": True,
                "orderIndependent": True,
            },
            "notes": {
                "priority": "Priority affects opportunities landing in the same polling instant; earlier historical opportunities can still consume budget before a later higher-priority target appears.",
                "budget": "With a finite simulated budget, a target needs a known reserve amount (override, prior budget preflight, or resolved price amount). Unknown reserve is blocked rather than guessed.",
                "desiredQty": "Replay starts each phase from zero simulated purchases and uses the current desiredQty as the scenario quota; completedQty is intentionally ignored.",
                "observedOnly": "Only historically observed windows are replayed; unobserved past restocks cannot be reconstructed.",
            },
        }

    def optimize_strategies(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Search replay-only polling/DC/priority/budget strategy combinations.

        The optimizer is intentionally isolated from live ordering. It reads
        historical stock windows and current target preferences, but never
        mutates settings/targets and never calls the order CLI.
        """
        lookback_days = max(0, min(3650, int(payload.get("lookbackDays", 30) or 30)))
        raw_intervals = payload.get("intervals", [5, 10, 15, 30, 60, 120])
        if not isinstance(raw_intervals, list):
            raw_intervals = [raw_intervals]
        intervals = sorted({max(1, min(3600, int(x))) for x in raw_intervals if str(x).strip()}) or [30]
        retain_percent = max(50.0, min(100.0, float(payload.get("retainPercent", 95) or 95)))
        max_candidates = max(50, min(20000, int(payload.get("maxCandidates", 5000) or 5000)))
        dc_search = str(payload.get("dcSearch", "balanced") or "balanced").lower()
        if dc_search not in {"current", "balanced", "extended"}:
            dc_search = "balanced"
        priority_search = str(payload.get("prioritySearch", "heuristic") or "heuristic").lower()
        if priority_search not in {"current", "heuristic", "exhaustive"}:
            priority_search = "heuristic"

        with self.state_lock:
            current_strategy = json.loads(json.dumps(self.settings.get("dcStrategy", {})))
            target_states = {tid: dict(t) for tid, t in self.targets.items() if t.get("autoOrder")}
            budget_policy = dict(self.settings.get("budgetPolicy", {}))
        currency = str(budget_policy.get("currency", "EUR") or "EUR").upper()
        if not target_states:
            raise ValueError("No current auto-order targets are configured.")

        now_epoch = time.time()
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400
        all_eps = self._stock_episodes()
        episodes_by_target: dict[str, list[dict[str, Any]]] = {}
        for tid in target_states:
            episodes_by_target[tid] = [
                e for e in all_eps
                if e.get("targetId") == tid and e.get("closed") and not e.get("continuityUncertain")
                and (cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff)
            ]

        sim_targets: dict[str, dict[str, Any]] = {}
        skipped_no_history: list[str] = []
        for tid, t in target_states.items():
            eps = episodes_by_target.get(tid, [])
            if not eps:
                skipped_no_history.append(tid)
                continue
            reserve = simulation_budget_reserve(t, budget_policy, currency)
            sim_targets[tid] = {
                "id": tid,
                "label": self._analytics_target_label(tid),
                "preferencePriority": max(0, min(100, int(t.get("orderPriority", 50)))),
                "desiredQty": max(1, min(50, int(t.get("desiredQty", 1)))),
                "reserveAmount": reserve,
                "historicalEpisodeCount": len(eps),
            }
        if not sim_targets:
            raise ValueError("No auto-order targets have comparable historical windows in this range.")

        # DC candidates are derived only from observed history/current policy.
        dc_counts: dict[str, int] = {}
        for tid in sim_targets:
            for ep in episodes_by_target.get(tid, []):
                for dc in ep.get("datacenters", []) or []:
                    key = str(dc).lower()
                    dc_counts[key] = dc_counts.get(key, 0) + 1
        observed_dcs = [x for x, _ in sorted(dc_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        dc_candidates: list[tuple[str, dict[str, Any]]] = []
        seen_dc: set[str] = set()
        def add_dc(label: str, strategy: dict[str, Any]) -> None:
            norm = normalize_replay_dc_strategy(strategy, KNOWN_DCS)
            sig = json.dumps(norm, sort_keys=True, separators=(",", ":"))
            if sig not in seen_dc:
                seen_dc.add(sig); dc_candidates.append((label, norm))
        add_dc("当前策略", current_strategy)
        if dc_search != "current":
            add_dc("任意机房", {"mode": "any", "selected": [], "priority": KNOWN_DCS, "fallback": "wait"})
            for dc in observed_dcs[:10]:
                add_dc(f"固定 {dc.upper()}", {"mode": "fixed", "fixed": dc, "selected": [], "priority": KNOWN_DCS, "fallback": "wait"})
            selected = [str(x).lower() for x in current_strategy.get("selected", [])]
            if selected:
                add_dc("当前集合白名单", {"mode": "whitelist", "selected": selected, "priority": current_strategy.get("priority", KNOWN_DCS), "fallback": "wait"})
                add_dc("当前集合优先+等待", {"mode": "priority", "selected": selected, "priority": current_strategy.get("priority", KNOWN_DCS), "fallback": "wait"})
                add_dc("当前集合优先+回退", {"mode": "priority", "selected": selected, "priority": current_strategy.get("priority", KNOWN_DCS), "fallback": "any"})
            if dc_search == "extended":
                for dc in observed_dcs[:8]:
                    add_dc(f"排除 {dc.upper()}", {"mode": "exclude", "selected": [dc], "priority": KNOWN_DCS, "fallback": "wait"})

        # Budget candidates: custom values or data-derived breakpoints.
        raw_budgets = payload.get("budgets", None)
        budgets: list[float] = []
        if isinstance(raw_budgets, list):
            for x in raw_budgets:
                try: budgets.append(max(0.0, round(float(x), 2)))
                except Exception: pass
        if not budgets:
            budgets = [0.0]  # unlimited
            summary = self.budget_summary()
            if summary.get("enabled") and summary.get("remaining") is not None and float(summary.get("remaining") or 0) > 0:
                budgets.append(round(float(summary["remaining"]), 2))
            unit_reserves: list[float] = []
            for t in sim_targets.values():
                if t.get("reserveAmount") is not None:
                    unit_reserves.extend([float(t["reserveAmount"])] * min(int(t["desiredQty"]), 6))
            unit_reserves.sort()
            running = 0.0
            for value in unit_reserves[:8]:
                running += value
                budgets.append(round(running, 2))
        budgets = sorted(set(budgets), key=lambda x: (x == 0.0, x))
        if len(budgets) > 10:
            # Keep representative lower/middle/upper breakpoints plus unlimited.
            finite = [x for x in budgets if x > 0]
            pick = {finite[0], finite[-1]} if finite else set()
            for frac in (0.25, 0.5, 0.75):
                if finite: pick.add(finite[min(len(finite)-1, int(round((len(finite)-1)*frac)))])
            budgets = sorted(pick) + ([0.0] if 0.0 in budgets else [])

        # Candidate execution priority profiles. Objective weights remain the
        # user's current priorities, so search cannot redefine user preference.
        tids = list(sim_targets)
        def profile_from_order(name: str, order: list[str]) -> dict[str, Any]:
            values = {}
            for i, tid in enumerate(order):
                values[tid] = max(0, 100 - i * (100 // max(1, len(order))))
            return {"name": name, "order": order, "priorities": values}
        priority_profiles: list[dict[str, Any]] = []
        seen_orders: set[tuple[str, ...]] = set()
        def add_profile(name: str, order: list[str], exact: dict[str, int] | None = None) -> None:
            key = tuple(order)
            if key in seen_orders: return
            seen_orders.add(key)
            if exact is None:
                priority_profiles.append(profile_from_order(name, order))
            else:
                priority_profiles.append({"name": name, "order": order, "priorities": dict(exact)})
        current_order = sorted(tids, key=lambda tid: (-sim_targets[tid]["preferencePriority"], tid))
        add_profile("当前优先级", current_order, {tid: sim_targets[tid]["preferencePriority"] for tid in tids})
        if priority_search != "current":
            add_profile("等优先级", sorted(tids), {tid: 50 for tid in tids})
            known_first = sorted(tids, key=lambda tid: (sim_targets[tid]["reserveAmount"] is None, float(sim_targets[tid]["reserveAmount"] or 1e30), tid))
            add_profile("低预算优先", known_first)
            add_profile("高预算优先", list(reversed(known_first)))
            scarce = sorted(tids, key=lambda tid: (sim_targets[tid]["historicalEpisodeCount"], tid))
            add_profile("稀缺目标优先", scarce)
            add_profile("高频目标优先", list(reversed(scarce)))
        if priority_search == "exhaustive" and len(tids) <= 5:
            for perm in permutations(sorted(tids)):
                add_profile("穷举 " + " > ".join(sim_targets[x]["label"] for x in perm), list(perm))

        # Replay episode cache per DC strategy.
        replay_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
        def replay_eps_for(strategy: dict[str, Any], tid: str) -> list[dict[str, Any]]:
            sig = json.dumps(strategy, sort_keys=True, separators=(",", ":"))
            key = (sig, tid)
            if key not in replay_cache:
                replay_cache[key] = [build_replay_episode(ep, strategy) for ep in episodes_by_target.get(tid, [])]
            return replay_cache[key]

        def simulate(interval: int, strategy: dict[str, Any], priorities: dict[str, int], budget: float) -> dict[str, Any]:
            phase_count = interval
            acc = {tid: {"purchases": 0.0, "budgetBlocked": 0.0, "captured": 0.0} for tid in sim_targets}
            total_purchases = total_budget_used = total_captured = 0.0
            same_cycle = 0.0
            replay_eps = {tid: replay_eps_for(strategy, tid) for tid in sim_targets}
            for phase in range(phase_count):
                opportunities = []
                for tid, eps in replay_eps.items():
                    for idx, ep in enumerate(eps):
                        if not ep.get("dcEligible"): continue
                        hit = first_poll_hit(ep.get("nominalSegments", []), interval, phase)
                        if hit is not None:
                            opportunities.append((hit, -int(priorities.get(tid, 50)), tid, idx))
                opportunities.sort()
                acquired = {tid: 0 for tid in sim_targets}
                remaining = budget
                used = purchases = captured = 0.0
                i = 0
                while i < len(opportunities):
                    hit_time = opportunities[i][0]
                    group = []
                    while i < len(opportunities) and abs(opportunities[i][0] - hit_time) < 1e-6:
                        group.append(opportunities[i]); i += 1
                    if len(group) > 1: same_cycle += 1
                    for _, _, tid, _ in group:
                        captured += 1; acc[tid]["captured"] += 1
                        target = sim_targets[tid]
                        if acquired[tid] >= target["desiredQty"]: continue
                        reserve = target.get("reserveAmount")
                        if budget > 0:
                            if reserve is None or float(reserve) > remaining + 1e-9:
                                acc[tid]["budgetBlocked"] += 1; continue
                        acquired[tid] += 1; purchases += 1; acc[tid]["purchases"] += 1
                        if budget > 0 and reserve is not None:
                            remaining -= float(reserve); used += float(reserve)
                total_purchases += purchases; total_budget_used += used; total_captured += captured
            avg_purchases = total_purchases / phase_count if phase_count else 0.0
            weights_total = 0.0; weighted = 0.0
            per_target = []
            for tid, t in sim_targets.items():
                avg = acc[tid]["purchases"] / phase_count if phase_count else 0.0
                fulfill = min(1.0, avg / max(1, t["desiredQty"]))
                w = max(1.0, float(t["preferencePriority"] or 0))
                weights_total += w; weighted += fulfill * w
                per_target.append({"id": tid, "label": t["label"], "averagePurchases": round(avg, 3), "fulfillmentPercent": round(fulfill*100, 1)})
            calls_target = int(math.ceil(86400 / interval))
            calls_total = calls_target * len(sim_targets)
            return {
                "averagePortfolioPurchases": round(avg_purchases, 3),
                "weightedFulfillmentPercent": round(100.0 * weighted / weights_total, 2) if weights_total else 0.0,
                "averageBudgetUsed": round(total_budget_used / phase_count, 2) if phase_count else 0.0,
                "averageCapturedOpportunities": round(total_captured / phase_count, 3) if phase_count else 0.0,
                "averageSameCycleCompetitionGroups": round(same_cycle / phase_count, 3) if phase_count else 0.0,
                "callsPerDayPerTarget": calls_target,
                "callsPerDayTotal": calls_total,
                "targets": per_target,
            }

        total_theoretical = len(intervals) * len(dc_candidates) * len(priority_profiles) * len(budgets)
        truncated = total_theoretical > max_candidates

        # Bound combinatorics without prefix bias. Preserve all polling intervals
        # whenever possible; thin the usually-largest priority dimension first,
        # then DC and budget dimensions. Current/heuristic profiles are at the
        # front, while any exhaustive tail is sampled evenly.
        search_profiles = list(priority_profiles)
        search_dcs = list(dc_candidates)
        search_budgets = list(budgets)
        def thin_even(items: list[Any], keep: int, preserve_head: int = 1) -> list[Any]:
            if keep >= len(items): return list(items)
            keep = max(1, keep); head = list(items[:min(preserve_head, keep)])
            remaining = items[len(head):]
            slots = keep - len(head)
            if slots <= 0 or not remaining: return head
            if slots >= len(remaining): return head + list(remaining)
            idxs = sorted({min(len(remaining)-1, int(round(i*(len(remaining)-1)/max(1, slots-1)))) for i in range(slots)})
            out = head + [remaining[i] for i in idxs]
            # rounding can deduplicate indexes; top up deterministically.
            for item in remaining:
                if len(out) >= keep: break
                if item not in out: out.append(item)
            return out[:keep]

        base_other = max(1, len(intervals) * len(search_dcs) * len(search_budgets))
        if base_other * len(search_profiles) > max_candidates:
            search_profiles = thin_even(search_profiles, max(1, max_candidates // base_other), preserve_head=min(6, len(search_profiles)))
        base_other = max(1, len(intervals) * len(search_profiles) * len(search_budgets))
        if base_other * len(search_dcs) > max_candidates:
            search_dcs = thin_even(search_dcs, max(1, max_candidates // base_other), preserve_head=min(2, len(search_dcs)))
        base_other = max(1, len(intervals) * len(search_profiles) * len(search_dcs))
        if base_other * len(search_budgets) > max_candidates:
            search_budgets = thin_even(search_budgets, max(1, max_candidates // base_other), preserve_head=1)
        if len(intervals) * len(search_profiles) * len(search_dcs) * len(search_budgets) > max_candidates:
            keep_intervals = max(1, max_candidates // max(1, len(search_profiles)*len(search_dcs)*len(search_budgets)))
            search_intervals = thin_even(intervals, keep_intervals, preserve_head=1)
        else:
            search_intervals = list(intervals)

        candidates: list[dict[str, Any]] = []
        evaluated_count = 0
        for interval in search_intervals:
            for dc_label, strategy in search_dcs:
                for profile in search_profiles:
                    for budget in search_budgets:
                        if evaluated_count >= max_candidates: break
                        metrics = simulate(interval, strategy, profile["priorities"], budget)
                        evaluated_count += 1
                        candidates.append({
                            "id": evaluated_count,
                            "intervalSeconds": interval,
                            "dcLabel": dc_label,
                            "dcStrategy": strategy,
                            "priorityProfile": profile["name"],
                            "priorityOrder": profile["order"],
                            "priorities": profile["priorities"],
                            "budget": budget,
                            "budgetLabel": "不限" if budget <= 0 else f"{currency} {budget:.2f}",
                            "budgetExposure": None if budget <= 0 else budget,
                            **metrics,
                        })
                    if evaluated_count >= max_candidates: break
                if evaluated_count >= max_candidates: break
            if evaluated_count >= max_candidates: break

        # Remove exact metric duplicates while preferring a finite/lower budget exposure.
        dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
        for c in candidates:
            key = (
                c["intervalSeconds"], c["dcLabel"], c["priorityProfile"],
                c["weightedFulfillmentPercent"], c["averagePortfolioPurchases"],
                c["callsPerDayTotal"], c["averageBudgetUsed"],
            )
            old = dedup.get(key)
            exposure = float("inf") if c["budgetExposure"] is None else float(c["budgetExposure"])
            old_exposure = float("inf") if old and old["budgetExposure"] is None else float(old["budgetExposure"]) if old else float("inf")
            if old is None or exposure < old_exposure:
                dedup[key] = c
        candidates = list(dedup.values())

        def dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
            ae = float("inf") if a.get("budgetExposure") is None else float(a["budgetExposure"])
            be = float("inf") if b.get("budgetExposure") is None else float(b["budgetExposure"])
            no_worse = (
                a["weightedFulfillmentPercent"] + 1e-9 >= b["weightedFulfillmentPercent"]
                and a["averagePortfolioPurchases"] + 1e-9 >= b["averagePortfolioPurchases"]
                and a["callsPerDayTotal"] <= b["callsPerDayTotal"]
                and a["averageBudgetUsed"] <= b["averageBudgetUsed"] + 1e-9
                and ae <= be + 1e-9
            )
            strict = (
                a["weightedFulfillmentPercent"] > b["weightedFulfillmentPercent"] + 1e-9
                or a["averagePortfolioPurchases"] > b["averagePortfolioPurchases"] + 1e-9
                or a["callsPerDayTotal"] < b["callsPerDayTotal"]
                or a["averageBudgetUsed"] < b["averageBudgetUsed"] - 1e-9
                or ae < be - 1e-9
            )
            return no_worse and strict

        pareto = []
        for i, c in enumerate(candidates):
            if not any(i != j and dominates(other, c) for j, other in enumerate(candidates)):
                pareto.append(c)
        pareto.sort(key=lambda c: (-c["weightedFulfillmentPercent"], c["callsPerDayTotal"], c["averageBudgetUsed"], -c["averagePortfolioPurchases"]))
        # Collapse outcome-identical Pareto points; prefer current live strategy/profile
        # when two different labels produce the same objective vector.
        unique_front: dict[tuple[Any, ...], dict[str, Any]] = {}
        for c in pareto:
            exposure = float("inf") if c.get("budgetExposure") is None else float(c["budgetExposure"])
            key = (c["weightedFulfillmentPercent"], c["averagePortfolioPurchases"], c["callsPerDayTotal"], c["averageBudgetUsed"], exposure)
            oldc = unique_front.get(key)
            rank = (0 if c["dcLabel"] == "当前策略" else 1, 0 if c["priorityProfile"] == "当前优先级" else 1)
            oldrank = (0 if oldc and oldc["dcLabel"] == "当前策略" else 1, 0 if oldc and oldc["priorityProfile"] == "当前优先级" else 1)
            if oldc is None or rank < oldrank:
                unique_front[key] = c
        pareto = sorted(unique_front.values(), key=lambda c: (-c["weightedFulfillmentPercent"], c["callsPerDayTotal"], c["averageBudgetUsed"], -c["averagePortfolioPurchases"]))

        best_weighted = max((c["weightedFulfillmentPercent"] for c in candidates), default=0.0)
        threshold = best_weighted * retain_percent / 100.0
        eligible = [c for c in pareto if c["weightedFulfillmentPercent"] + 1e-9 >= threshold]
        recommended = None
        if eligible:
            recommended = min(
                eligible,
                key=lambda c: (
                    c["callsPerDayTotal"],
                    c["averageBudgetUsed"],
                    float("inf") if c.get("budgetExposure") is None else float(c["budgetExposure"]),
                    -c["averagePortfolioPurchases"],
                ),
            )
            recommended = dict(recommended)
            recommended["retainPercent"] = retain_percent
            recommended["bestWeightedFulfillmentPercent"] = round(best_weighted, 2)
            recommended["thresholdWeightedFulfillmentPercent"] = round(threshold, 2)

        # Return only a bounded ranked subset of dominated candidates; complete
        # Pareto front is always returned.
        top = sorted(candidates, key=lambda c: (-c["weightedFulfillmentPercent"], c["callsPerDayTotal"], c["averageBudgetUsed"]))[:100]
        pareto_ids = {c["id"] for c in pareto}
        for c in top: c["pareto"] = c["id"] in pareto_ids
        for c in pareto: c["pareto"] = True

        return {
            "generatedAt": now_iso(),
            "lookbackDays": lookback_days,
            "intervals": intervals,
            "dcSearch": dc_search,
            "prioritySearch": priority_search,
            "currency": currency,
            "autoOrderTargetCount": len(target_states),
            "simulatedTargetCount": len(sim_targets),
            "skippedNoHistory": skipped_no_history,
            "dcCandidateCount": len(dc_candidates),
            "priorityProfileCount": len(priority_profiles),
            "budgetCandidates": budgets,
            "theoreticalCandidateCount": total_theoretical,
            "evaluatedCandidateCount": evaluated_count,
            "distinctCandidateCount": len(candidates),
            "maxCandidates": max_candidates,
            "searchTruncated": truncated,
            "searchedDimensions": {
                "intervals": len(search_intervals), "dcStrategies": len(search_dcs),
                "priorityProfiles": len(search_profiles), "budgets": len(search_budgets),
            },
            "paretoCount": len(pareto),
            "bestWeightedFulfillmentPercent": round(best_weighted, 2),
            "retainPercent": retain_percent,
            "recommendation": recommended,
            "pareto": pareto[:200],
            "topCandidates": top,
            "model": {
                "name": "strategy-optimizer-v1",
                "phaseModel": "exact-integer-second-phase-sweep",
                "objectives": [
                    "maximize weighted fulfillment using current priorities as preference weights",
                    "maximize average portfolio purchases",
                    "minimize total polling API calls/day",
                    "minimize average budget used",
                    "minimize finite budget exposure (unlimited treated as infinite exposure)",
                ],
                "orderIndependent": True,
                "mutatesLiveSettings": False,
            },
            "notes": {
                "pareto": "A Pareto strategy is not strictly worse than another tested strategy on every objective.",
                "recommendation": f"Recommended point is the lowest-call Pareto strategy retaining at least {retain_percent:.1f}% of the best weighted fulfillment, then lower budget use/exposure.",
                "preferenceWeights": "Current target priorities remain the objective preference weights even while candidate execution priority orders are searched.",
                "observedOnly": "Optimizer only replays historically observed windows; it cannot reconstruct restocks the historical watcher never observed.",
                "safety": "Optimizer is replay-only and never changes live settings or calls checkout.",
            },
        }

    def export_stock_analytics_csv(self, target_id: str = "", lookback_days: int = 30) -> str:
        episodes = self._stock_episodes()
        now_epoch = time.time()
        cutoff = None if lookback_days <= 0 else now_epoch - lookback_days * 86400
        selected = [
            e for e in episodes
            if (not target_id or e.get("targetId") == target_id)
            and (cutoff is None or float(e.get("startEpoch", 0) or 0) >= cutoff or not e.get("closed"))
        ]
        selected.sort(key=lambda e: float(e.get("startEpoch", 0) or 0), reverse=True)
        buf = io.StringIO(newline="")
        fields = [
            "TargetId", "Target", "Start", "End", "Closed", "ObservedSeconds",
            "CurrentObservedSeconds", "Datacenters", "StartPollSeconds", "EndPollSeconds",
            "UncertaintyMinusSeconds", "UncertaintyPlusSeconds", "ContinuityUncertain", "SessionBreaks", "Transitions"
        ]
        w = csv.DictWriter(buf, fieldnames=fields)
        w.writeheader()
        for ep in selected:
            current_seconds = "" if ep.get("closed") else max(0, int(now_epoch - float(ep.get("startEpoch", now_epoch))))
            w.writerow({
                "TargetId": ep.get("targetId", ""),
                "Target": self._analytics_target_label(str(ep.get("targetId", ""))),
                "Start": ep.get("start", ""),
                "End": ep.get("end", ""),
                "Closed": bool(ep.get("closed")),
                "ObservedSeconds": ep.get("observedSeconds", ""),
                "CurrentObservedSeconds": current_seconds,
                "Datacenters": ",".join(ep.get("datacenters", [])),
                "StartPollSeconds": ep.get("startPollSeconds", ""),
                "EndPollSeconds": ep.get("endPollSeconds", ""),
                "UncertaintyMinusSeconds": ep.get("uncertaintyMinusSeconds", ""),
                "UncertaintyPlusSeconds": ep.get("uncertaintyPlusSeconds", ""),
                "ContinuityUncertain": bool(ep.get("continuityUncertain")),
                "SessionBreaks": len(ep.get("sessionBreaks", [])),
                "Transitions": len(ep.get("dcTransitions", [])),
            })
        return buf.getvalue()

    def _persist_all(self) -> None:
        atomic_write_json(self.settings_path, self.settings)
        atomic_write_json(self.targets_path, self.targets)
        atomic_write_json(self.catalog_path, self.catalog)
        atomic_write_json(self.price_cache_path, self.price_cache)
        atomic_write_json(self.config_price_cache_path, self.config_price_cache)
        atomic_write_json(self.ovh_pricing_cache_path, self.ovh_pricing_cache)
        atomic_write_json(self.catalog_option_cache_path, self.catalog_option_cache)
        atomic_write_json(self.budget_ledger_path, self.budget_ledger)
        atomic_write_json(self.notification_history_path, self.notification_history[-200:])

    def log_event(self, event: str, target_id: str = "", dcs: str = "", note: str = "") -> None:
        timestamp = now_iso()
        exists = self.events_path.exists()
        with self.events_path.open("a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=["Timestamp", "Event", "TargetId", "Datacenters", "Note"])
            if not exists:
                w.writeheader()
            w.writerow({"Timestamp": timestamp, "Event": event, "TargetId": target_id, "Datacenters": dcs, "Note": note})
        self._append_stock_observation(timestamp, event, target_id, dcs, note)
        self.notify_event(event, target_id=target_id, dcs=dcs, note=note)

    def _notification_text(self, event: str, target_id: str, dcs: str, note: str) -> tuple[str, str, str]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        name = target.get("name") or target_id or "Kimsufi Stock Commander"
        dc_text = dcs.upper() if dcs else ""
        mapping = {
            "AVAILABLE": ("库存出现", f"{name} 有货" + (f" · {dc_text}" if dc_text else ""), "info"),
            "DC_CHANGE": ("机房库存变化", f"{name}" + (f" · {dc_text}" if dc_text else ""), "info"),
            "SOLD_OUT": ("库存售罄", f"{name} 已售罄", "info"),
            "ORDER_SUCCESS": ("自动下单成功", f"{name}" + (f" · {dc_text}" if dc_text else ""), "success"),
            "ORDER_MISS": ("库存竞争失败", f"{name} 本轮未抢到，后续可安全重试", "info"),
            "ORDER_REVIEW": ("订单需要人工复核", f"{name} 已冻结自动重试", "error"),
            "BUDGET_BLOCKED": ("预算阻止下单", f"{name} · {note or '预算策略未通过'}", "warning"),
            "PRICE_BLOCKED": ("付款策略阻止下单", f"{name} · {note or '付款组合未通过'}", "warning"),
            "CREDENTIALS_MISSING": ("OVH 凭证缺失", f"{name} · {note}", "warning"),
            "POLL_ERROR": ("库存轮询错误", f"{name} · {note}", "error"),
            "HEARTBEAT": ("监控心跳", note or "Stock Commander 正常运行", "info"),
            "TEST": ("测试通知", note or "Kimsufi Stock Commander 通知链正常", "success"),
        }
        return mapping.get(event, (event, f"{name} {note}".strip(), "info"))

    def notify_event(
        self, event: str, target_id: str = "", dcs: str = "", note: str = "", force: bool = False
    ) -> dict[str, Any] | None:
        with self.state_lock:
            cfg = dict(self.settings.get("notifications", {}))
        if not force:
            if not cfg.get("enabled", True):
                return None
            enabled_events = {str(x) for x in cfg.get("events", [])}
            if event not in enabled_events:
                return None
        title, message, severity = self._notification_text(event, target_id, dcs, note)
        item = {
            "id": uuid.uuid4().hex,
            "time": now_iso(),
            "event": event,
            "severity": severity,
            "title": title,
            "message": message[:3500],
            "targetId": target_id,
            "datacenters": dcs,
        }
        with self.state_lock:
            self.notification_history.append(item)
            self.notification_history = self.notification_history[-200:]
            atomic_write_json(self.notification_history_path, self.notification_history)

        if cfg.get("telegramEnabled"):
            threading.Thread(target=self._send_telegram, args=(item, cfg), daemon=True, name="telegram-notify").start()
        return item

    def _send_telegram(self, item: dict[str, Any], cfg: dict[str, Any]) -> None:
        token_env = str(cfg.get("telegramTokenEnv") or "KSC_TELEGRAM_BOT_TOKEN")
        token = os.environ.get(token_env, "").strip()
        chat_id = str(cfg.get("telegramChatId") or "").strip()
        if not token or not chat_id:
            self.notification_last_error = f"Telegram not ready: token env={token_env!r}, chat id configured={bool(chat_id)}"
            return
        silent = item.get("event") in {str(x) for x in cfg.get("silentEvents", [])}
        text = f"[{item.get('event')}] {item.get('title')}\n{item.get('message')}\n{item.get('time')}"
        payload = urlencode({
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_notification": "true" if silent else "false",
        }).encode("utf-8")
        req = Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": f"KimsufiStockCommander/{APP_VERSION}"},
        )
        try:
            with urlopen(req, timeout=12) as resp:
                body = resp.read(20000).decode("utf-8", errors="replace")
                if getattr(resp, "status", 200) >= 300:
                    raise RuntimeError(f"Telegram HTTP {resp.status}: {body[:500]}")
                parsed = json.loads(body or "{}")
                if not parsed.get("ok", False):
                    raise RuntimeError(f"Telegram API error: {body[:500]}")
            self.notification_last_error = None
        except Exception as e:
            safe_error = str(e).replace(token, "<redacted-token>") if token else str(e)
            self.notification_last_error = safe_error
            self.log_error(f"telegram notification: {safe_error}")

    def log_error(self, msg: str) -> None:
        # Logging must never become the second exception that kills stock-worker.
        try:
            with self.error_path.open("a", encoding="utf-8") as f:
                f.write(f"{now_iso()}\t{msg}\n")
        except Exception as e:
            if _storage_capacity_error(e):
                self._mark_storage_fault(e, "errors.log write")
            print(f"[KSC log fallback] {now_iso()} {msg}", file=sys.stderr, flush=True)

    # ---------- CLI ----------

    def cli_exists(self) -> bool:
        if self.demo:
            return True
        return Path(os.path.expandvars(str(self.settings.get("exe", "")))).is_file()

    def run_cli(self, args: list[str], timeout: int = 90) -> CommandResult:
        if self.demo:
            return self._run_demo_cli(args)
        exe = os.path.expandvars(str(self.settings["exe"]))
        full = [exe, *args]
        try:
            with self.cli_semaphore:
                proc = subprocess.run(
                    full,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                )
            return CommandResult(proc.returncode, proc.stdout or "", full)
        except subprocess.TimeoutExpired as e:
            # TimeoutExpired preserves stdout captured before Python terminated
            # the child.  Keep that partial transcript: order-state classification
            # depends on whether upstream had reached "> cart assigned".
            partial = e.stdout if e.stdout is not None else getattr(e, "output", None)
            if isinstance(partial, bytes):
                partial = partial.decode("utf-8", errors="replace")
            partial = str(partial or "")
            marker = f"\n> commander timeout after {timeout}s\n"
            return CommandResult(124, partial + marker, full, timed_out=True)

    def probe_cli_capabilities(self, *, force: bool = False) -> dict[str, Any]:
        if not force and isinstance(self.cli_capabilities, dict):
            return dict(self.cli_capabilities)

        with self.cli_capability_lock:
            if not force and isinstance(self.cli_capabilities, dict):
                return dict(self.cli_capabilities)

            checked_at = now_iso()
            if not self.cli_exists():
                data = {
                    "status": "missing", "found": False, "checkedAt": checked_at,
                    "version": "", "versionKnown": False, "versionTuple": None,
                    "multiCategoryStatus": "unsupported",
                    "features": {},
                    "errors": ["kimsufi-notifier executable not found"],
                }
                self.cli_capabilities = data
                return dict(data)

            errors: list[str] = []
            outputs: dict[str, str] = {}
            for name, args in (
                ("version", ["version"]),
                ("listHelp", ["list", "--help"]),
                ("checkHelp", ["check", "--help"]),
                ("orderHelp", ["order", "--help"]),
            ):
                try:
                    r = self.run_cli(args, timeout=20)
                    outputs[name] = r.output or ""
                    if r.code != 0:
                        errors.append(f"{name}: exit={r.code}")
                except Exception as e:
                    outputs[name] = ""
                    errors.append(f"{name}: {type(e).__name__}: {e}")

            version_tuple = parse_upstream_semver(outputs.get("version", ""))
            version = ".".join(str(x) for x in version_tuple) if version_tuple else ""
            list_help = outputs.get("listHelp", "").lower()
            check_help = outputs.get("checkHelp", "").lower()
            order_help = outputs.get("orderHelp", "").lower()
            features = {
                "categoryFilter": "--category" in list_help,
                "soyoustartCategory": "soyoustart" in list_help,
                "riseCategory": "rise" in list_help,
                "checkListOptions": "--list-options" in check_help,
                "orderListConfigurations": "--list-configurations" in order_help,
                "orderListOptions": "--list-options" in order_help,
                "orderListPrices": "--list-prices" in order_help,
                "itemOption": "--item-option" in order_help,
                "priceDuration": "--price-duration" in order_help,
                "priceMode": "--price-mode" in order_help,
            }
            multi_flags = (
                features["categoryFilter"]
                and features["soyoustartCategory"]
                and features["riseCategory"]
            )
            if not multi_flags:
                multi_status = "unsupported"
            elif version_tuple is not None and version_tuple < (1, 3, 0):
                multi_status = "known_old"
            elif version_tuple is not None:
                multi_status = "trusted"
            else:
                # Development/custom builds may report n/a even when built from a
                # post-v1.3 tree. Do not hard-fail them if the required flags exist.
                multi_status = "unknown_version"

            required = (
                features["categoryFilter"]
                and features["checkListOptions"]
                and features["orderListOptions"]
                and features["orderListPrices"]
                and features["itemOption"]
                and features["priceDuration"]
                and features["priceMode"]
            )
            data = {
                "status": "ok" if required else "incompatible",
                "found": True,
                "checkedAt": checked_at,
                "version": version,
                "versionKnown": version_tuple is not None,
                "versionTuple": list(version_tuple) if version_tuple else None,
                "versionText": outputs.get("version", "")[:1000],
                "multiCategoryStatus": multi_status,
                "features": features,
                "errors": errors,
            }
            self.cli_capabilities = data
            return dict(data)

    def non_kimsufi_cli_block_reason(self) -> str:
        caps = self.probe_cli_capabilities()
        features = dict(caps.get("features", {}) or {})
        if not bool(caps.get("found")):
            return "kimsufi-notifier executable not found"
        if not (
            features.get("categoryFilter")
            and features.get("soyoustartCategory")
            and features.get("riseCategory")
        ):
            return "upstream CLI lacks Kimsufi/SoYouStart/Rise category capability"
        status = str(caps.get("multiCategoryStatus", ""))
        if status == "known_old":
            version = str(caps.get("version", "") or "unknown")
            return (
                f"kimsufi-notifier {version} is below the v1.3.0 multi-category "
                "classification safety baseline"
            )
        return ""

    def _run_demo_cli(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(1, "missing command", args)
        if args[0] == "version":
            return CommandResult(
                0,
                "kimsufi-notifier, version 1.3.0 (branch: demo, revision: demo)\n",
                args,
            )
        if args[0] == "list" and "--help" in args:
            return CommandResult(
                0,
                "Flags:\n  --category string (allowed values: kimsufi, soyoustart, rise)\n",
                args,
            )
        if args[0] == "check" and "--help" in args:
            return CommandResult(0, "Flags:\n  --list-options\n", args)
        if args[0] == "order" and "--help" in args:
            return CommandResult(
                0,
                "Flags:\n  --list-configurations\n  --list-options\n  --list-prices\n"
                "  --item-option\n  --price-duration\n  --price-mode\n",
                args,
            )
        if args[0] == "list":
            category = "kimsufi"
            if "--category" in args:
                try:
                    category = normalize_category_key(args[args.index("--category") + 1]) or "kimsufi"
                except Exception:
                    pass
            rows = [x for x in parse_list_output(DEMO_LIST_OUTPUT)
                    if normalize_category_key(x.get("category")) == category]
            lines = ["planCode          category    name                             price        status         datacenters",
                     "--------          --------    ----                             -----        ------         -----------"]
            for row in rows:
                dcs = ", ".join(row.get("datacenters", []))
                lines.append(
                    f"{row['planCode']}    {row['category']}    {row['name']}    "
                    f"{float(row['price']):.2f} {row['currency']}    {row['status']}    {dcs}"
                )
            return CommandResult(0, "\n".join(lines) + "\n", args)
        if args[0] == "check":
            try:
                p = args[args.index("--plan-code") + 1]
            except Exception:
                return CommandResult(1, "missing plan", args)
            if "--list-options" in args:
                variants = parse_check_output(DEMO_CHECKS.get(p, ""))
                memories = list(dict.fromkeys(v.get("memory", "") for v in variants if v.get("memory")))
                storages = list(dict.fromkeys(v.get("storage", "") for v in variants if v.get("storage")))
                lines = ["option    description    default", "-----------    -----------    -------"]
                for i, value in enumerate(memories):
                    lines.append(f"memory={value}    Demo memory {value}    {'true' if i == 0 else 'false'}")
                for i, value in enumerate(storages):
                    lines.append(f"storage={value}    Demo storage {value}    {'true' if i == 0 else 'false'}")
                return CommandResult(0, "\n".join(lines) + "\n", args)
            output = DEMO_CHECKS.get(p, f"{p} is not available in any datacenter\n")
            rows = parse_check_output(output)
            has_available = any(x.get("status") == "available" for x in rows)
            return CommandResult(0 if has_available else 1, output, args)
        if args[0] == "order" and "--list-configurations" in args:
            return CommandResult(
                0,
                "item-configuration\n------------------\n"
                "dedicated_datacenter=gra\n"
                "dedicated_datacenter=rbx\n"
                "region=europe\n",
                args,
            )
        if args[0] == "order" and "--list-prices" in args:
            try:
                p = args[args.index("--plan-code") + 1]
            except Exception:
                return CommandResult(1, "missing plan", args)
            return CommandResult(0, DEMO_PRICES.get(p, DEMO_PRICES.get("26skle05", "")), args)
        if args[0] == "order" and "--list-options" in args:
            try:
                p = args[args.index("--plan-code") + 1]
            except Exception:
                return CommandResult(1, "missing plan", args)
            duration = "P1M"
            if "--price-duration" in args:
                duration = args[args.index("--price-duration") + 1]
            multiplier = {"P1M": 1.0, "P3M": 3.0, "P6M": 6.0, "P1Y": 12.0, "P2Y": 24.0}.get(duration, 1.0)
            variants = parse_check_output(DEMO_CHECKS.get(p, ""))
            seen: set[tuple[str,str]] = set()
            lines = ["item-option    name    price", "-----------    ----    -----"]
            for v in variants:
                for family, base in (("memory", v.get("memory", "")), ("storage", v.get("storage", ""))):
                    if not base or (family, base) in seen:
                        continue
                    seen.add((family, base))
                    # Keep memory included; demo storage has a small price so annual budget can verify option aggregation.
                    monthly = 0.0 if family == "memory" else (2.0 if "nvme" in base else 1.0)
                    amount = monthly * multiplier
                    lines.append(f"{family}={base}-{p}    Demo {family} {base}    {amount:.2f} EUR")
            return CommandResult(0, "\n".join(lines) + "\n", args)
        if args[0] == "order":
            # Demo mode never simulates a successful paid order.
            return CommandResult(2, "> error: demo mode blocks checkout", args)
        return CommandResult(1, "unsupported demo command", args)

    # ---------- catalog ----------

    def list_command(self, category: str | None = None) -> list[str]:
        selected = normalize_categories(self.settings.get("categories"), self.settings.get("category"))
        category_key = normalize_category_key(category) or selected[0]
        return [
            "list",
            "--category", category_key,
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
        ]

    def check_command(self, plan_code: str, memory: str | None = None, storage: str | None = None) -> list[str]:
        args = [
            "check",
            "--plan-code", plan_code,
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
        ]
        opts = []
        if memory:
            opts.append(f"memory={memory}")
        if storage:
            opts.append(f"storage={storage}")
        if opts:
            args += ["--option", ",".join(opts)]
        return args

    def check_list_options_command(self, plan_code: str) -> list[str]:
        return [
            "check", "--plan-code", plan_code, "--list-options",
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
        ]

    def order_list_configurations_command(self, plan_code: str) -> list[str]:
        return [
            "order", "--plan-code", plan_code, "--list-configurations",
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
        ]

    def _order_configuration_context(self, plan_code: str) -> str:
        return (
            f"{self.settings.get('endpoint','')}|{self.settings.get('country','')}|"
            f"{str(plan_code or '').strip()}"
        )

    def preflight_order_configurations(self, plan_code: str) -> dict[str, Any]:
        """Fail-closed preflight for non-interactive ordering.

        Upstream kimsufi-notifier prompts on stdin when a required item
        configuration has multiple allowed values and was not resolved by its
        automatic configuration logic. Commander must never enter that prompt
        during an unattended stock hit.
        """
        plan = str(plan_code or "").strip()
        if not plan:
            return {
                "status": "error", "safe": False, "reason": "plan_missing",
                "context": self._order_configuration_context(plan),
                "manualConfigurations": {},
            }

        cli_reason = self.non_kimsufi_cli_block_reason()
        caps = self.probe_cli_capabilities()
        if cli_reason:
            return {
                "status": "error", "safe": False, "reason": cli_reason,
                "context": self._order_configuration_context(plan),
                "manualConfigurations": {},
            }
        if not bool((caps.get("features") or {}).get("orderListConfigurations")):
            return {
                "status": "error", "safe": False,
                "reason": "upstream CLI lacks --list-configurations",
                "context": self._order_configuration_context(plan),
                "manualConfigurations": {},
            }

        r = self.run_cli(self.order_list_configurations_command(plan), timeout=90)
        context = self._order_configuration_context(plan)
        if r.code != 0:
            return {
                "status": "error", "safe": False,
                "reason": f"list-configurations failed ({r.code}): {r.output[-1200:]}",
                "context": context, "manualConfigurations": {},
            }

        configurations = parse_required_configurations_output(r.output)
        # kimsufi-notifier resolves region from the endpoint and configures the
        # selected datacenter after option setup. Neither requires stdin.
        ignored = {"dedicated_datacenter", "region"}
        manual = {
            label: values for label, values in configurations.items()
            if label not in ignored
        }
        if manual:
            return {
                "status": "manual_required", "safe": False,
                "reason": "interactive_required:" + ",".join(sorted(manual)),
                "context": context, "manualConfigurations": manual,
                "allConfigurations": configurations,
            }
        return {
            "status": "safe", "safe": True, "reason": "ok",
            "context": context, "manualConfigurations": {},
            "allConfigurations": configurations,
        }

    def _target_configuration_preflight_current(self, target: dict[str, Any]) -> bool:
        category = normalize_category_key(target.get("category")) or "kimsufi"
        if category == "kimsufi":
            # Preserve the already-proven v0.21.x Kimsufi checkout path.
            return True
        return (
            str(target.get("orderConfigurationValidationStatus", "")) == "safe"
            and str(target.get("orderConfigurationValidationContext", ""))
            == self._order_configuration_context(str(target.get("planCode", "")))
        )

    def refresh_catalog(self) -> None:
        with self.state_lock:
            if self.catalog_refreshing:
                return
            self.catalog_refreshing = True
            self.last_catalog_error = None
        try:
            if not self.cli_exists():
                raise FileNotFoundError(f"kimsufi-notifier not found: {self.settings.get('exe')}")

            categories = normalize_categories(self.settings.get("categories"), self.settings.get("category"))
            # Probe once per executable even for Kimsufi-only mode so runtime/UI
            # can report the exact upstream version and capability state.
            self.probe_cli_capabilities()
            plans: list[dict[str, Any]] = []
            category_errors: dict[str, str] = {}
            seen_plans: set[tuple[str, str]] = set()
            non_kimsufi_block = self.non_kimsufi_cli_block_reason() if any(x != "kimsufi" for x in categories) else ""
            for category in categories:
                if category != "kimsufi" and non_kimsufi_block:
                    category_errors[category] = non_kimsufi_block
                    self.log_error(f"catalog list {category}: {non_kimsufi_block}")
                    continue
                base_result = self.run_cli(self.list_command(category))
                parsed_plans = parse_list_output(base_result.output)
                # Upstream intentionally exits 1 when no matching server is
                # currently available, even though it still prints the complete
                # catalog. Treat 0/1 as valid list results and parse first.
                if base_result.code not in (0, 1):
                    category_errors[category] = f"list failed ({base_result.code}): {base_result.output[-1000:]}"
                    self.log_error(f"catalog list {category}: {category_errors[category]}")
                    continue
                if base_result.code == 0 and not parsed_plans:
                    category_errors[category] = "list returned no parseable plans"
                    self.log_error(f"catalog list {category}: {category_errors[category]}")
                    continue
                for plan in parsed_plans:
                    plan = dict(plan)
                    plan["categoryKey"] = category
                    plan["category"] = str(plan.get("category") or CATEGORY_LABELS.get(category, category))
                    key = (category, str(plan.get("planCode", "")))
                    if key in seen_plans:
                        continue
                    seen_plans.add(key)
                    plans.append(plan)

            if not plans and category_errors:
                raise RuntimeError("; ".join(f"{k}: {v}" for k, v in category_errors.items()))

            workers = max(1, min(8, int(self.settings.get("catalogWorkers", 4))))
            variants_by_plan: dict[tuple[str, str], list[dict[str, Any]]] = {}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(self.run_cli, self.check_command(p["planCode"])):
                    (str(p["categoryKey"]), str(p["planCode"]))
                    for p in plans
                }
                for fut in as_completed(futures):
                    ref = futures[fut]
                    try:
                        r = fut.result()
                        parsed = parse_check_output(r.output)
                        variants_by_plan[ref] = parsed
                        if r.code not in (0, 1):
                            self.log_error(f"catalog check {ref[0]}/{ref[1]}: code={r.code} {r.output[-1000:]}")
                    except Exception as e:
                        variants_by_plan[ref] = []
                        self.log_error(f"catalog check {ref[0]}/{ref[1]}: {e}")

            missing_refs = [
                (str(p["categoryKey"]), str(p["planCode"]))
                for p in plans
                if not variants_by_plan.get((str(p["categoryKey"]), str(p["planCode"])))
            ]
            if missing_refs:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        pool.submit(self.run_cli, self.check_list_options_command(plan_code)):
                        (category, plan_code)
                        for category, plan_code in missing_refs
                    }
                    for fut in as_completed(futures):
                        ref = futures[fut]
                        try:
                            r = fut.result()
                            opts = parse_catalog_options_output(r.output) if r.code == 0 else {}
                            variants_by_plan[ref] = catalog_option_variants(ref[1], opts)
                        except Exception as e:
                            self.log_error(f"catalog option discovery {ref[0]}/{ref[1]}: {e}")

            rows: list[dict[str, Any]] = []
            for p in plans:
                category = str(p.get("categoryKey") or "kimsufi")
                ref = (category, str(p["planCode"]))
                variants = variants_by_plan.get(ref) or [{
                    "planCode": p["planCode"],
                    "memory": "",
                    "storage": "",
                    "status": p.get("status", "unknown"),
                    "datacenters": p.get("datacenters", []),
                }]
                for v in variants:
                    row = {
                        **p,
                        **v,
                        "categoryKey": category,
                        "id": self._target_key(p["planCode"], v.get("memory", ""), v.get("storage", ""), category),
                        "ramGB": parse_ram_gb(v.get("memory", "")),
                        "diskTypes": disk_types(v.get("storage", "")),
                        "diskLabel": humanize_storage(v.get("storage", "")),
                        "memoryLabel": humanize_memory(v.get("memory", "")),
                    }
                    rows.append(row)

            # The upstream CLI collapses every non-"unavailable" token (including
            # "unknown") into "available". Keep it only for variant discovery.
            #
            # IMPORTANT: this endpoint already returns the complete availability
            # feed. Query it ONCE and group in memory. The previous per-plan fanout
            # multiplied transient OVH failures by plan-count x retries and could
            # saturate the process/network for minutes.
            raw_by_plan: dict[str, list[dict[str, Any]]] = {}
            raw_feed_error = ""
            try:
                raw_feed = self._ovh_public_json(
                    "GET",
                    "/dedicated/server/datacenter/availabilities",
                    timeout=20,
                )
                for item in raw_feed if isinstance(raw_feed, list) else []:
                    if not isinstance(item, dict):
                        continue
                    plan_code = str(item.get("planCode", "") or "")
                    if plan_code:
                        raw_by_plan.setdefault(plan_code, []).append(item)
            except Exception as e:
                raw_feed_error = str(e)
                self.log_error(f"raw availability aggregate: {e}")

            for row in rows:
                plan_code = str(row.get("planCode", ""))
                row["availabilitySemanticsVersion"] = 2
                if raw_feed_error:
                    row["rawAvailability"] = []
                    row["rawStockDatacenters"] = []
                    row["rawOrderableDatacenters"] = []
                    row["rawAvailabilityClass"] = "error"
                    row["rawAvailabilityError"] = raw_feed_error
                    row["status"] = "unknown"
                    row["datacenters"] = []
                    continue
                cfg = find_eco_availability_config(
                    raw_by_plan.get(plan_code, []),
                    plan_code=plan_code,
                    memory=str(row.get("memory", "")),
                    storage=str(row.get("storage", "")),
                )
                row["rawAvailability"] = list((cfg or {}).get("datacenters", []) or [])
                row["rawStockDatacenters"] = list((cfg or {}).get("inStockDatacenters", []) or [])
                row["rawOrderableDatacenters"] = list((cfg or {}).get("orderableDatacenters", []) or [])
                row["rawAvailabilityClass"] = classify_availability_config(cfg)
                row["rawAvailabilityError"] = ""
                # datacenters/status now mean immediate raw stock only.  Cart
                # representability is applied separately by orderability.
                row["datacenters"] = list(row["rawStockDatacenters"])
                row["status"] = "available" if row["datacenters"] else "unavailable"

            with self.state_lock:
                self.catalog = rows
                self.catalog_updated_at = now_iso()
                self.last_catalog_error = (
                    "partial catalog failure: " + "; ".join(f"{k}: {v}" for k, v in category_errors.items())
                    if category_errors else None
                )
            # Serialize the potentially large catalog outside state_lock so
            # /api/state?light=1 cannot queue behind disk I/O / JSON encoding.
            atomic_write_json(self.catalog_path, rows)
            self._refresh_known_datacenters_cache()
            self.log_event(
                "CATALOG_REFRESH",
                note=f"categories={','.join(categories)} / {len(plans)} plans / {len(rows)} variants",
            )
        except Exception as e:
            with self.state_lock:
                self.last_catalog_error = str(e)
            self.log_error(f"catalog refresh: {traceback.format_exc()}")
        finally:
            with self.state_lock:
                self.catalog_refreshing = False
        self.refresh_product_catalogs()

    # ---------- targets ----------


    def _vps_target_key(self, plan_code: str) -> str:
        return f"vps|{str(plan_code or '').strip()}"

    def _find_vps_catalog_row(self, plan_code: str) -> dict[str, Any] | None:
        return next(
            (dict(x) for x in self.product_catalogs.get("vps", []) if str(x.get("planCode", "")) == str(plan_code)),
            None,
        )

    def preflight_vps_target(self, plan_code: str, os_name: str) -> dict[str, Any]:
        plan = str(plan_code or "").strip()
        os_value = str(os_name or "").strip()
        if not plan:
            return {"safe": False, "reason": "plan_missing"}
        if not os_value:
            return {"safe": False, "reason": "vps_os_missing"}
        row = self._find_vps_catalog_row(plan)
        if row is None:
            return {"safe": False, "reason": "vps_plan_not_in_catalog"}
        known_os = [str(x) for x in row.get("osChoices", []) or []]
        if known_os and os_value not in known_os:
            return {"safe": False, "reason": "vps_os_not_in_catalog", "knownOs": known_os}
        try:
            rules = self._vps_datacenter_rules(plan, os_value)
        except Exception as e:
            return {"safe": False, "reason": f"vps_availability_probe_failed:{e}"}
        available = list(rules.get("availableDatacenters", []) or [])
        if not available:
            return {
                "safe": True, "reason": "currently_sold_out",
                "availableDatacenters": [], "rules": list(rules.get("datacenters", []) or []),
            }
        try:
            estimate = self.estimate_product_checkout(
                "vps", plan,
                str(self.settings.get("orderDefaults", {}).get("priceDuration", "P1M")),
                str(self.settings.get("orderDefaults", {}).get("priceMode", "default")),
                force=True,
            )
        except Exception as e:
            return {"safe": False, "reason": f"vps_pricing_probe_failed:{e}", "availableDatacenters": available}
        if not estimate.get("complete"):
            return {
                "safe": False, "reason": f"vps_checkout_estimate_incomplete:{estimate.get('reason','unknown')}",
                "availableDatacenters": available, "estimate": estimate,
            }
        return {
            "safe": True, "reason": "ok", "availableDatacenters": available,
            "rules": list(rules.get("datacenters", []) or []), "estimate": estimate,
        }


    def _baremetal_region_value(self, choices: list[str] | None = None) -> str:
        candidates = {
            "ovh-eu": ["europe"],
            "ovh-ca": ["canada"],
            "ovh-us": ["us", "united_states", "united-states"],
        }.get(str(self.settings.get("endpoint", "")), [])
        allowed = [str(x) for x in (choices or [])]
        if allowed:
            for candidate in candidates:
                if candidate in allowed:
                    return candidate
            return ""
        return candidates[0] if candidates else ""

    def _find_baremetal_catalog_row(self, row_id: str) -> dict[str, Any] | None:
        return next(
            (dict(x) for x in self.product_catalogs.get("baremetalServers", []) if str(x.get("id", "")) == str(row_id)),
            None,
        )

    def _estimate_baremetal_checkout(
        self, row: dict[str, Any], duration: str, mode: str, *, force: bool = True
    ) -> dict[str, Any]:
        plan = str(row.get("planCode", ""))
        data = self.public_product_pricing("baremetalServers", plan, force=force)
        prices = list(data.get("prices", []) or [])
        base = next((x for x in prices if x.get("duration") == duration and x.get("mode") == mode), None)
        if base is None:
            projected = self._project_product_checkout_from_monthly(
                "baremetalServers", plan, data, duration, mode
            )
            projected["configurationSpecific"] = False
            projected["projectionNote"] = (
                "Requested Bare Metal checkout profile is unavailable; projection "
                "uses the plan monthly baseline and mandatory monthly options."
            )
            return projected
        currency = str(base.get("currency") or "").upper()
        base_amount = float(base.get("amount") or 0)
        option_rows = list(data.get("options", []) or [])
        selected_by_family: dict[str, dict[str, Any]] = {}

        for family, generic in (
            ("memory", str(row.get("memory", ""))),
            ("storage", str(row.get("storage", ""))),
        ):
            if not generic:
                continue
            match, method, score, reasons = find_order_option_match(option_rows, family, generic, "", plan)
            if family == "storage" and match is None and row.get("systemStorage"):
                match, method, score, reasons = find_order_option_match(
                    option_rows, family, str(row.get("systemStorage", "")), "", plan
                )
            if match is None:
                return {
                    "complete": False, "reason": f"{family}_option_unresolved",
                    "amount": None, "currency": currency, "options": [],
                }
            price = option_price_for_config(match, duration, mode)
            if price is None or str(price.get("currency") or "").upper() != currency:
                return {
                    "complete": False, "reason": f"{family}_option_price_missing",
                    "amount": None, "currency": currency, "options": [],
                }
            selected_by_family[family] = {
                "family": family, "planCode": str(match.get("planCode") or ""),
                "name": str(match.get("name") or ""), "amount": float(price.get("amount") or 0),
                "currency": currency, "duration": duration, "mode": mode,
                "matchMethod": method, "matchScore": score, "matchReasons": reasons,
            }

        mandatory = [x for x in option_rows if x.get("mandatory")]
        families: dict[str, list[dict[str, Any]]] = {}
        for opt in mandatory:
            family = str(opt.get("family") or "other")
            if family in selected_by_family:
                continue
            families.setdefault(family, []).append(opt)
        for family, options in families.items():
            candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
            for opt in options:
                pr = option_price_for_config(opt, duration, mode)
                if pr is not None and str(pr.get("currency") or "").upper() == currency:
                    candidates.append((float(pr.get("amount") or 0), opt, pr))
            if not candidates:
                return {
                    "complete": False, "reason": f"mandatory_option_price_missing:{family}",
                    "amount": None, "currency": currency, "options": list(selected_by_family.values()),
                }
            candidates.sort(key=lambda x: (x[0], str(x[1].get("planCode", ""))))
            if len(candidates) > 1 and abs(candidates[0][0] - candidates[1][0]) < 1e-9:
                return {
                    "complete": False, "reason": f"mandatory_option_ambiguous:{family}",
                    "amount": None, "currency": currency, "options": list(selected_by_family.values()),
                }
            amount, opt, pr = candidates[0]
            selected_by_family[family] = {
                "family": family, "planCode": str(opt.get("planCode") or ""),
                "name": str(opt.get("name") or ""), "amount": amount,
                "currency": currency, "duration": duration, "mode": mode,
            }

        selected = list(selected_by_family.values())
        option_amount = sum(float(x.get("amount") or 0) for x in selected)
        return {
            "complete": True, "reason": "ok",
            "amount": round(base_amount + option_amount, 8), "currency": currency,
            "baseAmount": base_amount, "optionAmount": option_amount, "options": selected,
        }

    def preflight_baremetal_target(self, row_id: str, os_name: str) -> dict[str, Any]:
        row = self._find_baremetal_catalog_row(row_id)
        if row is None:
            return {"safe": False, "reason": "baremetal_configuration_not_in_catalog"}
        os_value = str(os_name or "").strip()
        if not os_value:
            return {"safe": False, "reason": "dedicated_os_missing"}
        known_os = [str(x) for x in row.get("osChoices", []) or []]
        if known_os and os_value not in known_os:
            return {"safe": False, "reason": "dedicated_os_not_in_catalog", "knownOs": known_os}
        region = self._baremetal_region_value(list(row.get("regionChoices", []) or []))
        if not region:
            return {"safe": False, "reason": "dedicated_region_unresolved"}
        duration = str(self.settings.get("orderDefaults", {}).get("priceDuration", "P1M"))
        mode = str(self.settings.get("orderDefaults", {}).get("priceMode", "default"))
        try:
            estimate = self._estimate_baremetal_checkout(row, duration, mode, force=True)
        except Exception as e:
            return {"safe": False, "reason": f"baremetal_pricing_probe_failed:{e}"}
        if not estimate.get("complete"):
            return {
                "safe": False,
                "reason": f"baremetal_checkout_estimate_incomplete:{estimate.get('reason','unknown')}",
                "estimate": estimate,
            }
        return {
            "safe": True, "reason": "ok", "region": region,
            "availableDatacenters": list(row.get("datacenters", []) or []),
            "estimate": estimate,
        }

    def upsert_baremetal_target(self, payload: dict[str, Any]) -> dict[str, Any]:
        row_id = str(payload.get("catalogId") or payload.get("id") or "")
        row = self._find_baremetal_catalog_row(row_id)
        if row is None:
            raise ValueError("Bare Metal exact configuration is not in the current catalog")
        plan = str(row.get("planCode", ""))
        os_name = str(payload.get("dedicatedOs", "")).strip()
        tid = row_id
        preflight: dict[str, Any] | None = None
        if bool(payload.get("autoOrder")):
            preflight = self.preflight_baremetal_target(row_id, os_name)
            if not bool(preflight.get("safe")):
                raise ValueError("Bare Metal 无人值守预检失败，不能启用自动下单：" + str(preflight.get("reason", "unknown")))

        with self.state_lock:
            t = self.targets.get(tid, {
                "id": tid, "productFamily": "baremetalServers", "category": "baremetalServers",
                "planCode": plan, "name": str(row.get("name") or plan),
                "memory": str(row.get("memory") or ""), "storage": str(row.get("storage") or ""),
                "systemStorage": str(row.get("systemStorage") or ""), "fqn": str(row.get("id") or ""),
                "dedicatedOs": os_name, "watch": False, "autoOrder": False,
                "desiredQty": 1, "completedQty": 0, "orderPriority": 50,
                "budgetReserveOverride": 0.0, "review": False, "reviewReason": "",
                "lastState": "unknown", "lastDatacenters": [], "eligibleDatacenter": "",
                "lastCheckAt": None, "allowDelayedAvailability": False, "inheritPrice": True,
                "priceDuration": self.settings["orderDefaults"]["priceDuration"],
                "priceMode": self.settings["orderDefaults"]["priceMode"],
                "autoPay": bool(self.settings["orderDefaults"]["autoPay"]),
            })
            t["productFamily"] = "baremetalServers"
            t["category"] = "baremetalServers"
            t["planCode"] = plan
            t["memory"] = str(row.get("memory") or "")
            t["storage"] = str(row.get("storage") or "")
            t["systemStorage"] = str(row.get("systemStorage") or "")
            t["fqn"] = str(row.get("id") or "")
            if os_name:
                t["dedicatedOs"] = os_name
            for k in [
                "name", "watch", "autoOrder", "desiredQty", "orderPriority",
                "budgetReserveOverride", "allowDelayedAvailability", "inheritPrice", "priceDuration", "priceMode", "autoPay",
            ]:
                if k in payload:
                    t[k] = payload[k]
            t["desiredQty"] = max(1, min(50, int(t.get("desiredQty", 1))))
            t["orderPriority"] = max(0, min(100, int(t.get("orderPriority", 50))))
            t["budgetReserveOverride"] = max(0.0, float(t.get("budgetReserveOverride", 0) or 0))
            self._apply_receipt_quota_to_target(tid, t)
            if preflight is not None:
                t["baremetalPreflightStatus"] = "safe"
                t["baremetalPreflightReason"] = str(preflight.get("reason", ""))
                t["baremetalRegion"] = str(preflight.get("region", ""))
                t["baremetalPreflightAt"] = now_iso()
            if int(t.get("completedQty", 0)) >= int(t.get("desiredQty", 1)):
                t["autoOrder"] = False
                t["lastOrderResult"] = "quota_reached"
            if t.get("autoOrder"):
                t["watch"] = True
            if not t.get("watch"):
                t["autoOrder"] = False
            self.targets[tid] = t
            atomic_write_json(self.targets_path, self.targets)
        self.force_poll_event.set()
        self.invalidate_snapshot()
        return dict(self.targets[tid])

    def upsert_vps_target(self, payload: dict[str, Any]) -> dict[str, Any]:
        plan = str(payload.get("planCode", "")).strip()
        os_name = str(payload.get("vpsOs", "")).strip()
        if not plan:
            raise ValueError("planCode is required")
        tid = self._vps_target_key(plan)
        preflight: dict[str, Any] | None = None
        if bool(payload.get("autoOrder")):
            preflight = self.preflight_vps_target(plan, os_name)
            if not bool(preflight.get("safe")):
                raise ValueError("VPS 无人值守预检失败，不能启用自动下单：" + str(preflight.get("reason", "unknown")))

        row = self._find_vps_catalog_row(plan) or {}
        with self.state_lock:
            t = self.targets.get(tid, {
                "id": tid,
                "productFamily": "vps",
                "planCode": plan,
                "category": "vps",
                "name": str(payload.get("name") or row.get("name") or plan),
                "vpsOs": os_name,
                "price": float(payload.get("price") or row.get("monthlyPrice") or 0),
                "watch": False,
                "autoOrder": False,
                "desiredQty": 1,
                "completedQty": 0,
                "orderPriority": 50,
                "budgetReserveOverride": 0.0,
                "review": False,
                "reviewReason": "",
                "lastState": "unknown",
                "lastDatacenters": [],
                "eligibleDatacenter": "",
                "lastCheckAt": None,
                "inheritPrice": True,
                "priceDuration": self.settings["orderDefaults"]["priceDuration"],
                "priceMode": self.settings["orderDefaults"]["priceMode"],
                "autoPay": bool(self.settings["orderDefaults"]["autoPay"]),
            })
            t["productFamily"] = "vps"
            t["category"] = "vps"
            t["planCode"] = plan
            if os_name:
                t["vpsOs"] = os_name
            for k in [
                "name", "watch", "autoOrder", "desiredQty", "orderPriority",
                "budgetReserveOverride", "inheritPrice", "priceDuration", "priceMode", "autoPay",
            ]:
                if k in payload:
                    t[k] = payload[k]
            t["desiredQty"] = max(1, min(50, int(t.get("desiredQty", 1))))
            t["orderPriority"] = max(0, min(100, int(t.get("orderPriority", 50))))
            t["budgetReserveOverride"] = max(0.0, float(t.get("budgetReserveOverride", 0) or 0))
            self._apply_receipt_quota_to_target(tid, t)
            if preflight is not None:
                t["vpsPreflightStatus"] = "safe"
                t["vpsPreflightReason"] = str(preflight.get("reason", ""))
                t["vpsPreflightAt"] = now_iso()
            if int(t.get("completedQty", 0)) >= int(t.get("desiredQty", 1)):
                t["autoOrder"] = False
                t["lastOrderResult"] = "quota_reached"
            if t.get("autoOrder"):
                t["watch"] = True
            if not t.get("watch"):
                t["autoOrder"] = False
            self.targets[tid] = t
            atomic_write_json(self.targets_path, self.targets)
        self.force_poll_event.set()
        self.invalidate_snapshot()
        return dict(self.targets[tid])

    def upsert_target(self, payload: dict[str, Any]) -> dict[str, Any]:
        product_family = str(payload.get("productFamily") or "eco")
        if product_family == "vps":
            return self.upsert_vps_target(payload)
        if product_family == "baremetalServers":
            return self.upsert_baremetal_target(payload)
        plan = str(payload.get("planCode", "")).strip()
        memory = str(payload.get("memory", "")).strip()
        storage = str(payload.get("storage", "")).strip()
        category = normalize_category_key(payload.get("category") or payload.get("categoryKey")) or "kimsufi"
        if not plan:
            raise ValueError("planCode is required")
        tid = self._target_key(plan, memory, storage, category)

        row = next((x for x in self.catalog if str(x.get("id", "")) == tid), None)
        configuration_validation: dict[str, Any] | None = None
        if bool(payload.get("autoOrder")) and category != "kimsufi" and row is not None:
            existing = dict(self.targets.get(tid) or {})
            if (
                str(existing.get("orderConfigurationValidationStatus", "")) == "safe"
                and str(existing.get("orderConfigurationValidationContext", ""))
                == self._order_configuration_context(plan)
            ):
                configuration_validation = {
                    "status": "safe", "safe": True, "reason": "cached",
                    "context": self._order_configuration_context(plan),
                    "manualConfigurations": {},
                }
            else:
                configuration_validation = self.preflight_order_configurations(plan)
            if not bool(configuration_validation.get("safe")):
                reason = str(configuration_validation.get("reason", "configuration preflight failed"))
                raise ValueError(
                    "该非 Kimsufi 目标存在无人值守下单配置风险，不能启用自动下单："
                    + reason
                )

        if bool(payload.get("autoOrder")) and row is not None:
            ord_state = self.catalog_row_orderability(row)
            if ord_state.get("status") == "availability_only":
                raise ValueError(
                    "该配置仅存在于 availability 数据中，当前 OVH cart 不提供对应下单 option，"
                    "因此不能启用自动下单。"
                )

        with self.state_lock:
            t = self.targets.get(tid, {
                "id": tid,
                "planCode": plan,
                "category": category,
                "name": str(payload.get("name", plan)),
                "memory": memory,
                "storage": storage,
                "price": float(payload.get("price") or 0),
                "watch": False,
                "autoOrder": False,
                "desiredQty": 1,
                "completedQty": 0,
                "orderPriority": 50,
                "budgetReserveOverride": 0.0,
                "review": False,
                "reviewReason": "",
                "lastState": "unknown",
                "lastDatacenters": [],
                "eligibleDatacenter": "",
                "lastCheckAt": None,
                "orderMemoryOption": "",
                "orderStorageOption": "",
                "orderMemoryIncluded": False,
                "orderStorageIncluded": False,
                "inheritPrice": True,
                "priceDuration": self.settings["orderDefaults"]["priceDuration"],
                "priceMode": self.settings["orderDefaults"]["priceMode"],
                "autoPay": bool(self.settings["orderDefaults"]["autoPay"]),
            })
            t["category"] = category
            if configuration_validation is not None:
                t["orderConfigurationValidationStatus"] = str(configuration_validation.get("status", ""))
                t["orderConfigurationValidationReason"] = str(configuration_validation.get("reason", ""))
                t["orderConfigurationValidationContext"] = str(configuration_validation.get("context", ""))
                t["orderConfigurationManualRequired"] = dict(configuration_validation.get("manualConfigurations", {}) or {})
                t["orderConfigurationValidationAt"] = now_iso()
            for k in ["name", "price", "watch", "autoOrder", "desiredQty", "orderPriority",
                      "budgetReserveOverride", "orderMemoryOption", "orderStorageOption",
                      "inheritPrice", "priceDuration", "priceMode", "autoPay"]:
                if k in payload:
                    t[k] = payload[k]
            t["desiredQty"] = max(1, min(50, int(t.get("desiredQty", 1))))
            t["orderPriority"] = max(0, min(100, int(t.get("orderPriority", 50))))
            t["budgetReserveOverride"] = max(0.0, float(t.get("budgetReserveOverride", 0) or 0))
            # Receipts remain the durable purchase-count source of truth even if a
            # target was removed and re-added in the same live process.
            self._apply_receipt_quota_to_target(tid, t)
            if int(t.get("completedQty", 0)) >= int(t.get("desiredQty", 1)):
                t["autoOrder"] = False
                t["lastOrderResult"] = "quota_reached"
            if t.get("autoOrder"):
                t["watch"] = True
            if not t.get("watch"):
                t["autoOrder"] = False
            self.targets[tid] = t
            atomic_write_json(self.targets_path, self.targets)

        if t.get("autoOrder"):
            if row is None:
                with self.state_lock:
                    tt = self.targets.get(tid)
                    if tt:
                        tt["catalogPresent"] = False
                        tt["catalogMissingAt"] = tt.get("catalogMissingAt") or now_iso()
                        tt["lastOrderResult"] = "armed_waiting_catalog"
                        atomic_write_json(self.targets_path, self.targets)
            elif not self._target_option_satisfied(t, "memory") or not self._target_option_satisfied(t, "storage"):
                self.resolve_order_options(tid)
        self.force_poll_event.set()
        self.invalidate_snapshot()
        return dict(self.targets[tid])

    def remove_target(self, target_id: str) -> None:
        with self.state_lock:
            if target_id in self.targets:
                if self.targets[target_id].get("review"):
                    raise ValueError("Clear REVIEW before removing this target.")
                self.targets.pop(target_id)
                atomic_write_json(self.targets_path, self.targets)
        self.invalidate_snapshot()

    def resolve_order_options(self, target_id: str) -> dict[str, Any]:
        with self.state_lock:
            t = self.targets.get(target_id)
            if not t:
                raise KeyError(target_id)
            plan = t["planCode"]
            memory = t.get("memory", "")
            storage = t.get("storage", "")

        # Prefer OVH raw cart option objects because they preserve family,
        # productName and the real option planCode. This uses the exact same
        # matcher as configuration pricing, so UI and checkout cannot disagree.
        public_error = ""
        try:
            pricing = self.public_pricing(plan, force=True)
            option_rows = list(pricing.get("options", []) or [])
            mem_match, mem_method, mem_score, mem_reasons = find_order_option_match(
                option_rows, "memory", memory, str(t.get("orderMemoryOption", "") or ""), plan
            ) if memory else (None, "not_needed", 0.0, [])
            sto_match, sto_method, sto_score, sto_reasons = find_order_option_match(
                option_rows, "storage", storage, str(t.get("orderStorageOption", "") or ""), plan
            ) if storage else (None, "not_needed", 0.0, [])

            mem_default = self.catalog_default_match(plan, "memory", memory, force=False) if memory and mem_match is None else None
            sto_default = self.catalog_default_match(plan, "storage", storage, force=False) if storage and sto_match is None else None
            cache_key = self._catalog_option_cache_key(plan)
            if cache_key not in self.catalog_option_cache:
                if memory and mem_match is None:
                    mem_default = self.catalog_default_match(plan, "memory", memory, force=True)
                if storage and sto_match is None:
                    sto_default = self.catalog_default_match(plan, "storage", storage, force=True)
            with self.state_lock:
                if memory and mem_match is not None:
                    t["orderMemoryOption"] = str(mem_match.get("planCode", "") or "")
                    t["orderMemoryIncluded"] = False
                elif memory and mem_default is not None:
                    t["orderMemoryOption"] = ""
                    t["orderMemoryIncluded"] = True
                if storage and sto_match is not None:
                    t["orderStorageOption"] = str(sto_match.get("planCode", "") or "")
                    t["orderStorageIncluded"] = False
                elif storage and sto_default is not None:
                    t["orderStorageOption"] = ""
                    t["orderStorageIncluded"] = True
                t["optionMatchDiagnostics"] = {
                    "memory": {"method": (mem_method if mem_match is not None else (mem_default or {}).get("method", mem_method)), "score": mem_score, "reasons": mem_reasons + (["included_in_base_plan"] if mem_default else []), "generic": memory},
                    "storage": {"method": (sto_method if sto_match is not None else (sto_default or {}).get("method", sto_method)), "score": sto_score, "reasons": sto_reasons + (["included_in_base_plan"] if sto_default else []), "generic": storage},
                }
                unresolved = []
                if memory and not self._target_option_satisfied(t, "memory"):
                    unresolved.append("memory")
                if storage and not self._target_option_satisfied(t, "storage"):
                    unresolved.append("storage")
                if not unresolved:
                    t["optionResolutionError"] = ""
                    atomic_write_json(self.targets_path, self.targets)
                    return dict(t)
        except Exception as e:
            public_error = str(e)

        # Compatibility fallback to kimsufi-notifier's textual --list-options.
        args = [
            "order", "--plan-code", plan, "--list-options",
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
        ]
        r = self.run_cli(args)
        if r.code == 0:
            mem = resolve_full_option(r.output, "memory", memory, plan) if memory else ""
            sto = resolve_full_option(r.output, "storage", storage, plan) if storage else ""
            with self.state_lock:
                if memory and mem:
                    t["orderMemoryOption"] = mem
                if storage and sto:
                    t["orderStorageOption"] = sto

        with self.state_lock:
            unresolved = []
            if memory and not self._target_option_satisfied(t, "memory"):
                unresolved.append("memory")
            if storage and not self._target_option_satisfied(t, "storage"):
                unresolved.append("storage")
            parts = []
            if unresolved:
                parts.append("Could not resolve: " + ", ".join(unresolved))
            if public_error:
                parts.append("OVH raw option lookup: " + public_error[:500])
            if r.code != 0:
                parts.append(f"--list-options failed: {r.output[-500:]}")
            t["optionResolutionError"] = " | ".join(parts)
            atomic_write_json(self.targets_path, self.targets)
            return dict(t)

    def _product_price_cache_key(self, product: str, plan_code: str) -> str:
        base = f"{self.settings.get('endpoint','')}|{self.settings.get('country','')}"
        return f"{base}|{plan_code}" if product == "eco" else f"{base}|{product}|{plan_code}"

    def _price_cache_key(self, plan_code: str, product: str = "eco") -> str:
        return self._product_price_cache_key(product, plan_code)

    def _ovh_pricing_cache_key(self, plan_code: str, product: str = "eco") -> str:
        return self._product_price_cache_key(product, plan_code)

    def _catalog_option_cache_key(self, plan_code: str) -> str:
        return f"{self.settings.get('endpoint','')}|{self.settings.get('country','')}|{plan_code}"

    def refresh_catalog_option_metadata(self, plan_codes: list[str], *, force: bool = True) -> dict[str, str]:
        plans = sorted(set(str(x).strip() for x in plan_codes if str(x).strip()))
        if not force:
            plans = [x for x in plans if self._catalog_option_cache_key(x) not in self.catalog_option_cache]
        if not plans:
            return {}
        errors: dict[str, str] = {}
        workers = max(1, min(6, int(self.settings.get("catalogWorkers", 4))))
        fetched: dict[str, dict[str, Any]] = {}
        def fetch(plan: str):
            r = self.run_cli(self.check_list_options_command(plan))
            fam = parse_catalog_options_output(r.output)
            if r.code != 0 and not fam:
                raise RuntimeError(f"check --list-options failed ({r.code}): {r.output[-800:]}")
            return plan, {"schemaVersion": CATALOG_OPTION_CACHE_SCHEMA, "planCode": plan, "updatedAt": now_iso(), "families": fam}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs={pool.submit(fetch,p):p for p in plans}
            for fut in as_completed(futs):
                plan=futs[fut]
                try:
                    pp,data=fut.result(); fetched[pp]=data
                except Exception as e:
                    errors[plan]=str(e)
        with self.state_lock:
            for plan,data in fetched.items():
                self.catalog_option_cache[self._catalog_option_cache_key(plan)] = data
            atomic_write_json(self.catalog_option_cache_path, self.catalog_option_cache)
        return errors

    def catalog_option_metadata(self, plan_code: str, *, force: bool = False) -> dict[str, Any]:
        key=self._catalog_option_cache_key(plan_code)
        if force:
            errs=self.refresh_catalog_option_metadata([plan_code], force=True)
            if plan_code in errs:
                raise LookupError(errs[plan_code])
        data=self.catalog_option_cache.get(key)
        if not isinstance(data,dict):
            raise LookupError("catalog option metadata is not cached")
        return data

    def catalog_default_match(self, plan_code: str, family: str, generic: str, *, force: bool = False) -> dict[str, Any] | None:
        try:
            meta=self.catalog_option_metadata(plan_code, force=force)
        except Exception:
            return None
        families=meta.get("families",{}) if isinstance(meta,dict) else {}
        rows=list(families.get(family,[]) or [])
        generic_n=_normalize_option_text(generic)
        # Exact generic token is authoritative. Description semantic fallback is
        # allowed only when there is one unique default candidate.
        for x in rows:
            if _normalize_option_text(x.get("value","")) == generic_n and bool(x.get("default")):
                return {**x,"family":family,"method":"catalog_default_exact"}
        defaults=[x for x in rows if bool(x.get("default"))]
        scored=[]
        for x in defaults:
            pseudo={"family":family,"planCode":str(x.get("value","")),"name":str(x.get("description",""))}
            score,reasons=_semantic_option_score(family,generic,pseudo,plan_code)
            if score>0: scored.append((score,x,reasons))
        scored.sort(key=lambda z:-z[0])
        threshold=90 if family=='memory' else 120 if family=='storage' else 70
        if scored and scored[0][0]>=threshold and (len(scored)==1 or scored[0][0]-scored[1][0]>=8):
            return {**scored[0][1],"family":family,"method":"catalog_default_semantic","score":scored[0][0],"reasons":scored[0][2]}
        return None

    def _target_option_satisfied(self, target: dict[str, Any], family: str) -> bool:
        if family == "memory":
            return (not target.get("memory")) or bool(target.get("orderMemoryOption")) or bool(target.get("orderMemoryIncluded"))
        if family == "storage":
            return (not target.get("storage")) or bool(target.get("orderStorageOption")) or bool(target.get("orderStorageIncluded"))
        return True

    def _ovh_api_base(self) -> str:
        endpoint = str(self.settings.get("endpoint", "ovh-eu"))
        base = OVH_API_BASES.get(endpoint)
        if not base:
            raise ValueError(f"unsupported OVH API endpoint for public pricing: {endpoint}")
        return base.rstrip("/")

    def _ovh_public_url(self, path: str) -> str:
        endpoint = str(self.settings.get("endpoint", "ovh-eu"))
        if path.startswith("/v1/") or path.startswith("/v2/"):
            base = OVH_MODERN_API_BASES.get(endpoint)
            if not base:
                raise ValueError(f"unsupported OVH API endpoint for modern API: {endpoint}")
            return base.rstrip("/") + path
        return self._ovh_api_base() + path

    def _ovh_public_json(
        self, method: str, path: str, *, query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None, timeout: int = 45
    ) -> Any:
        url = self._ovh_public_url(path)
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        method_u = method.upper()
        data = None if body is None else json.dumps(body).encode("utf-8")
        attempts = 2 if method_u == "GET" else 1
        last_error: Exception | None = None
        last_detail = ""
        for attempt in range(attempts):
            req = Request(url, data=data, method=method_u)
            req.add_header("Accept", "application/json")
            req.add_header("User-Agent", f"KimsufiStockCommander/{APP_VERSION}")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                if not raw:
                    return None
                try:
                    return json.loads(raw.decode("utf-8"))
                except Exception as e:
                    raise RuntimeError(f"OVH public API returned invalid JSON for {path}: {raw[:400]!r}") from e
            except Exception as e:
                last_error = e
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "replace")[:1200]  # type: ignore[attr-defined]
                except Exception:
                    pass
                last_detail = detail
                error_text = str(e).lower()
                transient = (
                    "timed out" in error_text
                    or "timeout" in error_text
                    or "10060" in error_text
                    or "connection reset" in error_text
                    or "remote end closed" in error_text
                    or "temporarily unavailable" in error_text
                    or "http error 429" in error_text
                    or "http error 502" in error_text
                    or "http error 503" in error_text
                    or "http error 504" in error_text
                )
                if method_u == "GET" and transient and attempt + 1 < attempts:
                    time.sleep(0.75 * (2 ** attempt))
                    continue
                break
        assert last_error is not None
        raise RuntimeError(
            f"OVH public API {method_u} {path} failed after {attempts if method_u == 'GET' else 1} attempt(s): "
            f"{last_error}{(' | '+last_detail) if last_detail else ''}"
        ) from last_error


    def _ovh_auth_timestamp(self) -> int:
        now_mono = time.monotonic()
        if self._ovh_time_delta_seconds is None or now_mono - self._ovh_time_delta_checked_at > 300:
            remote = int(self._ovh_public_json("GET", "/auth/time", timeout=15))
            self._ovh_time_delta_seconds = float(remote) - time.time()
            self._ovh_time_delta_checked_at = now_mono
        return int(time.time() + float(self._ovh_time_delta_seconds or 0.0))

    def _ovh_signed_json(
        self, method: str, path: str, *, query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None, timeout: int = 45
    ) -> Any:
        app_key = str(os.environ.get("OVH_APP_KEY", "") or "")
        app_secret = str(os.environ.get("OVH_APP_SECRET", "") or "")
        consumer_key = str(os.environ.get("OVH_CONSUMER_KEY", "") or "")
        if not app_key or not app_secret or not consumer_key:
            raise RuntimeError("OVH credentials are incomplete")

        url = self._ovh_public_url(path)
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        method_u = method.upper()
        body_text = "" if body is None else json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        data = None if body is None else body_text.encode("utf-8")
        timestamp = self._ovh_auth_timestamp()
        signature_input = f"{app_secret}+{consumer_key}+{method_u}+{url}+{body_text}+{timestamp}"
        signature = "$1$" + hashlib.sha1(signature_input.encode("utf-8")).hexdigest()

        req = Request(url, data=data, method=method_u)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", f"KimsufiStockCommander/{APP_VERSION}")
        req.add_header("X-Ovh-Application", app_key)
        req.add_header("X-Ovh-Consumer", consumer_key)
        req.add_header("X-Ovh-Timestamp", str(timestamp))
        req.add_header("X-Ovh-Signature", signature)
        if data is not None:
            req.add_header("Content-Type", "application/json;charset=utf-8")
        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except Exception as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:1600]  # type: ignore[attr-defined]
            except Exception:
                pass
            raise RuntimeError(
                f"OVH authenticated API {method_u} {path} failed: {e}{(' | '+detail) if detail else ''}"
            ) from e
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise RuntimeError(f"OVH authenticated API returned invalid JSON for {path}: {raw[:400]!r}") from e

    def _vps_datacenter_rules(self, plan_code: str, os_name: str = "") -> dict[str, Any]:
        query = {
            "ovhSubsidiary": str(self.settings.get("country", "IE")),
            "planCode": str(plan_code),
        }
        if os_name:
            query["os"] = str(os_name)
        errors: list[str] = []
        for path in ("/v1/vps/order/rule/datacenter", "/vps/order/rule/datacenter"):
            try:
                return normalize_vps_datacenter_rules(self._ovh_public_json("GET", path, query=query))
            except Exception as e:
                errors.append(f"{path}: {e}")
        raise RuntimeError(" ; ".join(errors))

    def _create_public_pricing_cart(self) -> str:
        expire = datetime.now(timezone.utc).timestamp() + 86400
        expire_iso = datetime.fromtimestamp(expire, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        payload = {
            "description": f"Kimsufi Stock Commander {APP_VERSION} price scan",
            "expire": expire_iso,
            "ovhSubsidiary": str(self.settings.get("country", "IE")),
        }
        obj = self._ovh_public_json("POST", "/order/cart", body=payload, timeout=15)
        cart_id = str((obj or {}).get("cartId", ""))
        if not cart_id:
            raise RuntimeError("OVH public API cart creation returned no cartId")
        return cart_id

    def _delete_public_pricing_cart(self, cart_id: str) -> None:
        try:
            self._ovh_public_json("DELETE", f"/order/cart/{cart_id}", timeout=20)
        except Exception:
            # Price scans must not fail merely because cleanup failed; carts expire automatically.
            pass

    def _normalize_public_base_prices(self, raw: Any, plan_code: str) -> list[dict[str, Any]]:
        infos = raw if isinstance(raw, list) else []
        info = next((x for x in infos if str(x.get("planCode", "")) == plan_code), None)
        if info is None and infos:
            info = infos[0]
        if not isinstance(info, dict):
            return []
        rows: list[dict[str, Any]] = []
        for p in info.get("prices", []) or []:
            if not isinstance(p, dict):
                continue
            price = p.get("price") if isinstance(p.get("price"), dict) else {}
            amount = money_value(price)
            currency = str(price.get("currencyCode", "") or "").upper()
            duration = str(p.get("duration", "") or "")
            mode = str(p.get("pricingMode", "") or "")
            if not duration or not mode or amount is None:
                continue
            rows.append({
                "duration": duration,
                "mode": mode,
                "price": str(price.get("text", "") or f"{amount:.2f} {currency}"),
                "amount": amount,
                "currency": currency,
                "description": str(p.get("description", "") or ""),
                "pricingType": str(p.get("pricingType", "") or ""),
                "interval": p.get("interval"),
                "capacities": list(p.get("capacities", []) or []),
            })
        return rows

    def _normalize_public_options(self, raw: Any) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for opt in raw if isinstance(raw, list) else []:
            if not isinstance(opt, dict):
                continue
            prices: list[dict[str, Any]] = []
            for p in opt.get("prices", []) or []:
                if not isinstance(p, dict):
                    continue
                price = p.get("price") if isinstance(p.get("price"), dict) else {}
                amount = money_value(price)
                if amount is None:
                    continue
                prices.append({
                    "duration": str(p.get("duration", "") or ""),
                    "mode": str(p.get("pricingMode", "") or ""),
                    "amount": amount,
                    "currency": str(price.get("currencyCode", "") or "").upper(),
                    "text": str(price.get("text", "") or ""),
                    "priceInUcents": p.get("priceInUcents"),
                })
            rows.append({
                "family": str(opt.get("family", "") or ""),
                "planCode": str(opt.get("planCode", "") or ""),
                "name": str(opt.get("productName", "") or ""),
                "mandatory": bool(opt.get("mandatory")),
                "prices": prices,
            })
        return rows

    def _demo_public_pricing(self, plan_code: str) -> dict[str, Any]:
        base_prices = parse_price_output(DEMO_PRICES.get(plan_code, DEMO_PRICES.get("26skle05", "")))
        variants = parse_check_output(DEMO_CHECKS.get(plan_code, ""))
        options: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for v in variants:
            for family, generic in (("memory", v.get("memory", "")), ("storage", v.get("storage", ""))):
                if not generic or (family, generic) in seen:
                    continue
                seen.add((family, generic))
                # Deliberately make demo configurations differ so regressions are visible.
                if family == "memory":
                    monthly = 0.0
                else:
                    monthly = 2.0 if "nvme" in generic.lower() else 1.0
                prices = []
                for b in base_prices:
                    months = price_duration_months(str(b.get("duration", ""))) or 1.0
                    prices.append({
                        "duration": b.get("duration", ""), "mode": b.get("mode", ""),
                        "amount": round(monthly * months, 2), "currency": b.get("currency", "EUR"),
                        "text": f"{monthly * months:.2f} {b.get('currency','EUR')}",
                    })
                options.append({
                    "family": family, "planCode": f"{generic}-{plan_code}",
                    "name": f"Demo {family} {generic}", "mandatory": True, "prices": prices,
                })
        return {"planCode": plan_code, "updatedAt": now_iso(), "prices": base_prices, "options": options, "source": "demo"}

    def refresh_public_product_pricing(self, product: str, plan_codes: list[str], *, force: bool = True) -> dict[str, str]:
        product = str(product or "eco")
        if product not in SUPPORTED_PRODUCT_FAMILIES:
            raise ValueError(f"unsupported OVH cart product: {product}")
        plans = sorted(set(str(x).strip() for x in plan_codes if str(x).strip()))
        if not plans:
            return {}
        errors: dict[str, str] = {}

        if self.demo:
            with self.state_lock:
                for plan in plans:
                    data = self._demo_public_pricing(plan)
                    data["productFamily"] = product
                    self.ovh_pricing_cache[self._ovh_pricing_cache_key(plan, product)] = data
                    self.price_cache[self._price_cache_key(plan, product)] = {
                        "planCode": plan, "productFamily": product, "updatedAt": data["updatedAt"],
                        "prices": data["prices"], "source": "ovh-public-demo",
                    }
                ovh_snapshot = dict(self.ovh_pricing_cache)
                price_snapshot = dict(self.price_cache)
            atomic_write_json(self.ovh_pricing_cache_path, ovh_snapshot)
            atomic_write_json(self.price_cache_path, price_snapshot)
            return errors

        if not force:
            plans = [p for p in plans if self._ovh_pricing_cache_key(p, product) not in self.ovh_pricing_cache]
            if not plans:
                return errors

        # Background/automatic pricing is best-effort. A cart creation timeout
        # must be returned as per-plan pricing errors, not promoted to an HTTP
        # 500 that also floods errors.log with a traceback.
        try:
            cart_id = self._create_public_pricing_cart()
        except Exception as e:
            msg = str(e)
            return {plan: msg for plan in plans}

        try:
            workers = max(1, min(4, int(self.settings.get("catalogWorkers", 4))))

            def fetch_plan(plan: str) -> tuple[str, dict[str, Any]]:
                base_raw = self._ovh_public_json(
                    "GET", f"/order/cart/{cart_id}/{product}",
                    query={"planCode": plan}, timeout=20,
                )
                options_raw = self._ovh_public_json(
                    "GET", f"/order/cart/{cart_id}/{product}/options",
                    query={"planCode": plan}, timeout=20,
                )
                base_prices = self._normalize_public_base_prices(base_raw, plan)
                options = self._normalize_public_options(options_raw)
                if not base_prices:
                    raise ValueError(f"OVH /{product} returned no usable plan prices")
                return plan, {
                    "planCode": plan, "productFamily": product, "updatedAt": now_iso(),
                    "prices": base_prices, "options": options, "source": "ovh-public-cart-api",
                }

            fetched: dict[str, dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(fetch_plan, p): p for p in plans}
                for fut in as_completed(futs):
                    plan = futs[fut]
                    try:
                        got_plan, data = fut.result()
                        fetched[got_plan] = data
                    except Exception as e:
                        errors[plan] = str(e)

            if fetched:
                with self.state_lock:
                    for plan, data in fetched.items():
                        self.ovh_pricing_cache[self._ovh_pricing_cache_key(plan, product)] = data
                        self.price_cache[self._price_cache_key(plan, product)] = {
                            "planCode": plan, "productFamily": product, "updatedAt": data["updatedAt"],
                            "prices": data["prices"], "source": "ovh-public-cart-api",
                        }
                    # Copy references under the lock, serialize/write outside it.
                    ovh_snapshot = dict(self.ovh_pricing_cache)
                    price_snapshot = dict(self.price_cache)
                atomic_write_json(self.ovh_pricing_cache_path, ovh_snapshot)
                atomic_write_json(self.price_cache_path, price_snapshot)
        finally:
            self._delete_public_pricing_cart(cart_id)
        return errors

    def refresh_public_pricing(self, plan_codes: list[str], *, force: bool = True) -> dict[str, str]:
        return self.refresh_public_product_pricing("eco", plan_codes, force=force)

    def public_product_pricing(self, product: str, plan_code: str, *, force: bool = False) -> dict[str, Any]:
        plan = str(plan_code or "").strip()
        if not plan:
            raise ValueError("planCode is required")
        key = self._ovh_pricing_cache_key(plan, product)
        cached = self.ovh_pricing_cache.get(key)
        if force:
            errors = self.refresh_public_product_pricing(product, [plan], force=True)
            if plan in errors:
                raise ValueError(errors[plan])
            cached = self.ovh_pricing_cache.get(key)
        if not isinstance(cached, dict):
            raise LookupError(f"OVH public pricing is not cached for {product}")
        return cached

    def public_pricing(self, plan_code: str, *, force: bool = False) -> dict[str, Any]:
        return self.public_product_pricing("eco", plan_code, force=force)


    def list_product_prices(self, product: str, plan_code: str, *, force: bool = True) -> list[dict[str, Any]]:
        data = self.public_product_pricing(product, plan_code, force=force)
        rows = data.get("prices") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{product} public pricing returned no usable rows")
        return rows

    def _catalog_product_monthly_base(self, product: str, plan_code: str) -> tuple[float | None, str]:
        rows = self.product_catalogs.get(product, []) if isinstance(self.product_catalogs, dict) else []
        for row in rows or []:
            if str(row.get("planCode", "")) != str(plan_code):
                continue
            try:
                amount = None if row.get("monthlyPrice") is None else float(row.get("monthlyPrice"))
            except (TypeError, ValueError):
                amount = None
            if amount is not None and amount >= 0:
                return amount, str(row.get("currency", "") or "").upper()
        return None, ""

    def _project_catalog_row_checkout(
        self, row: dict[str, Any], duration: str, mode: str, pricing_error: str
    ) -> dict[str, Any]:
        """Display-only fallback when public pricing/cart lookup is unavailable.

        The catalog monthly price is plan-level data.  Mandatory option pricing is
        deliberately marked incomplete, so this fallback can improve comparison UI
        without ever satisfying unattended-order price preflight.
        """
        months = price_duration_months(duration)
        try:
            monthly = None if row.get("monthlyPrice") is None else float(row.get("monthlyPrice"))
        except (TypeError, ValueError):
            monthly = None
        currency = str(row.get("currency", "") or "").upper()
        if months is None or monthly is None or monthly < 0:
            return {
                "complete": False,
                "estimateOnly": False,
                "reason": "pricing_backend_unavailable",
                "amount": None,
                "currency": currency,
                "options": [],
                "pricingError": pricing_error,
            }
        amount = round(monthly * months, 8)
        return {
            "complete": False,
            "estimateOnly": True,
            "reason": "pricing_backend_unavailable_catalog_projection",
            "amount": amount,
            "currency": currency,
            "baseAmount": amount,
            "optionAmount": 0.0,
            "monthlyEquivalent": round(monthly, 8),
            "projectionMonths": months,
            "projectionSource": "catalog monthly price; public pricing cart unavailable",
            "projectionSourceDuration": "P1M",
            "projectionSourceMode": "default",
            "requestedDuration": duration,
            "requestedMode": mode,
            "optionEstimateComplete": False,
            "incompleteOptionFamilies": ["pricing_options_unavailable"],
            "options": [],
            "pricingError": pricing_error,
        }

    def _project_product_checkout_from_monthly(
        self, product: str, plan_code: str, data: dict[str, Any],
        duration: str, mode: str,
    ) -> dict[str, Any]:
        """Display-only projection for an unsupported checkout profile."""
        months = price_duration_months(duration)
        if months is None:
            return {"complete": False, "estimateOnly": False, "reason": "base_price_missing",
                    "amount": None, "currency": "", "options": []}

        prices = list(data.get("prices", []) or [])
        monthly_base = next(
            (x for x in prices if x.get("duration") == "P1M" and x.get("mode") == "default"),
            None,
        )
        if monthly_base is not None:
            base_monthly = float(monthly_base.get("amount") or 0)
            currency = str(monthly_base.get("currency") or "").upper()
            source = "P1M/default cart price"
        else:
            base_monthly, currency = self._catalog_product_monthly_base(product, plan_code)
            source = "catalog monthly price"
        if base_monthly is None:
            return {"complete": False, "estimateOnly": False, "reason": "base_price_missing",
                    "amount": None, "currency": "", "options": []}

        mandatory = [x for x in (data.get("options", []) or []) if x.get("mandatory")]
        by_family: dict[str, list[dict[str, Any]]] = {}
        for opt in mandatory:
            by_family.setdefault(str(opt.get("family") or "other"), []).append(opt)

        option_monthly = 0.0
        selected: list[dict[str, Any]] = []
        incomplete_families: list[str] = []
        for family, options in by_family.items():
            candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
            for opt in options:
                pr = option_price_for_config(opt, "P1M", "default")
                if pr is not None and (not currency or str(pr.get("currency") or "").upper() == currency):
                    candidates.append((float(pr.get("amount") or 0), opt, pr))
            if not candidates:
                incomplete_families.append(family)
                continue
            candidates.sort(key=lambda x: (x[0], str(x[1].get("planCode", ""))))
            amount, opt, pr = candidates[0]
            option_monthly += amount
            selected.append({
                "family": family, "planCode": str(opt.get("planCode") or ""),
                "name": str(opt.get("name") or ""), "amount": round(amount * months, 8),
                "monthlyAmount": amount, "currency": currency or str(pr.get("currency") or "").upper(),
                "duration": duration, "mode": mode,
            })

        total_monthly = base_monthly + option_monthly
        return {
            "complete": False, "estimateOnly": True,
            "reason": "checkout_profile_unavailable_projected",
            "amount": round(total_monthly * months, 8), "currency": currency,
            "baseAmount": round(base_monthly * months, 8),
            "optionAmount": round(option_monthly * months, 8),
            "monthlyEquivalent": round(total_monthly, 8),
            "projectionMonths": months,
            "projectionSource": source,
            "projectionSourceDuration": "P1M",
            "projectionSourceMode": "default",
            "requestedDuration": duration, "requestedMode": mode,
            "optionEstimateComplete": not incomplete_families,
            "incompleteOptionFamilies": incomplete_families,
            "options": selected,
        }

    def estimate_product_checkout(
        self, product: str, plan_code: str, duration: str, mode: str, *, force: bool = True
    ) -> dict[str, Any]:
        data = self.public_product_pricing(product, plan_code, force=force)
        prices = list(data.get("prices", []) or [])
        base = next((x for x in prices if x.get("duration") == duration and x.get("mode") == mode), None)
        if base is None:
            return self._project_product_checkout_from_monthly(
                product, plan_code, data, duration, mode
            )
        base_amount = float(base.get("amount") or 0)
        currency = str(base.get("currency") or "").upper()
        mandatory = [x for x in (data.get("options", []) or []) if x.get("mandatory")]
        by_family: dict[str, list[dict[str, Any]]] = {}
        for opt in mandatory:
            by_family.setdefault(str(opt.get("family") or "other"), []).append(opt)
        selected: list[dict[str, Any]] = []
        option_amount = 0.0
        for family, options in by_family.items():
            candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
            for opt in options:
                pr = option_price_for_config(opt, duration, mode)
                if pr is not None and str(pr.get("currency") or "").upper() == currency:
                    candidates.append((float(pr.get("amount") or 0), opt, pr))
            if not candidates:
                return {
                    "complete": False, "reason": f"mandatory_option_price_missing:{family}",
                    "amount": None, "currency": currency, "options": selected,
                }
            candidates.sort(key=lambda x: (x[0], str(x[1].get("planCode", ""))))
            if len(candidates) > 1 and abs(candidates[0][0] - candidates[1][0]) < 1e-9:
                return {
                    "complete": False, "reason": f"mandatory_option_ambiguous:{family}",
                    "amount": None, "currency": currency, "options": selected,
                }
            amount, opt, pr = candidates[0]
            option_amount += amount
            selected.append({
                "family": family, "planCode": str(opt.get("planCode") or ""),
                "name": str(opt.get("name") or ""), "amount": amount,
                "currency": currency, "duration": duration, "mode": mode,
            })
        return {
            "complete": True, "reason": "ok", "amount": round(base_amount + option_amount, 8),
            "currency": currency, "baseAmount": base_amount, "optionAmount": option_amount,
            "options": selected,
        }

    def list_prices(self, plan_code: str, *, force: bool = True) -> list[dict[str, Any]]:
        plan_code = str(plan_code).strip()
        if not plan_code:
            raise ValueError("planCode is required")
        try:
            data = self.public_pricing(plan_code, force=force)
            rows = data.get("prices") if isinstance(data, dict) else None
            if isinstance(rows, list) and rows:
                return rows
        except Exception as public_error:
            # Compatibility fallback for environments where the public cart endpoint is blocked.
            key = self._price_cache_key(plan_code)
            if not force:
                cached = self.price_cache.get(key) or {}
                rows = cached.get("prices") if isinstance(cached, dict) else None
                if isinstance(rows, list) and rows:
                    return rows
            args = [
                "order", "--plan-code", plan_code, "--list-prices",
                "--endpoint", str(self.settings["endpoint"]),
                "--country", str(self.settings["country"]),
            ]
            r = self.run_cli(args)
            if r.code != 0:
                raise ValueError(f"public pricing failed: {public_error}; --list-prices failed ({r.code}): {r.output[-1200:]}")
            rows = parse_price_output(r.output)
            if not rows:
                raise ValueError(f"public pricing failed: {public_error}; --list-prices returned no parseable rows")
            with self.state_lock:
                self.price_cache[key] = {"planCode": plan_code, "updatedAt": now_iso(), "prices": rows, "source": "cli-fallback"}
                atomic_write_json(self.price_cache_path, self.price_cache)
            return rows

    def payment_profile_snapshot(self, catalog_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        rows_source = self.catalog if catalog_rows is None else catalog_rows
        plan_codes = sorted(set(str(x.get("planCode", "")) for x in rows_source if x.get("planCode")))
        union: dict[tuple[str, str], dict[str, Any]] = {}
        by_plan: dict[str, list[dict[str, Any]]] = {}
        for plan in plan_codes:
            cached = self.price_cache.get(self._price_cache_key(plan)) or {}
            rows = cached.get("prices") if isinstance(cached, dict) else None
            if not isinstance(rows, list):
                continue
            by_plan[plan] = rows
            for row in rows:
                key = (str(row.get("duration", "")), str(row.get("mode", "")))
                if not all(key):
                    continue
                item = union.setdefault(key, {
                    "duration": key[0], "mode": key[1], "supportCount": 0,
                    "samplePrice": row.get("price", ""), "sampleDescription": row.get("description", ""),
                })
                item["supportCount"] += 1
        profiles = sorted(union.values(), key=lambda x: price_profile_sort_key(x.get("duration", ""), x.get("mode", "")))
        return {"profiles": profiles, "byPlan": by_plan, "cachedPlanCount": len(by_plan), "catalogPlanCount": len(plan_codes)}

    def scan_payment_profiles(self, *, force: bool = True) -> dict[str, Any]:
        if not self.catalog:
            if self.catalog_refreshing:
                raise ValueError("服务器目录正在加载，请等目录状态变为‘已缓存’后再扫描付款组合。")
            self.refresh_catalog()
        if not self.catalog:
            raise ValueError("服务器目录尚未加载成功，无法扫描付款组合。")
        plan_codes = sorted(set(str(x.get("planCode", "")) for x in self.catalog if x.get("planCode")))
        errors = self.refresh_public_pricing(plan_codes, force=force)
        catalog_errors = self.refresh_catalog_option_metadata(plan_codes, force=force)
        snap = self.payment_profile_snapshot()
        snap["errors"] = errors
        snap["catalogOptionErrors"] = catalog_errors
        snap["configurationScan"] = {
            "planCount": len(plan_codes), "cachedPlanCount": len(plan_codes) - len(errors),
            "errors": errors,
            "previews": self.configuration_price_snapshot(),
            "monthlyPreviews": self.configuration_monthly_price_snapshot(),
            "source": "ovh-public-cart-api" if not self.demo else "demo",
        }
        return snap

    def _config_price_cache_key(self, plan_code: str, duration: str, mode: str) -> str:
        return f"{self.settings.get('endpoint','')}|{self.settings.get('country','')}|{plan_code}|{duration}|{mode}"

    def list_order_options(self, plan_code: str, duration: str, mode: str, *, force: bool = True) -> list[dict[str, Any]]:
        # Compatibility view backed by the raw OVH option price arrays. Missing
        # prices stay None; they are never silently converted to zero.
        data = self.public_pricing(plan_code, force=force)
        rows: list[dict[str, Any]] = []
        for opt in data.get("options", []) or []:
            if not opt.get("mandatory"):
                continue
            pr = option_price_for_config(opt, duration, mode)
            rows.append({
                "family": opt.get("family", ""), "planCode": opt.get("planCode", ""),
                "name": opt.get("name", ""),
                "price": "" if pr is None else pr.get("text", ""),
                "amount": None if pr is None else pr.get("amount"),
                "currency": "" if pr is None else pr.get("currency", ""),
                "priceKnown": pr is not None,
            })
        return rows

    def _cached_plan_price(self, plan_code: str, duration: str, mode: str) -> dict[str, Any] | None:
        cached = self.price_cache.get(self._price_cache_key(plan_code)) or {}
        rows = cached.get("prices") if isinstance(cached, dict) else None
        if not isinstance(rows, list):
            return None
        return next((x for x in rows if x.get("duration") == duration and x.get("mode") == mode), None)

    def catalog_row_orderability(self, row: dict[str, Any]) -> dict[str, Any]:
        """Classify availability rows against the current order/cart catalog.

        availability-only means the availability API exposes a combination that
        cannot currently be represented by the cart's mandatory memory/storage
        options (and is not a catalog default). Such rows may still be useful
        for observation, but are not safe candidates for automatic ordering.
        """
        plan_code = str(row.get("planCode", "") or "")
        generic = {
            "memory": str(row.get("memory", "") or ""),
            "storage": str(row.get("storage", "") or ""),
        }
        if not plan_code:
            return {"status": "unknown", "orderable": None, "reason": "plan_missing", "families": {}}

        try:
            pricing = self.public_pricing(plan_code, force=False)
        except Exception as e:
            return {
                "status": "unknown", "orderable": None,
                "reason": f"pricing_not_cached:{e}", "families": {}
            }

        options = list(pricing.get("options", []) or [])
        try:
            self.catalog_option_metadata(plan_code, force=False)
            catalog_meta_ready = True
        except Exception:
            catalog_meta_ready = False

        families: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        unresolved_without_catalog: list[str] = []

        for family in ("memory", "storage"):
            value = generic[family]
            if not value:
                families[family] = {"status": "not_applicable", "genericValue": value}
                continue

            match, method, score, reasons = find_order_option_match(
                options, family, value, "", plan_code
            )
            if match is not None:
                families[family] = {
                    "status": "cart_option",
                    "genericValue": value,
                    "planCode": str(match.get("planCode", "") or ""),
                    "name": str(match.get("name", "") or ""),
                    "method": method,
                    "score": score,
                    "reasons": reasons,
                }
                continue

            default_item = self.catalog_default_match(plan_code, family, value) if catalog_meta_ready else None
            if default_item is not None:
                families[family] = {
                    "status": "included_default",
                    "genericValue": value,
                    "planCode": "",
                    "name": str(default_item.get("description", "") or "Included in base plan"),
                    "method": str(default_item.get("method", "catalog_default")),
                    "score": float(default_item.get("score", 1000) or 1000),
                    "reasons": list(default_item.get("reasons", []) or []),
                }
                continue

            if not catalog_meta_ready:
                unresolved_without_catalog.append(family)
                families[family] = {
                    "status": "unknown",
                    "genericValue": value,
                    "method": method,
                    "score": score,
                    "reasons": reasons,
                }
                continue

            missing.append(family)
            families[family] = {
                "status": "availability_only",
                "genericValue": value,
                "method": method,
                "score": score,
                "reasons": reasons,
            }

        if unresolved_without_catalog:
            return {
                "status": "unknown",
                "orderable": None,
                "reason": "catalog_option_metadata_not_cached",
                "missingFamilies": unresolved_without_catalog,
                "families": families,
            }

        if missing:
            return {
                "status": "availability_only",
                "orderable": False,
                "reason": "cart_missing:" + ",".join(missing),
                "missingFamilies": missing,
                "families": families,
            }

        return {
            "status": "orderable",
            "orderable": True,
            "reason": "ok",
            "missingFamilies": [],
            "families": families,
        }

    def orderability_snapshot(self) -> dict[str, Any]:
        return {
            str(row.get("id", "")): self.catalog_row_orderability(row)
            for row in self.catalog
        }

    def estimate_catalog_row_price(
        self, row: dict[str, Any], duration: str, mode: str, *,
        force_options: bool = False, target: dict[str, Any] | None = None,
        orderability_hint: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        plan_code = str(row.get("planCode", "") or "")
        # When caches are available, explicitly distinguish an availability-only
        # ghost combination from an ordinary price lookup/matcher failure.
        if not force_options:
            orderability = orderability_hint if orderability_hint is not None else self.catalog_row_orderability(row)
            if orderability.get("status") == "availability_only":
                return {
                    "complete": False, "reason": "availability_only", "planCode": plan_code,
                    "duration": duration, "mode": mode, "amount": None, "baseAmount": None,
                    "optionAmount": None, "currency": "", "options": [],
                    "orderability": orderability,
                }
        try:
            pricing = self.public_pricing(plan_code, force=force_options)
        except Exception as e:
            return {
                "complete": False, "reason": f"pricing_not_cached:{e}", "planCode": plan_code,
                "duration": duration, "mode": mode, "amount": None, "baseAmount": None,
                "optionAmount": None, "currency": "", "options": [],
            }
        price_row = next((x for x in pricing.get("prices", []) if x.get("duration") == duration and x.get("mode") == mode), None)
        if not price_row:
            return {
                "complete": False, "reason": "plan_price_missing_for_profile", "planCode": plan_code,
                "duration": duration, "mode": mode, "amount": None, "baseAmount": None,
                "optionAmount": None, "currency": "", "options": [],
            }
        base = max(0.0, float(price_row.get("amount", 0) or 0))
        currency = str(price_row.get("currency", "") or "").upper()
        options = list(pricing.get("options", []) or [])

        selected_full = {
            "memory": str((target or {}).get("orderMemoryOption", "") or ""),
            "storage": str((target or {}).get("orderStorageOption", "") or ""),
        }
        generic = {"memory": str(row.get("memory", "") or ""), "storage": str(row.get("storage", "") or "")}
        option_total = 0.0
        breakdown: list[dict[str, Any]] = []
        complete = True
        reasons: list[str] = []
        matched_raw_families: set[str] = set()

        mandatory = [x for x in options if x.get("mandatory")]
        grouped: dict[str, list[dict[str, Any]]] = {}
        for opt in mandatory:
            grouped.setdefault(str(opt.get("family", "")), []).append(opt)

        for family in ("memory", "storage"):
            if not generic[family] and not selected_full[family]:
                continue
            match, match_method, match_score, match_reasons = find_order_option_match(
                options, family, generic[family], selected_full[family], plan_code
            )
            if match is None:
                default_item = self.catalog_default_match(plan_code, family, generic[family])
                if default_item is not None:
                    breakdown.append({
                        "family": family, "planCode": "", "name": str(default_item.get("description", "") or "Included in base plan"),
                        "amount": 0.0, "currency": currency, "priceKnown": True,
                        "matchMethod": str(default_item.get("method", "catalog_default")),
                        "matchScore": float(default_item.get("score", 1000) or 1000),
                        "matchReasons": list(default_item.get("reasons", []) or []) + ["included_in_base_plan"],
                        "genericValue": generic[family], "includedInBase": True,
                    })
                    continue
                complete = False
                reasons.append(f"option_missing:{family}")
                breakdown.append({
                    "family": family, "planCode": "", "name": "", "amount": None,
                    "currency": currency, "priceKnown": False, "matchMethod": match_method,
                    "matchScore": match_score, "matchReasons": match_reasons,
                    "genericValue": generic[family],
                })
                continue
            matched_raw_families.add(str(match.get("family", "") or ""))
            pr = option_price_for_config(match, duration, mode)
            if pr is None:
                complete = False
                reasons.append(f"option_price_missing:{family}:{duration}/{mode}")
                breakdown.append({
                    "family": family, "planCode": match.get("planCode", ""), "name": match.get("name", ""),
                    "amount": None, "currency": currency, "priceKnown": False,
                    "matchMethod": match_method, "matchScore": match_score,
                    "matchReasons": match_reasons, "genericValue": generic[family],
                })
                continue
            row_currency = str(pr.get("currency", "") or "").upper()
            if row_currency and currency and row_currency != currency:
                complete = False
                reasons.append(f"option_currency_mismatch:{family}")
                continue
            amount = max(0.0, float(pr.get("amount", 0) or 0))
            option_total += amount
            breakdown.append({
                "family": family, "planCode": match.get("planCode", ""), "name": match.get("name", ""),
                "amount": amount, "currency": row_currency or currency, "priceKnown": True,
                "matchMethod": match_method, "matchScore": match_score,
                "matchReasons": match_reasons, "genericValue": generic[family],
            })

        # Mirror kimsufi-notifier: for every other mandatory family, choose the
        # cheapest option under the default monthly profile, then price that same
        # option under the requested profile.
        for family, family_rows in grouped.items():
            if family in {"memory", "storage"} or family in matched_raw_families:
                continue
            chosen = cheapest_mandatory_option(family_rows)
            if chosen is None:
                complete = False
                reasons.append(f"mandatory_option_unknown:{family}")
                continue
            pr = option_price_for_config(chosen, duration, mode)
            if pr is None:
                complete = False
                reasons.append(f"option_price_missing:{family}:{duration}/{mode}")
                breakdown.append({
                    "family": family, "planCode": chosen.get("planCode", ""), "name": chosen.get("name", ""),
                    "amount": None, "currency": currency, "priceKnown": False,
                })
                continue
            row_currency = str(pr.get("currency", "") or "").upper()
            if row_currency and currency and row_currency != currency:
                complete = False
                reasons.append(f"option_currency_mismatch:{family}")
                continue
            amount = max(0.0, float(pr.get("amount", 0) or 0))
            option_total += amount
            breakdown.append({
                "family": family, "planCode": chosen.get("planCode", ""), "name": chosen.get("name", ""),
                "amount": amount, "currency": row_currency or currency, "priceKnown": True,
            })

        total = round(base + option_total, 2) if complete else None
        return {
            "complete": complete, "reason": "ok" if complete else ";".join(reasons),
            "planCode": plan_code, "duration": duration, "mode": mode,
            "amount": total, "baseAmount": round(base, 2),
            "optionAmount": round(option_total, 2), "currency": currency,
            "options": breakdown, "source": str(pricing.get("source", "ovh-public-cart-api")),
            "note": "recurring_or_commitment_price_excl_tax_setup_not_included",
        }

    def configuration_price_snapshot(self) -> dict[str, Any]:
        previews: dict[str, dict[str, Any]] = {}
        for row in self.catalog:
            target = self.targets.get(str(row.get("id", "")))
            duration, mode = self.effective_price_config(target or {})
            previews[str(row.get("id", ""))] = self.estimate_catalog_row_price(
                row, duration, mode, force_options=False, target=target
            )
        return previews

    def configuration_monthly_price_snapshot(self) -> dict[str, Any]:
        previews: dict[str, dict[str, Any]] = {}
        for row in self.catalog:
            target = self.targets.get(str(row.get("id", "")))
            previews[str(row.get("id", ""))] = self.estimate_catalog_row_price(
                row, "P1M", "default", force_options=False, target=target
            )
        return previews

    def pricing_diagnostics(self, row_id: str, *, force: bool = False) -> dict[str, Any]:
        row=next((x for x in self.catalog if str(x.get("id",""))==str(row_id)),None)
        if row is None:
            raise KeyError(row_id)
        plan=str(row.get("planCode","") or "")
        if force:
            self.refresh_public_pricing([plan], force=True)
            self.refresh_catalog_option_metadata([plan], force=True)
        pricing=self.public_pricing(plan, force=False)
        try: catalog_meta=self.catalog_option_metadata(plan, force=False)
        except Exception as e: catalog_meta={"error":str(e),"families":{}}
        monthly=self.estimate_catalog_row_price(row,"P1M","default",force_options=False)
        dur=str(self.settings.get("orderDefaults",{}).get("priceDuration","P1M"))
        mode=str(self.settings.get("orderDefaults",{}).get("priceMode","default"))
        period=self.estimate_catalog_row_price(row,dur,mode,force_options=False)
        return {"row":row,"planCode":plan,"catalogOptions":catalog_meta,"rawCartOptions":pricing.get("options",[]),
                "planPrices":pricing.get("prices",[]),"monthlyEstimate":monthly,"periodEstimate":period,
                "orderability":self.catalog_row_orderability(row)}


    def _product_plan_monthly_default(self, plan: dict[str, Any]) -> tuple[float | None, str]:
        prices = self._normalize_public_base_prices([plan], str(plan.get("planCode", "") or ""))
        preferred = next((x for x in prices if x.get("duration") == "P1M" and x.get("mode") == "default"), None)
        if preferred is None and prices:
            preferred = prices[0]
        if not preferred:
            return None, ""
        return float(preferred.get("amount") or 0), str(preferred.get("currency") or "")

    def refresh_vps_catalog(self) -> list[dict[str, Any]]:
        public_catalog = self._ovh_public_json(
            "GET", "/order/catalog/public/vps",
            query={"ovhSubsidiary": str(self.settings.get("country", "IE"))},
            timeout=45,
        )
        # The public catalog contains order options/addons as well as base VPS
        # offers.  OVH marks models currently sold through the order funnel with
        # blobs.tags=order-funnel:show; use that source-of-truth instead of
        # guessing from planCode prefixes.
        plans = _catalog_public_plans(public_catalog, required_tag="order-funnel:show")
        if not plans:
            raise ValueError("OVH public VPS catalog returned no order-funnel plans")
        workers = max(1, min(6, int(self.settings.get("catalogWorkers", 4))))

        plan_codes = [str(p.get("planCode") or "").strip() for p in plans if str(p.get("planCode") or "").strip()]
        aggregate_rules: dict[str, dict[str, Any]] = {}
        aggregate_error = ""
        if plan_codes:
            try:
                aggregate_raw = self._ovh_public_json(
                    "GET", "/v1/vps/order/rule/datacenter/aggregated",
                    query={
                        "ovhSubsidiary": str(self.settings.get("country", "IE")),
                        "planCodes": ",".join(plan_codes),
                    },
                    timeout=60,
                )
                aggregate_rules = normalize_vps_aggregated_datacenter_rules(aggregate_raw)
            except Exception as e:
                # Bulk catalog refresh deliberately does NOT fall back to one
                # availability request per plan. A single aggregate failure is
                # represented as unknown availability for this refresh; selected
                # targets can still use their narrow polling/preflight path later.
                aggregate_error = str(e)

        def build(plan: dict[str, Any]) -> dict[str, Any]:
            code = str(plan.get("planCode", "") or "")
            if not code:
                raise ValueError("VPS plan without planCode")
            rules = aggregate_rules.get(code)
            rule_error = ""
            if rules is None:
                # Catalog refresh is a bulk/read path: never fan out to one
                # request per VPS plan when the aggregate endpoint fails.
                # Target polling/preflight can still query a selected plan.
                rules = {"datacenters": [], "availableDatacenters": []}
                rule_error = aggregate_error or "aggregated datacenter rules missing plan"
            amount, currency = _catalog_public_monthly_price(public_catalog, plan)
            available = list(rules.get("availableDatacenters", []) or [])
            return {
                "id": f"vps|{code}",
                "productFamily": "vps",
                "productLabel": PRODUCT_FAMILY_LABELS["vps"],
                "planCode": code,
                "name": str(plan.get("invoiceName") or plan.get("product") or code),
                "productType": str(plan.get("pricingType") or ""),
                "monthlyPrice": amount,
                "currency": currency,
                "status": "available" if available else ("unknown" if rule_error else "unavailable"),
                "datacenters": available,
                "datacenterRules": list(rules.get("datacenters", []) or []),
                "osChoices": _catalog_config_values(public_catalog, code, "vps_os"),
                "catalogDatacenters": [x.lower() for x in _catalog_config_values(public_catalog, code, "vps_datacenter")],
                "availabilityError": rule_error,
            }

        rows: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(build, p) for p in plans]
            for fut in as_completed(futs):
                rows.append(fut.result())
        rows.sort(key=lambda x: (str(x.get("name", "")), str(x.get("planCode", ""))))
        return rows

    def refresh_baremetal_catalog(self) -> list[dict[str, Any]]:
        public_catalog = self._ovh_public_json(
            "GET", "/order/catalog/public/baremetalServers",
            query={"ovhSubsidiary": str(self.settings.get("country", "IE"))},
            timeout=60,
        )
        plans = _catalog_public_plans(public_catalog)
        if not plans:
            raise ValueError("OVH public Bare Metal catalog returned no plans")

        # The availability endpoint is already aggregate. Fetch once instead of
        # issuing one request per plan; the latter produced thousands of rows and
        # a large burst of 10054/10060 failures on live Windows runs.
        availability_by_plan: dict[str, list[dict[str, Any]]] = {}
        availability_error = ""
        try:
            availability_raw = self._ovh_public_json(
                "GET", "/dedicated/server/datacenter/availabilities", timeout=20
            )
            for item in availability_raw if isinstance(availability_raw, list) else []:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("planCode", "") or "")
                if code:
                    availability_by_plan.setdefault(code, []).append(item)
        except Exception as e:
            availability_error = str(e)
            self.log_error(f"baremetal availability aggregate: {e}")

        rows: list[dict[str, Any]] = []
        for plan in plans:
            code = str(plan.get("planCode", "") or "")
            if not code:
                continue
            amount, currency = _catalog_public_monthly_price(public_catalog, plan)
            configs = normalize_baremetal_availability(
                availability_by_plan.get(code, []), plan_code=code
            )
            error = availability_error
            if not configs:
                configs = [{
                    "fqn": code, "planCode": code, "memory": "", "storage": "",
                    "systemStorage": "", "datacenters": [], "orderableDatacenters": [],
                    "inStockDatacenters": [],
                }]
            for cfg in configs:
                orderable = list(cfg.get("orderableDatacenters", []) or [])
                instock = list(cfg.get("inStockDatacenters", []) or [])
                fqn = str(cfg.get("fqn") or code)
                rows.append({
                    "id": f"baremetalServers|{fqn}",
                    "productFamily": "baremetalServers",
                    "productLabel": PRODUCT_FAMILY_LABELS["baremetalServers"],
                    "range": classify_baremetal_range(code),
                    "planCode": code,
                    "name": str(plan.get("invoiceName") or plan.get("product") or code),
                    "productType": str(plan.get("pricingType") or ""),
                    "memory": str(cfg.get("memory") or ""),
                    "storage": str(cfg.get("storage") or ""),
                    "systemStorage": str(cfg.get("systemStorage") or ""),
                    "monthlyPrice": amount,
                    "currency": currency,
                    "status": "in_stock" if instock else ("orderable" if orderable else ("unknown" if error else "unavailable")),
                    "datacenters": instock or orderable,
                    "availability": list(cfg.get("datacenters", []) or []),
                    "catalogDatacenters": [x.lower() for x in _catalog_config_values(public_catalog, code, "dedicated_datacenter")],
                    "osChoices": _catalog_config_values(public_catalog, code, "dedicated_os"),
                    "regionChoices": _catalog_config_values(public_catalog, code, "region"),
                    "availabilityError": error,
                })

        rows.sort(key=lambda x: (str(x.get("range", "")), str(x.get("name", "")), str(x.get("memory", "")), str(x.get("storage", ""))))
        return rows


    def _cloud_project_service(self) -> str:
        return str(
            self.settings.get("cloudProjectService")
            or os.environ.get("OVH_CLOUD_PROJECT_SERVICE", "")
            or ""
        ).strip()

    def refresh_public_cloud_catalog(self) -> list[dict[str, Any]]:
        project = self._cloud_project_service()
        if not project:
            raise ValueError(
                "Public Cloud requires cloudProjectService or OVH_CLOUD_PROJECT_SERVICE"
            )
        pid = quote(project, safe="")
        availability = self._ovh_signed_json(
            "GET",
            f"/v2/publicCloud/project/{pid}/reference/productAvailability",
            query={"type": "INSTANCE"},
            timeout=60,
        )
        flavors = self._ovh_signed_json(
            "GET",
            f"/v2/publicCloud/project/{pid}/reference/instance/flavor",
            timeout=60,
        )
        rows = flatten_cloud_instance_availability(availability, flavors, project)
        if not rows:
            raise ValueError("Public Cloud INSTANCE availability returned no usable rows")
        return rows


    def public_cloud_compatibility_audit(self) -> dict[str, Any]:
        """Read-only project audit for the prerequisites of future instance creation."""
        project = self._cloud_project_service()
        if not project:
            raise ValueError("Public Cloud requires cloudProjectService or OVH_CLOUD_PROJECT_SERVICE")
        pid = quote(project, safe="")
        calls: list[str] = []

        def get(path: str, *, query: dict[str, Any] | None = None) -> Any:
            calls.append(path)
            return self._ovh_signed_json("GET", path, query=query, timeout=60)

        availability = get(
            f"/v2/publicCloud/project/{pid}/reference/productAvailability",
            query={"type": "INSTANCE"},
        )
        flavors = get(f"/v2/publicCloud/project/{pid}/reference/instance/flavor")
        images = get(f"/v2/publicCloud/project/{pid}/reference/instance/image")
        rows = flatten_cloud_instance_availability(availability, flavors, project)

        image_rows = [x for x in (images if isinstance(images, list) else []) if isinstance(x, dict)]
        images_by_region: dict[str, list[dict[str, Any]]] = {}
        for image in image_rows:
            loc = image.get("location") if isinstance(image.get("location"), dict) else {}
            region = str(loc.get("region") or "").strip()
            if not region:
                continue
            images_by_region.setdefault(region.lower(), []).append(image)

        candidates: list[dict[str, Any]] = []
        for row in rows:
            region = str(row.get("region") or "")
            region_images = images_by_region.get(region.lower(), [])
            active_images = [
                x for x in region_images
                if str(x.get("status") or "").lower() in {"active", "available", "ready"}
            ]
            if not active_images:
                active_images = region_images
            actionable = (
                str(row.get("status") or "") == "available"
                and bool(row.get("flavorId"))
                and bool(active_images)
            )
            if actionable:
                candidates.append({
                    "id": str(row.get("id") or ""),
                    "name": str(row.get("name") or ""),
                    "flavorId": str(row.get("flavorId") or ""),
                    "region": region,
                    "availabilityZone": str(row.get("availabilityZone") or ""),
                    "gpus": int(row.get("gpus") or 0),
                    "vcpus": int(row.get("vcpus") or 0),
                    "ramMB": int(row.get("ramMB") or 0),
                    "diskGB": int(row.get("diskGB") or 0),
                    "imageCount": len(active_images),
                    "sampleImages": [
                        {
                            "id": str(x.get("id") or ""),
                            "name": str(x.get("name") or ""),
                            "status": str(x.get("status") or ""),
                            "osType": str(x.get("osType") or ""),
                        }
                        for x in active_images[:8]
                    ],
                })

        gpu_rows = [x for x in rows if int(x.get("gpus") or 0) > 0]
        available_rows = [x for x in rows if str(x.get("status") or "") == "available"]
        quota_blocked = [x for x in rows if str(x.get("status") or "") == "quota_blocked"]
        region_inactive = [x for x in rows if str(x.get("status") or "") == "region_inactive"]
        unknown = [
            x for x in rows
            if str(x.get("status") or "") not in {
                "available", "unavailable", "quota_blocked", "region_inactive"
            }
        ]
        return {
            "kind": "ovh-public-cloud-compatibility-audit",
            "time": now_iso(),
            "commanderVersion": APP_VERSION,
            "projectId": project,
            "safety": {
                "signedGetOnly": True,
                "instanceCreateAttempted": False,
                "instanceMutationAttempted": False,
                "autoOrderStateChanged": False,
            },
            "summary": {
                "availabilityRows": len(rows),
                "availableRows": len(available_rows),
                "gpuRows": len(gpu_rows),
                "availableGpuRows": sum(1 for x in gpu_rows if str(x.get("status") or "") == "available"),
                "quotaBlockedRows": len(quota_blocked),
                "regionInactiveRows": len(region_inactive),
                "unknownStatusRows": len(unknown),
                "flavorRows": len(flavors) if isinstance(flavors, list) else 0,
                "imageRows": len(image_rows),
                "imageRegions": len(images_by_region),
                "actionableCandidateRows": len(candidates),
            },
            "candidates": candidates[:200],
            "gpuAvailability": [
                {
                    "name": str(x.get("name") or ""),
                    "flavorId": str(x.get("flavorId") or ""),
                    "region": str(x.get("region") or ""),
                    "availabilityZone": str(x.get("availabilityZone") or ""),
                    "gpus": int(x.get("gpus") or 0),
                    "status": str(x.get("status") or ""),
                    "quotaStatus": str(x.get("quotaStatus") or ""),
                    "stockStatus": x.get("stockStatus"),
                }
                for x in gpu_rows[:200]
            ],
            "readEndpoints": calls,
        }

    def refresh_product_catalogs(self) -> dict[str, Any]:
        families = normalize_product_families(self.settings.get("productFamilies"))
        results: dict[str, list[dict[str, Any]]] = {}
        errors: dict[str, str] = {}
        for family in families:
            if family == "eco":
                continue
            try:
                if family == "vps":
                    rows = self.refresh_vps_catalog()
                elif family == "baremetalServers":
                    rows = self.refresh_baremetal_catalog()
                elif family == "publicCloud":
                    if not self._cloud_project_service():
                        results[family] = []
                        self.product_catalog_errors.pop(family, None)
                        continue
                    rows = self.refresh_public_cloud_catalog()
                else:
                    raise ValueError(f"unsupported product family: {family}")
                results[family] = rows
                self.product_catalog_updated_at[family] = now_iso()
                self.product_catalog_errors.pop(family, None)
            except Exception as e:
                errors[family] = str(e)
                self.product_catalog_errors[family] = str(e)
                self.log_error(f"product catalog {family}: {traceback.format_exc()}")
        with self.state_lock:
            for family in SUPPORTED_PRODUCT_FAMILIES:
                if family == "eco":
                    continue
                if family in results:
                    self.product_catalogs[family] = results[family]
                elif family not in families:
                    self.product_catalogs.pop(family, None)
                    self.product_catalog_errors.pop(family, None)
                    self.product_catalog_updated_at.pop(family, None)
            # Lists are replaced wholesale and never mutated by the serializer;
            # a shallow top-level snapshot is enough to move expensive JSON I/O
            # out of state_lock.
            product_catalog_snapshot = dict(self.product_catalogs)
        atomic_write_json(self.product_catalog_path, product_catalog_snapshot)
        self._refresh_known_datacenters_cache()
        return {
            "families": families,
            "counts": {k: len(v) for k, v in self.product_catalogs.items()},
            "errors": dict(self.product_catalog_errors),
        }

    def eco_compatibility_audit(
        self, *, categories: list[str] | None = None, sample_per_category: int = 1
    ) -> dict[str, Any]:
        """Run a bounded, non-checkout compatibility audit against the live environment.

        Safety boundary:
        - no OVH credentials are read;
        - no cart is assigned to an account;
        - no checkout/payment endpoint is called;
        - anonymous public carts may be created to inspect Eco prices/options and
          required configurations, matching upstream's own read/diagnostic flow.
        """
        selected = normalize_categories(
            categories if categories is not None else self.settings.get("categories"),
            self.settings.get("category", "kimsufi"),
        )
        sample_n = max(1, min(3, int(sample_per_category or 1)))
        caps = self.probe_cli_capabilities(force=True)
        report: dict[str, Any] = {
            "kind": "ovh-eco-compatibility-audit",
            "time": now_iso(),
            "commanderVersion": APP_VERSION,
            "endpoint": str(self.settings.get("endpoint", "")),
            "country": str(self.settings.get("country", "")),
            "categories": selected,
            "samplePerCategory": sample_n,
            "cli": caps,
            "safety": {
                "checkoutAttempted": False,
                "authenticatedRequestsUsed": False,
                "accountCartAssigned": False,
                "autoOrderStateChanged": False,
                "anonymousPublicCartsMayBeCreated": True,
                "operationalCachesMayBeWarmed": True,
            },
            "categoryResults": [],
            "summary": {
                "categoriesRequested": len(selected),
                "categoriesOk": 0,
                "categoriesPartial": 0,
                "categoriesBlocked": 0,
                "categoriesError": 0,
                "plansSeen": 0,
                "samplesChecked": 0,
                "samplesOk": 0,
                "samplesWarn": 0,
                "samplesError": 0,
            },
        }

        sample_refs: list[tuple[str, dict[str, Any]]] = []
        for category in selected:
            item: dict[str, Any] = {
                "category": category,
                "displayName": CATEGORY_LABELS.get(category, category),
                "status": "pending",
                "listExitCode": None,
                "planCount": 0,
                "availablePlanCount": 0,
                "samples": [],
                "errors": [],
            }
            if category != "kimsufi":
                reason = self.non_kimsufi_cli_block_reason()
                if reason:
                    item["status"] = "blocked"
                    item["errors"].append(reason)
                    report["summary"]["categoriesBlocked"] += 1
                    report["categoryResults"].append(item)
                    continue

            try:
                r = self.run_cli(self.list_command(category), timeout=90)
                item["listExitCode"] = int(r.code)
                plans = parse_list_output(r.output)
                if r.code not in (0, 1):
                    raise RuntimeError(f"list failed ({r.code}): {r.output[-1200:]}")
                if not plans:
                    raise RuntimeError(f"list returned no parseable plans (exit={r.code})")
                item["planCount"] = len(plans)
                item["availablePlanCount"] = sum(1 for p in plans if p.get("status") == "available")
                report["summary"]["plansSeen"] += len(plans)

                # Deterministic sample: prefer one currently available plan, then
                # sold-out plans, then fill by planCode. This exercises both paths
                # without turning the audit into a full catalog stress test.
                ordered: list[dict[str, Any]] = []
                available = sorted(
                    (p for p in plans if p.get("status") == "available"),
                    key=lambda p: str(p.get("planCode", "")),
                )
                unavailable = sorted(
                    (p for p in plans if p.get("status") != "available"),
                    key=lambda p: str(p.get("planCode", "")),
                )
                if available:
                    ordered.append(available[0])
                if unavailable and len(ordered) < sample_n:
                    ordered.append(unavailable[0])
                for p in sorted(plans, key=lambda p: str(p.get("planCode", ""))):
                    if len(ordered) >= sample_n:
                        break
                    if all(str(x.get("planCode")) != str(p.get("planCode")) for x in ordered):
                        ordered.append(p)
                for p in ordered[:sample_n]:
                    sample_refs.append((category, dict(p)))
                    item["samples"].append({
                        "planCode": str(p.get("planCode", "")),
                        "name": str(p.get("name", "")),
                        "catalogStatus": str(p.get("status", "")),
                        "catalogDatacenters": list(p.get("datacenters", []) or []),
                        "status": "pending",
                    })
                item["status"] = "pending_samples"
            except Exception as e:
                item["status"] = "error"
                item["errors"].append(f"{type(e).__name__}: {e}")
                report["summary"]["categoriesError"] += 1
            report["categoryResults"].append(item)

        plans_to_price = sorted(set(str(p.get("planCode", "")) for _, p in sample_refs if p.get("planCode")))
        pricing_errors = self.refresh_public_pricing(plans_to_price, force=True) if plans_to_price else {}
        catalog_errors = self.refresh_catalog_option_metadata(plans_to_price, force=True) if plans_to_price else {}

        category_index = {
            str(x.get("category")): x for x in report["categoryResults"] if isinstance(x, dict)
        }
        for category, plan_row in sample_refs:
            plan = str(plan_row.get("planCode", ""))
            cat_result = category_index[category]
            sample = next(
                (x for x in cat_result["samples"] if str(x.get("planCode")) == plan),
                None,
            )
            if sample is None:
                continue
            report["summary"]["samplesChecked"] += 1
            sample_errors: list[str] = []
            sample_warnings: list[str] = []

            try:
                check = self.run_cli(self.check_command(plan), timeout=90)
                variants = parse_check_output(check.output)
                if check.code not in (0, 1) and not variants:
                    sample_errors.append(f"check failed ({check.code}): {check.output[-800:]}")
                sample["availability"] = {
                    "exitCode": int(check.code),
                    "variantCount": len(variants),
                    "availableVariantCount": sum(1 for v in variants if v.get("status") == "available"),
                    "sampleVariants": [
                        {
                            "memory": str(v.get("memory", "")),
                            "storage": str(v.get("storage", "")),
                            "status": str(v.get("status", "")),
                            "datacenters": list(v.get("datacenters", []) or []),
                        }
                        for v in variants[:3]
                    ],
                }
            except Exception as e:
                variants = []
                sample_errors.append(f"availability: {type(e).__name__}: {e}")

            try:
                config = self.preflight_order_configurations(plan) if category != "kimsufi" else None
                if config is None:
                    rr = self.run_cli(self.order_list_configurations_command(plan), timeout=90)
                    if rr.code != 0:
                        config = {
                            "status": "error", "safe": False,
                            "reason": f"list-configurations failed ({rr.code}): {rr.output[-800:]}",
                            "manualConfigurations": {},
                        }
                    else:
                        all_cfg = parse_required_configurations_output(rr.output)
                        manual_cfg = {
                            label: values for label, values in all_cfg.items()
                            if label not in {"dedicated_datacenter", "region"}
                        }
                        config = {
                            "status": "manual_required" if manual_cfg else "safe",
                            "safe": not bool(manual_cfg),
                            "reason": ("interactive_required:" + ",".join(sorted(manual_cfg))) if manual_cfg else "ok",
                            "manualConfigurations": manual_cfg,
                            "allConfigurations": all_cfg,
                        }
                sample["requiredConfigurations"] = {
                    "status": str(config.get("status", "")),
                    "safeForUnattended": bool(config.get("safe")),
                    "reason": str(config.get("reason", "")),
                    "manualConfigurations": dict(config.get("manualConfigurations", {}) or {}),
                }
                if not config.get("safe"):
                    sample_warnings.append("required configuration needs manual selection")
            except Exception as e:
                sample_errors.append(f"requiredConfigurations: {type(e).__name__}: {e}")

            if plan in pricing_errors:
                sample_errors.append("pricing: " + str(pricing_errors[plan]))
            else:
                try:
                    pricing = self.public_pricing(plan, force=False)
                    mandatory = [x for x in (pricing.get("options", []) or []) if x.get("mandatory")]
                    families = sorted(set(str(x.get("family", "")) for x in mandatory if x.get("family")))
                    sample["pricing"] = {
                        "status": "ok",
                        "priceProfileCount": len(pricing.get("prices", []) or []),
                        "mandatoryOptionCount": len(mandatory),
                        "mandatoryOptionFamilies": families,
                        "source": str(pricing.get("source", "")),
                    }
                except Exception as e:
                    sample_errors.append(f"pricing: {type(e).__name__}: {e}")

            if plan in catalog_errors:
                sample_warnings.append("catalog options: " + str(catalog_errors[plan]))
            else:
                try:
                    meta = self.catalog_option_metadata(plan, force=False)
                    fam = dict(meta.get("families", {}) or {})
                    sample["catalogOptions"] = {
                        "status": "ok",
                        "families": {
                            str(k): {
                                "count": len(v) if isinstance(v, list) else 0,
                                "defaultCount": sum(
                                    1 for x in v if isinstance(x, dict) and x.get("default")
                                ) if isinstance(v, list) else 0,
                            }
                            for k, v in fam.items()
                        },
                    }
                except Exception as e:
                    sample_warnings.append(f"catalog options: {type(e).__name__}: {e}")

            orderability_samples: list[dict[str, Any]] = []
            for variant in variants[:3]:
                row = {
                    **plan_row,
                    **variant,
                    "categoryKey": category,
                    "id": self._target_key(
                        plan,
                        str(variant.get("memory", "")),
                        str(variant.get("storage", "")),
                        category,
                    ),
                }
                try:
                    state = self.catalog_row_orderability(row)
                    orderability_samples.append({
                        "memory": str(variant.get("memory", "")),
                        "storage": str(variant.get("storage", "")),
                        "status": str(state.get("status", "")),
                        "reason": str(state.get("reason", "")),
                        "missingFamilies": list(state.get("missingFamilies", []) or []),
                    })
                except Exception as e:
                    orderability_samples.append({
                        "memory": str(variant.get("memory", "")),
                        "storage": str(variant.get("storage", "")),
                        "status": "error",
                        "reason": f"{type(e).__name__}: {e}",
                        "missingFamilies": [],
                    })
            sample["orderabilitySamples"] = orderability_samples
            sample["errors"] = sample_errors
            sample["warnings"] = sample_warnings
            if sample_errors:
                sample["status"] = "error"
                report["summary"]["samplesError"] += 1
            elif sample_warnings:
                sample["status"] = "warning"
                report["summary"]["samplesWarn"] += 1
            else:
                sample["status"] = "ok"
                report["summary"]["samplesOk"] += 1

        for item in report["categoryResults"]:
            if item.get("status") in {"blocked", "error"}:
                continue
            samples = list(item.get("samples", []) or [])
            if any(x.get("status") == "error" for x in samples):
                item["status"] = "partial"
                report["summary"]["categoriesPartial"] += 1
            elif any(x.get("status") == "warning" for x in samples):
                item["status"] = "partial"
                report["summary"]["categoriesPartial"] += 1
            else:
                item["status"] = "ok"
                report["summary"]["categoriesOk"] += 1

        summary = report["summary"]
        if summary["categoriesError"] or summary["categoriesBlocked"] or summary["samplesError"]:
            report["status"] = "issues"
        elif summary["categoriesPartial"] or summary["samplesWarn"]:
            report["status"] = "warnings"
        else:
            report["status"] = "ok"
        return report

    def scan_configuration_prices(self, *, force: bool = True) -> dict[str, Any]:
        if not self.catalog:
            if self.catalog_refreshing:
                raise ValueError("服务器目录正在加载，请等目录状态变为‘已缓存’后再扫描配置价格。")
            self.refresh_catalog()
        if not self.catalog:
            raise ValueError("服务器目录尚未加载成功，无法扫描配置价格。")
        plans = sorted(set(str(x.get("planCode", "")) for x in self.catalog if x.get("planCode")))
        errors = self.refresh_public_pricing(plans, force=force)
        catalog_errors = self.refresh_catalog_option_metadata(plans, force=force)
        return {
            "planCount": len(plans), "cachedPlanCount": len(plans) - len(errors),
            "errors": errors, "catalogOptionErrors": catalog_errors, "previews": self.configuration_price_snapshot(),
            "monthlyPreviews": self.configuration_monthly_price_snapshot(),
            "orderability": self.orderability_snapshot(),
            "source": "ovh-public-cart-api" if not self.demo else "demo",
        }

    def refresh_checkout_estimate(self, target_id: str, duration: str, mode: str) -> dict[str, Any]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        if not target:
            return {"complete": False, "reason": "target_missing", "amount": None, "currency": ""}
        row = next((x for x in self.catalog if str(x.get("id", "")) == target_id), None)
        if row is None:
            row = {
                "id": target_id, "planCode": target.get("planCode", ""),
                "memory": target.get("memory", ""), "storage": target.get("storage", ""),
            }
        estimate = self.estimate_catalog_row_price(row, duration, mode, force_options=True, target=target)
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                t["resolvedOptionPriceAmount"] = None if estimate.get("optionAmount") is None else round(float(estimate.get("optionAmount") or 0), 2)
                t["resolvedCheckoutEstimateAmount"] = None if estimate.get("amount") is None else round(float(estimate.get("amount") or 0), 2)
                t["resolvedCheckoutEstimateCurrency"] = str(estimate.get("currency", "") or "")
                t["resolvedCheckoutEstimateComplete"] = bool(estimate.get("complete"))
                t["resolvedCheckoutEstimateReason"] = str(estimate.get("reason", ""))
                t["resolvedCheckoutEstimateOnly"] = bool(estimate.get("estimateOnly"))
                t["resolvedCheckoutProjectionMonths"] = estimate.get("projectionMonths")
                t["resolvedCheckoutProjectionSource"] = str(estimate.get("projectionSource", "") or "")
                t["resolvedCheckoutProjectionSourceDuration"] = str(estimate.get("projectionSourceDuration", "") or "")
                t["resolvedCheckoutProjectionSourceMode"] = str(estimate.get("projectionSourceMode", "") or "")
                t["resolvedCheckoutOptionEstimateComplete"] = bool(estimate.get("optionEstimateComplete", True))
                t["resolvedCheckoutIncompleteOptionFamilies"] = list(estimate.get("incompleteOptionFamilies", []))
                t["resolvedOptionPriceBreakdown"] = list(estimate.get("options", []))
                atomic_write_json(self.targets_path, self.targets)
        return estimate

    def effective_price_config(self, target: dict[str, Any]) -> tuple[str, str]:
        if target.get("inheritPrice", True):
            defaults = self.settings.get("orderDefaults", {})
            return str(defaults.get("priceDuration", "P1M")), str(defaults.get("priceMode", "default"))
        return str(target.get("priceDuration", "")), str(target.get("priceMode", ""))

    def preflight_price_config(self, target_id: str) -> tuple[bool, str, str]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        if not target:
            return False, "", "target_missing"
        duration, mode = self.effective_price_config(target)
        if not duration or not mode:
            return False, "", "price_config_empty"
        try:
            prices = self.list_prices(target["planCode"], force=True)
        except Exception as e:
            with self.state_lock:
                t = self.targets.get(target_id)
                if t:
                    t["priceValidation"] = "error"
                    t["priceValidationMessage"] = str(e)
                    t["lastOrderResult"] = "price_preflight_error"
                    atomic_write_json(self.targets_path, self.targets)
            return False, "", f"price_preflight_error:{e}"
        match = next((x for x in prices if x["duration"] == duration and x["mode"] == mode), None)
        should_notify_block = False
        block_note = ""
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                old_validation = t.get("priceValidation")
                old_message = t.get("priceValidationMessage")
                t["effectivePriceDuration"] = duration
                t["effectivePriceMode"] = mode
                t["priceValidationAt"] = now_iso()
                if match:
                    t["priceValidation"] = "ok"
                    t["priceValidationMessage"] = f"{match.get('price','')} {match.get('description','')}".strip()
                    t["resolvedPriceText"] = match.get("price", "")
                    t["resolvedPriceAmount"] = float(match.get("amount", 0) or 0)
                    t["resolvedPriceCurrency"] = str(match.get("currency", "") or "").upper()
                    t["resolvedPriceDescription"] = match.get("description", "")
                else:
                    t["priceValidation"] = "blocked"
                    t["priceValidationMessage"] = f"Unsupported price configuration: {duration}/{mode}"
                    t["lastOrderResult"] = "price_config_unsupported"
                    block_note = t["priceValidationMessage"]
                    should_notify_block = old_validation != "blocked" or old_message != block_note
                atomic_write_json(self.targets_path, self.targets)
        if should_notify_block:
            self.log_event("PRICE_BLOCKED", target_id, note=block_note)
        return (True, duration, mode) if match else (False, "", f"unsupported:{duration}/{mode}")

    def preflight_budget(self, target_id: str) -> tuple[bool, dict[str, Any]]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
            policy = dict(self.settings.get("budgetPolicy", {}))
        if not target:
            return False, {"reason": "target_missing"}

        base_amount = max(0.0, float(target.get("resolvedCheckoutEstimateAmount", target.get("resolvedPriceAmount", 0)) or 0))
        currency = str(target.get("resolvedCheckoutEstimateCurrency", target.get("resolvedPriceCurrency", "")) or "").upper()
        estimate_complete = bool(target.get("resolvedCheckoutEstimateComplete", True))
        override = max(0.0, float(target.get("budgetReserveOverride", 0) or 0))
        reserve = compute_budget_reserve(
            base_amount,
            float(policy.get("bufferPercent", 0) or 0),
            float(policy.get("bufferFixed", 0) or 0),
            override,
        )
        enabled = bool(policy.get("enabled"))
        budget_currency = str(policy.get("currency", "EUR") or "EUR").upper()
        summary = self.budget_summary()
        reason = "disabled"

        if base_amount <= 0 or not currency:
            ok = not enabled
            reason = "price_amount_unknown" if enabled else "disabled_price_unknown"
        elif enabled and not estimate_complete and override <= 0:
            ok = False
            reason = "checkout_estimate_incomplete"
        elif enabled and currency != budget_currency:
            ok = False
            reason = f"currency_mismatch:{currency}/{budget_currency}"
        else:
            cap = max(0.0, float(policy.get("perOrderReserveCap", 0) or 0))
            total = max(0.0, float(policy.get("totalLimit", 0) or 0))
            used = float(summary.get("usedReserved", 0) or 0)
            if enabled and cap > 0 and reserve > cap + 1e-9:
                ok = False
                reason = f"per_order_cap:{reserve:.2f}>{cap:.2f}"
            elif enabled and total > 0 and used + reserve > total + 1e-9:
                ok = False
                reason = f"total_budget:{used:.2f}+{reserve:.2f}>{total:.2f}"
            else:
                ok = True
                reason = "ok" if enabled else "disabled"

        info = {
            "ok": ok,
            "reason": reason,
            "baseAmount": round(base_amount, 2),
            "currency": currency or budget_currency,
            "reservedAmount": round(reserve, 2),
            "budgetEnabled": enabled,
            "usedReserved": summary.get("usedReserved", 0),
            "remaining": summary.get("remaining"),
            "estimateComplete": estimate_complete,
            "planAmount": round(float(target.get("resolvedPriceAmount", 0) or 0), 2),
            "optionAmount": round(float(target.get("resolvedOptionPriceAmount", 0) or 0), 2),
        }
        should_notify_block = False
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                old_budget_validation = t.get("budgetValidation")
                old_budget_reason = t.get("budgetValidationReason")
                t["budgetValidation"] = "ok" if ok else "blocked"
                t["budgetValidationReason"] = reason
                t["budgetBaseAmount"] = info["baseAmount"]
                t["budgetReserveAmount"] = info["reservedAmount"]
                t["budgetCurrency"] = info["currency"]
                t["budgetValidationAt"] = now_iso()
                if not ok:
                    t["lastOrderResult"] = "budget_blocked:" + reason
                    should_notify_block = old_budget_validation != "blocked" or old_budget_reason != reason
                atomic_write_json(self.targets_path, self.targets)
        if should_notify_block:
            self.log_event("BUDGET_BLOCKED", target_id, note=reason)
        return ok, info

    def _write_active_order_marker(self, target_id: str, text: str, context: str) -> bool:
        """Persist the pre-checkout hard stop, or fail closed without REVIEW.

        This write happens before any cart/checkout/payment side effect. Failure is
        therefore a deterministic local precondition failure, not a financially
        ambiguous order result.
        """
        try:
            durable_write_text(self._active_order_path(target_id), text)
            return True
        except Exception as e:
            detail = f"{context}: {type(e).__name__}: {e}"[:1600]
            if _storage_capacity_error(e):
                self._mark_storage_fault(e, context)
            with self.state_lock:
                t = self.targets.get(target_id)
                if t:
                    t["autoOrder"] = False
                    t["lastOrderResult"] = "active_marker_write_failed"
                    t["lastError"] = detail
                    try:
                        atomic_write_json(self.targets_path, self.targets)
                    except Exception as persist_error:
                        if _storage_capacity_error(persist_error):
                            self._mark_storage_fault(persist_error, f"{context} target persistence")
                        else:
                            self.log_error(
                                f"{context} target persistence failed: {type(persist_error).__name__}: {persist_error}"
                            )
            self.log_error(detail)
            return False

    @staticmethod
    def _read_safety_fields(path: Path) -> dict[str, str]:
        fields: dict[str, str] = {}
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    fields[key.strip()] = value.strip()
        except OSError:
            pass
        return fields

    def _active_attempt_has_success_receipt(self, target_id: str, receipts: list[Path]) -> bool:
        active = self._active_order_path(target_id)
        if not active.exists():
            return False
        active_fields = self._read_safety_fields(active)
        started_raw = str(active_fields.get("Started", "") or "")
        try:
            started = datetime.fromisoformat(started_raw)
        except Exception:
            return False
        for receipt in receipts:
            fields = self._read_safety_fields(receipt)
            try:
                when = datetime.fromisoformat(str(fields.get("Time", "") or ""))
            except Exception:
                continue
            if when >= started:
                return True
        return False

    def _manual_review_success_receipt(self, target_id: str) -> Path:
        """Persist operator-confirmed success for an ambiguous attempt.

        This path exists for the narrow but important case where checkout/payment
        succeeded but the normal success receipt could not be persisted.  The
        active marker contains the preflight budget reserve and checkout policy,
        which are sufficient to close quantity/budget accounting conservatively.
        """
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
        if not t:
            raise KeyError(target_id)

        active_fields = self._read_safety_fields(self._active_order_path(target_id))
        reserve_raw = str(active_fields.get("BudgetReserve", "") or "").strip()
        reserve_match = re.match(r"^([-+]?\d+(?:\.\d+)?)\s*(\S*)$", reserve_raw)
        if reserve_match:
            reserved_amount = max(0.0, float(reserve_match.group(1)))
            currency = str(reserve_match.group(2) or "").upper()
        else:
            reserved_amount = max(0.0, float(t.get("budgetReserveAmount", 0) or 0))
            currency = str(t.get("budgetCurrency", "") or "").upper()

        if not currency:
            currency = str(
                t.get("resolvedCheckoutEstimateCurrency")
                or t.get("resolvedPriceCurrency")
                or self.settings.get("budgetPolicy", {}).get("currency")
                or "EUR"
            ).upper()

        price_raw = str(active_fields.get("Price", "") or "")
        price_duration, _, price_mode = price_raw.partition("/")
        if not price_duration:
            price_duration = str(t.get("effectivePriceDuration") or t.get("priceDuration") or self.settings.get("orderDefaults", {}).get("priceDuration") or "")
        if not price_mode:
            price_mode = str(t.get("effectivePriceMode") or t.get("priceMode") or self.settings.get("orderDefaults", {}).get("priceMode") or "")

        base_amount = max(0.0, float(
            t.get("resolvedCheckoutEstimateAmount")
            or t.get("resolvedPriceAmount")
            or t.get("price")
            or 0
        ))
        datacenter = str(active_fields.get("Datacenter", "") or t.get("eligibleDatacenter", "") or "")
        family = str(t.get("productFamily") or "eco")
        receipts = self._receipt_glob(target_id)
        next_n = max(int(t.get("completedQty", 0) or 0), len(receipts)) + 1
        receipt = self.data / "receipts" / (
            f"{self._target_hash(target_id)}-success-{next_n:03d}.txt"
        )
        stamp = now_iso()
        durable_write_text(
            receipt,
            "SUCCESS\n"
            f"Time={stamp}\n"
            f"Product={family}\n"
            f"Target={target_id}\n"
            f"Datacenter={datacenter}\n"
            f"PriceDuration={price_duration}\n"
            f"PriceMode={price_mode}\n"
            f"BasePrice={base_amount:.2f}\n"
            f"Currency={currency}\n"
            f"BudgetReserve={reserved_amount:.2f}\n"
            "Confirmation=operator-confirmed after REVIEW\n"
            "ManualReviewResolution=order_confirmed\n",
        )
        # Transactional ledger append: if this fails, the active/REVIEW markers
        # still exist and clear_review propagates the error.
        self._append_budget_entry(
            receipt.name, target_id, base_amount, reserved_amount, currency,
            price_duration, price_mode,
        )
        return receipt

    def clear_review(self, target_id: str, resolution: str = "") -> dict[str, Any]:
        """Resolve an ambiguous order explicitly and only then remove hard stops.

        resolution=no_order:
            operator verified that the ambiguous attempt did not create a paid order.
        resolution=order_confirmed:
            operator verified that it did. If no durable receipt covers the active
            attempt, synthesize one from the active marker before clearing REVIEW.
        """
        resolution = str(resolution or "").strip().lower()
        if resolution not in {"no_order", "order_confirmed"}:
            raise ValueError(
                "REVIEW resolution is required: use 'no_order' after verifying no "
                "order was created, or 'order_confirmed' after verifying the order exists."
            )

        with self.state_lock:
            t0 = dict(self.targets.get(target_id) or {})
        if not t0:
            raise KeyError(target_id)

        completed_before = int(t0.get("completedQty", 0) or 0)

        valid_before, malformed_before = self._partition_success_receipts(target_id)
        if malformed_before:
            if len(malformed_before) != 1:
                raise RuntimeError(
                    "Cannot resolve REVIEW automatically: multiple malformed success "
                    "receipts require manual forensic reconciliation."
                )
            malformed_path, _ = malformed_before[0]
            if resolution == "order_confirmed" and not self._active_order_path(target_id).exists():
                raise RuntimeError(
                    "Cannot reconstruct a malformed confirmed-order receipt without "
                    "the surviving active-order marker."
                )
            # An older Commander may already have accepted a confirmation-truncated
            # receipt into budget-ledger.json. Remove that stale accounting record
            # transactionally before quarantining the evidence. REVIEW/active stay
            # in place if this persistence step fails.
            self._remove_budget_entries_for_receipts({malformed_path.name})
            self._quarantine_malformed_receipt(malformed_path, resolution)

        # First recover every already-durable receipt into the budget ledger.
        # Transactional reconciliation leaves RAM unchanged if disk persistence fails.
        self._reconcile_budget_ledger()
        receipts = self._valid_success_receipts(target_id)

        if resolution == "order_confirmed":
            has_unaccounted_receipt = len(receipts) > completed_before
            has_current_receipt = self._active_attempt_has_success_receipt(target_id, receipts)
            if malformed_before or (not has_unaccounted_receipt and not has_current_receipt):
                self._manual_review_success_receipt(target_id)
                receipts = self._valid_success_receipts(target_id)

        # No REVIEW may be cleared while durable success evidence is absent from
        # the durable financial ledger.
        self._reconcile_budget_ledger()
        ledger_receipts = {
            str(x.get("receipt", "")) for x in self.budget_ledger
            if isinstance(x, dict)
        }
        missing_ledger = [receipt.name for receipt in receipts if receipt.name not in ledger_receipts]
        if missing_ledger:
            raise RuntimeError(
                "Cannot clear REVIEW: durable success receipt(s) are not represented "
                "in the budget ledger: " + ", ".join(missing_ledger)
            )

        receipt_count = len(receipts)
        with self.state_lock:
            t = self.targets.get(target_id)
            if not t:
                raise KeyError(target_id)
            if malformed_before:
                # Explicit human resolution closes the migration ambiguity. Older
                # versions may already have counted a truncated success filename
                # into completedQty, so reconcile this target back to the set of
                # receipts that remain valid after quarantine/reconstruction.
                completed = receipt_count
            else:
                completed = max(int(t.get("completedQty", 0) or 0), receipt_count)
            desired = max(1, int(t.get("desiredQty", 1) or 1))
            t["completedQty"] = completed
            t["review"] = False
            t["reviewReason"] = ""
            t["reviewResolution"] = resolution
            t["reviewResolvedAt"] = now_iso()
            if completed >= desired:
                t["autoOrder"] = False
                t["lastOrderResult"] = "quota_reached"
            elif resolution == "order_confirmed":
                # A confirmed order was accounted, but the target still wants more.
                # Keep auto-order off; the operator must explicitly re-arm after
                # reviewing the new quantity/budget state.
                t["autoOrder"] = False
                t["lastOrderResult"] = "review_resolved_order_confirmed"
            else:
                t["lastOrderResult"] = "review_resolved_no_order"
            # Persist reconciled quota/resolution before removing safety markers.
            atomic_write_json(self.targets_path, self.targets)

        # Marker removal comes last. A crash between these unlinks remains
        # fail-closed because whichever marker survives blocks/recreates REVIEW.
        self._review_lock_path(target_id).unlink(missing_ok=True)
        self._active_order_path(target_id).unlink(missing_ok=True)
        self.invalidate_snapshot()
        return dict(self.targets[target_id])

    # ---------- polling / strategy ----------


    def _scan_known_datacenters(self) -> list[str]:
        values: list[str] = list(KNOWN_DCS)
        # Catalog objects are replaced wholesale during refresh.  Reading the
        # current references here is safe and, importantly, happens outside the
        # high-frequency state_lock path.
        for row in self.catalog:
            if not isinstance(row, dict):
                continue
            values.extend(str(x).lower() for x in (row.get("datacenters", []) or []) if str(x).strip())
        for rows in self.product_catalogs.values():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                values.extend(str(x).lower() for x in (row.get("datacenters", []) or []) if str(x).strip())
                for rule in row.get("datacenterRules", []) or []:
                    if isinstance(rule, dict) and rule.get("code"):
                        values.append(str(rule.get("code")).lower())
                for av in row.get("availability", []) or []:
                    if isinstance(av, dict) and (av.get("code") or av.get("datacenter")):
                        values.append(str(av.get("code") or av.get("datacenter")).lower())
        return sorted(set(x for x in values if x))

    def _refresh_known_datacenters_cache(self) -> None:
        self._known_datacenters_cache = self._scan_known_datacenters()

    def known_datacenters(self) -> list[str]:
        # Preserve the public method's historical live-scan semantics for
        # diagnostics/tests and low-frequency callers.  light_snapshot bypasses
        # this method and reads the refresh-time cache directly.
        return self._scan_known_datacenters()

    def choose_datacenter(self, available: list[str]) -> tuple[str, str]:
        av = [x.lower() for x in available]
        st = self.settings.get("dcStrategy", {})
        mode = st.get("mode", "any")
        selected = [x.lower() for x in st.get("selected", [])]
        priority = [x.lower() for x in st.get("priority", KNOWN_DCS)]
        fallback = st.get("fallback", "wait")
        fixed = str(st.get("fixed", "")).lower()

        def ordered(candidates: list[str]) -> list[str]:
            out = [x for x in priority if x in candidates]
            out.extend(x for x in candidates if x not in out)
            return out

        if not av:
            return "", "sold_out"
        if mode == "any":
            return ordered(av)[0], "any"
        if mode == "fixed":
            return (fixed, "fixed") if fixed in av else ("", f"waiting_{fixed}")
        if mode == "exclude":
            candidates = [x for x in av if x not in selected]
            return (ordered(candidates)[0], "exclude") if candidates else ("", "excluded_only")
        if mode in ("whitelist", "priority"):
            preferred = [x for x in ordered(selected) if x in av]
            if preferred:
                return preferred[0], "preferred"
            if fallback == "any":
                return ordered(av)[0], "fallback"
            return "", "preferred_unavailable"
        return "", "no_strategy_match"



    def _eco_current_config(self, target: dict[str, Any]) -> dict[str, Any] | None:
        plan = str(target.get("planCode", ""))
        raw = self._ovh_public_json(
            "GET", "/dedicated/server/datacenter/availabilities",
            query={"planCode": plan},
        )
        return find_eco_availability_config(
            raw,
            plan_code=plan,
            memory=str(target.get("memory", "")),
            storage=str(target.get("storage", "")),
        )

    def _baremetal_current_config(self, target: dict[str, Any]) -> dict[str, Any] | None:
        plan = str(target.get("planCode", ""))
        try:
            raw = self._ovh_public_json(
                "GET", "/dedicated/server/datacenter/availabilities",
                query={"planCode": plan},
            )
            configs = normalize_baremetal_availability(raw, plan_code=plan)
        except Exception:
            raise
        target_fqn = str(target.get("fqn", ""))
        target_memory = str(target.get("memory", ""))
        target_storage = str(target.get("storage", ""))
        target_system = str(target.get("systemStorage", ""))
        for cfg in configs:
            cfg_id = f"baremetalServers|{cfg.get('fqn','')}"
            if target_fqn and cfg_id == target_fqn:
                return cfg
            if (
                str(cfg.get("memory", "")) == target_memory
                and str(cfg.get("storage", "")) == target_storage
                and str(cfg.get("systemStorage", "")) == target_system
            ):
                return cfg
        return None

    def _poll_baremetal_target(self, target_id: str, target: dict[str, Any]) -> None:
        try:
            cfg = self._baremetal_current_config(target)
        except Exception as e:
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastState"] = "error"
                    tt["lastCheckAt"] = now_iso()
                    tt["lastError"] = str(e)
                    atomic_write_json(self.targets_path, self.targets)
            self.log_event("POLL_ERROR", target_id, note=str(e)[:600])
            return
        available_dcs = list((cfg or {}).get("orderableDatacenters", []) or [])
        in_stock = list((cfg or {}).get("inStockDatacenters", []) or [])
        allow_delayed = bool(target.get("allowDelayedAvailability", False))
        eligible_dcs = available_dcs if allow_delayed else in_stock
        state = "available" if available_dcs else "unavailable"
        chosen_dc, reason = self.choose_datacenter(eligible_dcs)
        if available_dcs and not eligible_dcs and not allow_delayed:
            reason = "delayed_only_blocked"
        with self.state_lock:
            tt = self.targets.get(target_id)
            if not tt:
                return
            old_state = tt.get("lastState")
            old_dcs = list(tt.get("lastDatacenters", []))
            tt["lastState"] = state
            tt["lastDatacenters"] = available_dcs
            tt["baremetalInStockDatacenters"] = in_stock
            tt["baremetalEligibleDatacenters"] = eligible_dcs
            tt["baremetalAvailability"] = list((cfg or {}).get("datacenters", []) or [])
            tt["eligibleDatacenter"] = chosen_dc
            tt["dcDecision"] = reason
            tt["lastCheckAt"] = now_iso()
            tt["lastError"] = ""
            atomic_write_json(self.targets_path, self.targets)
        if old_state != state:
            self.log_event("AVAILABLE" if state == "available" else "SOLD_OUT", target_id, ",".join(available_dcs))
        elif old_dcs != available_dcs:
            self.log_event("DC_CHANGE", target_id, ",".join(available_dcs), note=f"from={','.join(old_dcs)}")
        if state == "available" and chosen_dc:
            self._maybe_order_baremetal(target_id, chosen_dc)

    def _preflight_baremetal_price_config(self, target_id: str) -> tuple[bool, str, str]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        if not target:
            return False, "", "target_missing"
        row = self._find_baremetal_catalog_row(target_id)
        if row is None:
            row = {
                "id": target_id, "planCode": target.get("planCode", ""),
                "memory": target.get("memory", ""), "storage": target.get("storage", ""),
                "systemStorage": target.get("systemStorage", ""),
            }
        duration, mode = self.effective_price_config(target)
        try:
            estimate = self._estimate_baremetal_checkout(row, duration, mode, force=True)
        except Exception as e:
            return False, "", f"price_preflight_error:{e}"
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                t["effectivePriceDuration"] = duration
                t["effectivePriceMode"] = mode
                t["priceValidationAt"] = now_iso()
                if estimate.get("complete"):
                    t["priceValidation"] = "ok"
                    t["resolvedPriceAmount"] = float(estimate.get("baseAmount", 0) or 0)
                    t["resolvedPriceCurrency"] = str(estimate.get("currency", "") or "").upper()
                    t["resolvedCheckoutEstimateAmount"] = float(estimate.get("amount", 0) or 0)
                    t["resolvedCheckoutEstimateCurrency"] = str(estimate.get("currency", "") or "")
                    t["resolvedCheckoutEstimateComplete"] = True
                    t["resolvedCheckoutEstimateReason"] = "ok"
                    t["resolvedOptionPriceAmount"] = float(estimate.get("optionAmount", 0) or 0)
                    t["resolvedOptionPriceBreakdown"] = list(estimate.get("options", []))
                    t["resolvedBaremetalOptions"] = list(estimate.get("options", []))
                else:
                    t["priceValidation"] = "blocked"
                    t["priceValidationMessage"] = str(estimate.get("reason", "incomplete"))
                    t["lastOrderResult"] = "price_config_unsupported"
                atomic_write_json(self.targets_path, self.targets)
        return (True, duration, mode) if estimate.get("complete") else (False, "", str(estimate.get("reason", "incomplete")))

    def _maybe_order_baremetal(self, target_id: str, datacenter: str) -> None:
        if not self.storage_writable:
            return
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
            armed = bool(self.settings.get("autoOrderArmed"))
            price_cap = float(self.settings.get("orderDefaults", {}).get("catalogMonthlyPriceCap", 0) or 0)
        if not armed or not t.get("autoOrder") or t.get("review"):
            return
        if not str(t.get("dedicatedOs", "")).strip():
            return
        if int(t.get("completedQty", 0) or 0) >= int(t.get("desiredQty", 1) or 1):
            return
        if not self.order_lock.acquire(blocking=False):
            return
        guard = None
        try:
            try:
                guard = ExclusiveFileLock(self.data / "order-active.guard", nonblocking=True)
                guard.__enter__()
            except OSError:
                return
            allowed, t = self._sync_persistent_order_state(target_id)
            if not allowed:
                return
            row = self._find_baremetal_catalog_row(target_id)
            if row is None:
                return

            if price_cap > 0:
                monthly = self._estimate_baremetal_checkout(row, "P1M", "default", force=True)
                if not monthly.get("complete") or monthly.get("amount") is None:
                    return
                if float(monthly.get("amount") or 0) > price_cap:
                    self.notify_event(
                        "PRICE_BLOCKED", target_id=target_id,
                        note=f"Bare Metal monthly price {float(monthly.get('amount') or 0):.2f} exceeds cap {price_cap:.2f}",
                    )
                    return

            ok, missing = self.auth_ready()
            if not ok:
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["lastOrderResult"] = "credentials_missing:" + ",".join(missing)
                        atomic_write_json(self.targets_path, self.targets)
                return

            price_ok, duration, mode = self._preflight_baremetal_price_config(target_id)
            if not price_ok:
                return
            budget_ok, budget_info = self.preflight_budget(target_id)
            if not budget_ok:
                return
            with self.state_lock:
                current = dict(self.targets.get(target_id) or {})
                policy = dict(self.settings.get("budgetPolicy", {}) or {})
                auto_pay = bool(current.get("autoPay", self.settings.get("orderDefaults", {}).get("autoPay", True)))
            if not auto_pay:
                return
            if bool(policy.get("requireFiniteForAutoPay", True)):
                if not bool(policy.get("enabled")) or float(policy.get("totalLimit", 0) or 0) <= 0:
                    return
            self._perform_single_baremetal_order(target_id, datacenter, duration, mode, budget_info)
        except Exception:
            reason = f"Unexpected Bare Metal checkout exception:\n{traceback.format_exc()}"
            try:
                self._enter_review(target_id, reason)
            except Exception:
                self.log_error(reason)
            raise
        finally:
            if guard is not None:
                try:
                    guard.__exit__(None, None, None)
                except Exception:
                    self.log_error(f"Bare Metal order guard release {target_id}: {traceback.format_exc()}")
            self.order_lock.release()

    def _poll_vps_target(self, target_id: str, target: dict[str, Any]) -> None:
        plan = str(target.get("planCode", ""))
        os_name = str(target.get("vpsOs", ""))
        try:
            rules = self._vps_datacenter_rules(plan, os_name)
            rows = list(rules.get("datacenters", []) or [])
            available_dcs = list(rules.get("availableDatacenters", []) or [])
        except Exception as e:
            error_text = str(e)
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastState"] = "error"
                    tt["lastCheckAt"] = now_iso()
                    tt["lastError"] = error_text
                    atomic_write_json(self.targets_path, self.targets)
            self.log_event("POLL_ERROR", target_id, note=error_text[:600])
            return

        state = "available" if available_dcs else "unavailable"
        chosen_dc, reason = self.choose_datacenter(available_dcs)
        with self.state_lock:
            tt = self.targets.get(target_id)
            if not tt:
                return
            old_state = tt.get("lastState")
            old_dcs = list(tt.get("lastDatacenters", []))
            tt["lastState"] = state
            tt["lastDatacenters"] = available_dcs
            tt["vpsDatacenterRules"] = rows
            tt["eligibleDatacenter"] = chosen_dc
            tt["dcDecision"] = reason
            tt["lastCheckAt"] = now_iso()
            tt["lastError"] = ""
            atomic_write_json(self.targets_path, self.targets)
        if old_state != state:
            self.log_event("AVAILABLE" if state == "available" else "SOLD_OUT", target_id, ",".join(available_dcs))
        elif old_dcs != available_dcs:
            self.log_event("DC_CHANGE", target_id, ",".join(available_dcs), note=f"from={','.join(old_dcs)}")
        if state == "available" and chosen_dc:
            self._maybe_order_vps(target_id, chosen_dc)

    def _vps_raw_datacenter_value(self, target: dict[str, Any], chosen: str) -> str:
        want = str(chosen or "").lower()
        for row in target.get("vpsDatacenterRules", []) or []:
            if str(row.get("code", "")).lower() == want:
                return str(row.get("rawCode") or row.get("code") or chosen)
        return str(chosen)

    def _preflight_vps_price_config(self, target_id: str) -> tuple[bool, str, str]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        if not target:
            return False, "", "target_missing"
        duration, mode = self.effective_price_config(target)
        try:
            prices = self.list_product_prices("vps", str(target.get("planCode", "")), force=True)
        except Exception as e:
            return False, "", f"price_preflight_error:{e}"
        match = next((x for x in prices if x.get("duration") == duration and x.get("mode") == mode), None)
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                t["effectivePriceDuration"] = duration
                t["effectivePriceMode"] = mode
                t["priceValidationAt"] = now_iso()
                if match:
                    t["priceValidation"] = "ok"
                    t["resolvedPriceText"] = str(match.get("price", ""))
                    t["resolvedPriceAmount"] = float(match.get("amount", 0) or 0)
                    t["resolvedPriceCurrency"] = str(match.get("currency", "") or "").upper()
                else:
                    t["priceValidation"] = "blocked"
                    t["priceValidationMessage"] = f"Unsupported VPS price configuration: {duration}/{mode}"
                    t["lastOrderResult"] = "price_config_unsupported"
                atomic_write_json(self.targets_path, self.targets)
        return (True, duration, mode) if match else (False, "", f"unsupported:{duration}/{mode}")

    def _refresh_vps_checkout_estimate(self, target_id: str, duration: str, mode: str) -> dict[str, Any]:
        with self.state_lock:
            target = dict(self.targets.get(target_id) or {})
        if not target:
            return {"complete": False, "reason": "target_missing", "amount": None, "currency": ""}
        estimate = self.estimate_product_checkout("vps", str(target.get("planCode", "")), duration, mode, force=True)
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                t["resolvedOptionPriceAmount"] = None if estimate.get("optionAmount") is None else round(float(estimate.get("optionAmount") or 0), 2)
                t["resolvedCheckoutEstimateAmount"] = None if estimate.get("amount") is None else round(float(estimate.get("amount") or 0), 2)
                t["resolvedCheckoutEstimateCurrency"] = str(estimate.get("currency", "") or "")
                t["resolvedCheckoutEstimateComplete"] = bool(estimate.get("complete"))
                t["resolvedCheckoutEstimateReason"] = str(estimate.get("reason", ""))
                t["resolvedOptionPriceBreakdown"] = list(estimate.get("options", []))
                t["resolvedVpsOptions"] = list(estimate.get("options", []))
                atomic_write_json(self.targets_path, self.targets)
        return estimate

    def _maybe_order_vps(self, target_id: str, datacenter: str) -> None:
        if not self.storage_writable:
            return
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
            armed = bool(self.settings.get("autoOrderArmed"))
            price_cap = float(self.settings.get("orderDefaults", {}).get("catalogMonthlyPriceCap", 0) or 0)
        if not armed or not t.get("autoOrder") or t.get("review"):
            return
        if not str(t.get("vpsOs", "")).strip():
            return
        if int(t.get("completedQty", 0) or 0) >= int(t.get("desiredQty", 1) or 1):
            return
        if not self.order_lock.acquire(blocking=False):
            return
        guard = None
        try:
            try:
                guard = ExclusiveFileLock(self.data / "order-active.guard", nonblocking=True)
                guard.__enter__()
            except OSError:
                return
            allowed, t = self._sync_persistent_order_state(target_id)
            if not allowed:
                return

            if price_cap > 0:
                monthly = self.estimate_product_checkout("vps", str(t.get("planCode", "")), "P1M", "default", force=True)
                if not monthly.get("complete") or monthly.get("amount") is None:
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["lastOrderResult"] = "monthly_price_unknown"
                            atomic_write_json(self.targets_path, self.targets)
                    return
                if float(monthly.get("amount") or 0) > price_cap:
                    note = f"VPS monthly price {float(monthly.get('amount') or 0):.2f} exceeds cap {price_cap:.2f}"
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["lastOrderResult"] = "monthly_price_cap"
                            atomic_write_json(self.targets_path, self.targets)
                    self.notify_event("PRICE_BLOCKED", target_id=target_id, note=note)
                    return

            ok, missing = self.auth_ready()
            if not ok:
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["lastOrderResult"] = "credentials_missing:" + ",".join(missing)
                        atomic_write_json(self.targets_path, self.targets)
                return

            price_ok, duration, mode = self._preflight_vps_price_config(target_id)
            if not price_ok:
                return
            estimate = self._refresh_vps_checkout_estimate(target_id, duration, mode)
            if not estimate.get("complete"):
                return
            budget_ok, budget_info = self.preflight_budget(target_id)
            if not budget_ok:
                return
            with self.state_lock:
                current = dict(self.targets.get(target_id) or {})
                policy = dict(self.settings.get("budgetPolicy", {}) or {})
                auto_pay = bool(current.get("autoPay", self.settings.get("orderDefaults", {}).get("autoPay", True)))
            if not auto_pay:
                note = "VPS unattended ordering currently requires AutoPay so checkout and payment are one fail-closed transaction chain"
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["lastOrderResult"] = "vps_autopay_required"
                        atomic_write_json(self.targets_path, self.targets)
                self.notify_event("PRICE_BLOCKED", target_id=target_id, note=note)
                return
            if bool(policy.get("requireFiniteForAutoPay", True)):
                if not bool(policy.get("enabled")) or float(policy.get("totalLimit", 0) or 0) <= 0:
                    return
            self._perform_single_vps_order(target_id, datacenter, duration, mode, budget_info)
        except Exception:
            reason = f"Unexpected VPS checkout exception:\n{traceback.format_exc()}"
            try:
                self._enter_review(target_id, reason)
            except Exception:
                self.log_error(reason)
            raise
        finally:
            if guard is not None:
                try:
                    guard.__exit__(None, None, None)
                except Exception:
                    self.log_error(f"VPS order guard release {target_id}: {traceback.format_exc()}")
            self.order_lock.release()

    def poll_target(self, target_id: str) -> None:
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
        if not t or not t.get("watch"):
            return
        product_family = str(t.get("productFamily") or "eco")
        if product_family == "vps":
            self._poll_vps_target(target_id, t)
            return
        if product_family == "baremetalServers":
            self._poll_baremetal_target(target_id, t)
            return
        try:
            cfg = self._eco_current_config(t)
        except Exception as e:
            error_text = str(e)
            should_notify_error = False
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    should_notify_error = tt.get("lastState") != "error" or tt.get("lastError") != error_text
                    tt["lastState"] = "error"
                    tt["lastCheckAt"] = now_iso()
                    tt["lastError"] = error_text
                    tt["rawAvailabilityClass"] = "error"
                    atomic_write_json(self.targets_path, self.targets)
            self.log_error(f"raw availability poll {target_id}: {error_text}")
            if should_notify_error:
                self.log_event("POLL_ERROR", target_id, note=error_text[:600])
            return

        raw_dcs = list((cfg or {}).get("datacenters", []) or [])
        raw_stock_dcs = list((cfg or {}).get("inStockDatacenters", []) or [])
        raw_orderable_dcs = list((cfg or {}).get("orderableDatacenters", []) or [])
        raw_class = classify_availability_config(cfg)

        row = next((x for x in self.catalog if str(x.get("id", "")) == target_id), None)
        catalog_present = row is not None
        if row is not None:
            ord_state = self.catalog_row_orderability(row)
            # A real 1H stock event is worth one forced metadata refresh if the
            # cart/configuration classification is only unknown because caches
            # are cold.  Do not poll these expensive endpoints when there is no
            # immediate stock.
            if raw_stock_dcs and ord_state.get("status") == "unknown":
                try:
                    self.public_pricing(str(t.get("planCode", "")), force=True)
                    self.catalog_option_metadata(str(t.get("planCode", "")), force=True)
                    ord_state = self.catalog_row_orderability(row)
                except Exception:
                    pass
        else:
            ord_state = {
                "status": "catalog_missing", "orderable": False,
                "reason": "exact_target_not_in_current_catalog",
            }

        orderable = ord_state.get("status") == "orderable"
        effective_dcs = list(raw_stock_dcs) if catalog_present and orderable else []
        state = "available" if effective_dcs else "unavailable"
        chosen_dc, reason = self.choose_datacenter(effective_dcs)
        if not catalog_present:
            reason = "catalog_missing"
        elif ord_state.get("status") == "availability_only":
            reason = "availability_only"
        elif ord_state.get("status") == "unknown" and raw_stock_dcs:
            reason = "orderability_unknown"
        elif raw_class == "unknown":
            reason = "raw_unknown"
        elif raw_class == "coming_soon":
            reason = "coming_soon"
        elif raw_class == "delayed":
            reason = "delayed_only"

        with self.state_lock:
            tt = self.targets.get(target_id)
            if not tt:
                return
            old_state = tt.get("lastState")
            old_dcs = list(tt.get("lastDatacenters", []))
            tt["lastState"] = state
            tt["lastDatacenters"] = effective_dcs
            tt["rawAvailability"] = raw_dcs
            tt["rawStockDatacenters"] = raw_stock_dcs
            tt["rawOrderableDatacenters"] = raw_orderable_dcs
            tt["rawAvailabilityClass"] = raw_class
            tt["availabilitySemanticsVersion"] = 2
            tt["catalogPresent"] = catalog_present
            if catalog_present:
                tt["catalogMissingAt"] = ""
            else:
                tt["catalogMissingAt"] = tt.get("catalogMissingAt") or now_iso()
            tt["orderabilityValidation"] = str(ord_state.get("status", "unknown"))
            tt["orderabilityValidationReason"] = str(ord_state.get("reason", ""))
            tt["eligibleDatacenter"] = chosen_dc
            tt["dcDecision"] = reason
            tt["lastCheckAt"] = now_iso()
            tt["lastError"] = ""
            if not tt.get("review"):
                if not catalog_present:
                    tt["lastOrderResult"] = "catalog_missing"
                elif ord_state.get("status") == "availability_only":
                    tt["lastOrderResult"] = "availability_only"
            atomic_write_json(self.targets_path, self.targets)

        # Stock history now records only effective, immediately orderable stock.
        # Raw unknown/comingSoon/delayed changes remain diagnostic fields and do
        # not create fake restock windows or DC_CHANGE events.
        if old_state != state:
            self.log_event("AVAILABLE" if state == "available" else "SOLD_OUT", target_id, ",".join(effective_dcs))
        elif old_dcs != effective_dcs:
            self.log_event("DC_CHANGE", target_id, ",".join(effective_dcs), note=f"from={','.join(old_dcs)}")

        if state == "available" and chosen_dc:
            self.maybe_order(target_id, chosen_dc)

    def auth_ready(self) -> tuple[bool, list[str]]:
        missing = [x for x in ("OVH_APP_KEY", "OVH_APP_SECRET", "OVH_CONSUMER_KEY") if not os.environ.get(x)]
        return (not missing, missing)

    def _sync_persistent_order_state(self, target_id: str) -> tuple[bool, dict[str, Any]]:
        """Final fail-closed gate immediately before a checkout attempt.

        Receipts are the durable success source of truth. A surviving active marker
        means the previous attempt is ambiguous and must never be retried
        automatically in the same process or after restart.
        """
        review_path = self._review_lock_path(target_id)
        active_path = self._active_order_path(target_id)

        if review_path.exists():
            reason = "Persistent REVIEW lock exists."
            try:
                reason = review_path.read_text(encoding="utf-8", errors="replace")[:4000]
            except Exception:
                pass
            with self.state_lock:
                t = self.targets.get(target_id)
                if t:
                    t["review"] = True
                    t["reviewReason"] = reason
                    t["lastOrderResult"] = "review"
                    atomic_write_json(self.targets_path, self.targets)
            return False, dict(self.targets.get(target_id) or {})

        if active_path.exists():
            reason = (
                "A persistent active-order marker exists before a new checkout. "
                "The previous attempt may already have created/paid an order; "
                "automatic retry is blocked until REVIEW is cleared manually."
            )
            try:
                self._enter_review(target_id, reason)
            except Exception:
                # Even if the REVIEW marker cannot be persisted (e.g. disk full),
                # the active marker itself remains and is a hard stop on every poll.
                self.log_error(f"failed to persist REVIEW for active marker {target_id}: {traceback.format_exc()}")
                with self.state_lock:
                    t = self.targets.get(target_id)
                    if t:
                        t["review"] = True
                        t["reviewReason"] = reason
                        t["lastOrderResult"] = "review"
            return False, dict(self.targets.get(target_id) or {})

        receipts, malformed_receipts = self._partition_success_receipts(target_id)
        if malformed_receipts:
            reason = (
                "Malformed historical success receipt requires manual REVIEW: "
                + ", ".join(f"{p.name} ({err})" for p, err in malformed_receipts)
            )
            try:
                self._enter_review(target_id, reason)
            except Exception:
                self.log_error(f"failed to persist malformed-receipt REVIEW {target_id}: {traceback.format_exc()}")
                with self.state_lock:
                    t = self.targets.get(target_id)
                    if t:
                        t["review"] = True
                        t["reviewReason"] = reason
                        t["lastOrderResult"] = "review"
                        t["autoOrder"] = False
                        self.settings["autoOrderArmed"] = False
            return False, dict(self.targets.get(target_id) or {})

        with self.state_lock:
            t = self.targets.get(target_id)
            if not t:
                return False, {}
            old_completed = int(t.get("completedQty", 0) or 0)
            completed = max(old_completed, len(receipts))
            desired = max(1, int(t.get("desiredQty", 1) or 1))
            changed = completed != old_completed
            t["completedQty"] = completed
            if completed >= desired:
                # Terminal target state: do not leave a checked auto-order box as
                # the only thing preventing another purchase after a later bug.
                if t.get("autoOrder"):
                    t["autoOrder"] = False
                    changed = True
                t["lastOrderResult"] = "quota_reached"
            if changed:
                atomic_write_json(self.targets_path, self.targets)
            armed = bool(self.settings.get("autoOrderArmed"))
            allowed = armed and bool(t.get("autoOrder")) and not bool(t.get("review")) and completed < desired
            return allowed, dict(t)

    def maybe_order(self, target_id: str, datacenter: str) -> None:
        if not self.storage_writable:
            return
        with self.state_lock:
            t = dict(self.targets.get(target_id) or {})
            armed = bool(self.settings.get("autoOrderArmed"))
            price_cap = float(self.settings.get("orderDefaults", {}).get("catalogMonthlyPriceCap", 0) or 0)
        if not armed or not t.get("autoOrder") or t.get("review"):
            return

        if not self._target_configuration_preflight_current(t):
            # Targets may be armed before a future campaign/configuration appears
            # in the current catalog.  Once it returns, perform the required
            # non-Kimsufi configuration preflight at the actual order boundary.
            category = normalize_category_key(t.get("category")) or "kimsufi"
            if category != "kimsufi":
                try:
                    validation = self.preflight_order_configurations(str(t.get("planCode", "")))
                except Exception as e:
                    validation = {"safe": False, "status": "error", "reason": str(e), "context": ""}
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["orderConfigurationValidationStatus"] = str(validation.get("status", ""))
                        tt["orderConfigurationValidationReason"] = str(validation.get("reason", ""))
                        tt["orderConfigurationValidationContext"] = str(validation.get("context", ""))
                        tt["orderConfigurationManualRequired"] = dict(validation.get("manualConfigurations", {}) or {})
                        tt["orderConfigurationValidationAt"] = now_iso()
                        if not bool(validation.get("safe")):
                            tt["lastOrderResult"] = "configuration_preflight_blocked"
                        atomic_write_json(self.targets_path, self.targets)
                if not bool(validation.get("safe")):
                    return
                with self.state_lock:
                    t = dict(self.targets.get(target_id) or {})
            else:
                return

        # Cheap early checks before taking the checkout mutex.
        if int(t.get("completedQty", 0)) >= int(t.get("desiredQty", 1)):
            return

        row = next((x for x in self.catalog if str(x.get("id", "")) == target_id), None)
        if row is None:
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["catalogPresent"] = False
                    tt["catalogMissingAt"] = tt.get("catalogMissingAt") or now_iso()
                    tt["lastOrderResult"] = "catalog_missing"
                    atomic_write_json(self.targets_path, self.targets)
            return

        ord_state = self.catalog_row_orderability(row)
        if ord_state.get("status") == "availability_only":
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastOrderResult"] = "availability_only"
                    tt["orderabilityValidation"] = "blocked"
                    tt["orderabilityValidationReason"] = str(ord_state.get("reason", "availability_only"))
                    atomic_write_json(self.targets_path, self.targets)
            return

        # Only one checkout decision can run inside this process.  Crucially, the
        # OSError handler below covers ONLY lock acquisition, never checkout or
        # persistence code.
        if not self.order_lock.acquire(blocking=False):
            return
        guard = None
        try:
            try:
                guard = ExclusiveFileLock(self.data / "order-active.guard", nonblocking=True)
                guard.__enter__()
            except OSError:
                return

            # Re-read receipts/markers only after every in-process checkout is
            # serialized. This closes stale completedQty and surviving marker races.
            allowed, t = self._sync_persistent_order_state(target_id)
            if not allowed:
                return

            # Re-read mutable settings after the final gate.
            with self.state_lock:
                price_cap = float(self.settings.get("orderDefaults", {}).get("catalogMonthlyPriceCap", 0) or 0)

            if price_cap > 0:
                row = next((x for x in self.catalog if str(x.get("id", "")) == target_id), None)
                if row is None:
                    row = {"id": target_id, "planCode": t.get("planCode", ""), "memory": t.get("memory", ""), "storage": t.get("storage", "")}
                monthly = self.estimate_catalog_row_price(row, "P1M", "default", force_options=True, target=t)
                if not monthly.get("complete") or monthly.get("amount") is None:
                    note = f"configuration monthly price unknown; cap={price_cap:.2f}; reason={monthly.get('reason','unknown')}"
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["lastOrderResult"] = "monthly_price_unknown"
                            tt["monthlyPriceValidation"] = "blocked"
                            tt["monthlyPriceValidationReason"] = note
                            atomic_write_json(self.targets_path, self.targets)
                    self.notify_event("PRICE_BLOCKED", target_id=target_id, note=note)
                    return
                monthly_amount = float(monthly.get("amount") or 0)
                if monthly_amount > price_cap:
                    note = f"configuration monthly price {monthly_amount:.2f} exceeds cap {price_cap:.2f}"
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["lastOrderResult"] = "monthly_price_cap"
                            tt["monthlyPriceValidation"] = "blocked"
                            tt["monthlyPriceValidationReason"] = note
                            atomic_write_json(self.targets_path, self.targets)
                    self.notify_event("PRICE_BLOCKED", target_id=target_id, note=note)
                    return

            ok, missing = self.auth_ready()
            if not ok:
                missing_text = ",".join(missing)
                should_notify = False
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        new_result = "credentials_missing:" + missing_text
                        should_notify = tt.get("lastOrderResult") != new_result
                        tt["lastOrderResult"] = new_result
                        atomic_write_json(self.targets_path, self.targets)
                if should_notify:
                    self.log_event("CREDENTIALS_MISSING", target_id, note=missing_text)
                return

            if not self._target_option_satisfied(t, "memory") or not self._target_option_satisfied(t, "storage"):
                self.resolve_order_options(target_id)
                with self.state_lock:
                    t = dict(self.targets.get(target_id) or {})
                if not self._target_option_satisfied(t, "memory") or not self._target_option_satisfied(t, "storage"):
                    return

            price_ok, price_duration, price_mode = self.preflight_price_config(target_id)
            if not price_ok:
                return

            # Build a billing-period-aware estimate: selected plan price + selected
            # memory/storage option prices. Tax/setup fees remain outside the public
            # pricing model and are covered by the configured budget buffer.
            self.refresh_checkout_estimate(target_id, price_duration, price_mode)
            budget_ok, budget_info = self.preflight_budget(target_id)
            if not budget_ok:
                return

            # For unattended auto-pay, a finite aggregate budget is mandatory by
            # default. This is a last-resort financial circuit breaker independent
            # of desiredQty and receipts.
            with self.state_lock:
                current = dict(self.targets.get(target_id) or {})
                policy = dict(self.settings.get("budgetPolicy", {}) or {})
                auto_pay = bool(current.get("autoPay", self.settings.get("orderDefaults", {}).get("autoPay", True)))
            if auto_pay and bool(policy.get("requireFiniteForAutoPay", True)):
                total_limit = float(policy.get("totalLimit", 0) or 0)
                if not bool(policy.get("enabled")) or total_limit <= 0:
                    note = "unattended auto-pay requires budgetPolicy.enabled=true and a finite totalLimit > 0"
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["lastOrderResult"] = "finite_budget_required"
                            tt["budgetValidation"] = "blocked"
                            tt["budgetValidationReason"] = note
                            atomic_write_json(self.targets_path, self.targets)
                    self.notify_event("BUDGET_BLOCKED", target_id=target_id, note=note)
                    return

            try:
                self._perform_single_order(target_id, datacenter, price_duration, price_mode, budget_info)
            except Exception:
                # Any failure after the persistent active marker is created is
                # ambiguous. Do not swallow it as a file-lock miss. Persist REVIEW
                # if possible and leave the active marker in place as a second hard
                # stop if persistence itself is failing.
                reason = f"Unexpected exception during/after checkout:\n{traceback.format_exc()}"
                try:
                    self._enter_review(target_id, reason)
                except Exception:
                    self.log_error(f"failed to persist REVIEW after checkout exception {target_id}: {traceback.format_exc()}")
                    with self.state_lock:
                        tt = self.targets.get(target_id)
                        if tt:
                            tt["review"] = True
                            tt["reviewReason"] = reason
                            tt["lastOrderResult"] = "review"
                raise
        finally:
            if guard is not None:
                try:
                    guard.__exit__(None, None, None)
                except Exception:
                    self.log_error(f"order guard release {target_id}: {traceback.format_exc()}")
            self.order_lock.release()



    def _perform_single_baremetal_order(
        self, target_id: str, datacenter: str, price_duration: str, price_mode: str,
        budget_info: dict[str, Any]
    ) -> None:
        with self.state_lock:
            t = dict(self.targets[target_id])
        row = self._find_baremetal_catalog_row(target_id) or {}
        region = self._baremetal_region_value(list(row.get("regionChoices", []) or []))
        if not region:
            raise RuntimeError("Bare Metal region configuration could not be resolved")
        active = self._active_order_path(target_id)
        if not self._write_active_order_marker(
            target_id,
            f"ACTIVE BARE METAL ORDER\nStarted={now_iso()}\nTarget={target_id}\nDatacenter={datacenter}\n"
            f"Price={price_duration}/{price_mode}\nBudgetReserve={budget_info.get('reservedAmount',0)} "
            f"{budget_info.get('currency','')}\n",
            "Bare Metal active-order marker",
        ):
            return
        stamp = now_iso()
        cart_id = ""
        stage = "cart_create"
        checkout_confirmed = False
        order_id = None
        try:
            cart_id = self._create_public_pricing_cart()
            stage = "assign"
            self._ovh_signed_json("POST", f"/order/cart/{cart_id}/assign")
            stage = "add_plan"
            add = self._ovh_signed_json(
                "POST", f"/order/cart/{cart_id}/baremetalServers",
                body={
                    "duration": price_duration,
                    "planCode": str(t.get("planCode", "")),
                    "pricingMode": price_mode,
                    "quantity": 1,
                },
            )
            item_id = int((add or {}).get("itemId") or 0)
            if item_id <= 0:
                raise RuntimeError(f"Bare Metal cart add returned no itemId: {add!r}")

            stage = "configure_item"
            configurations = [
                ("dedicated_datacenter", str(datacenter)),
                ("dedicated_os", str(t.get("dedicatedOs", ""))),
                ("region", region),
            ]
            for label, value in configurations:
                self._ovh_signed_json(
                    "POST", f"/order/cart/{cart_id}/item/{item_id}/configuration",
                    body={"label": label, "value": value},
                )

            stage = "add_options"
            for opt in list(t.get("resolvedBaremetalOptions", []) or []):
                self._ovh_signed_json(
                    "POST", f"/order/cart/{cart_id}/baremetalServers/options",
                    body={
                        "duration": price_duration, "itemId": item_id,
                        "planCode": str(opt.get("planCode", "")),
                        "pricingMode": price_mode, "quantity": 1,
                    },
                )

            stage = "payment_method"
            payment_methods = self._ovh_signed_json("GET", "/me/payment/method", query={"default": "true"})
            ids = payment_methods if isinstance(payment_methods, list) else []
            if not ids:
                raise RuntimeError("OVH account has no default payment method")

            stage = "checkout"
            checkout = self._ovh_signed_json("POST", f"/order/cart/{cart_id}/checkout")
            order_id = (checkout or {}).get("orderId")
            if not order_id:
                raise RuntimeError(f"Bare Metal checkout returned no orderId: {checkout!r}")
            checkout_confirmed = True
            stage = "payment"
            self._ovh_signed_json(
                "POST", f"/me/order/{order_id}/pay",
                body={"paymentMethod": {"id": ids[0]}},
            )

            receipt = self.data / "receipts" / (
                f"{self._target_hash(target_id)}-success-"
                f"{max(int(t.get('completedQty',0) or 0),len(self._receipt_glob(target_id)))+1:03d}.txt"
            )
            durable_write_text(
                receipt,
                f"SUCCESS\nTime={stamp}\nProduct=BARE_METAL\nTarget={target_id}\nDatacenter={datacenter}\n"
                f"OS={t.get('dedicatedOs','')}\nRegion={region}\n"
                f"PriceDuration={price_duration}\nPriceMode={price_mode}\n"
                f"BasePrice={float(budget_info.get('baseAmount',0) or 0):.2f}\n"
                f"Currency={budget_info.get('currency','')}\n"
                f"BudgetReserve={float(budget_info.get('reservedAmount',0) or 0):.2f}\n"
                f"OrderId={order_id}\n",
            )
            self._append_budget_entry(
                receipt.name, target_id,
                float(budget_info.get("baseAmount", 0) or 0),
                float(budget_info.get("reservedAmount", 0) or 0),
                str(budget_info.get("currency", "")), price_duration, price_mode,
            )
            with self.state_lock:
                tt = self.targets[target_id]
                completed = max(int(tt.get("completedQty",0) or 0)+1, len(self._valid_success_receipts(target_id)))
                tt["completedQty"] = completed
                tt["lastOrderResult"] = "success"
                tt["lastOrderAt"] = stamp
                tt["lastOrderId"] = str(order_id)
                if completed >= max(1,int(tt.get("desiredQty",1) or 1)):
                    tt["autoOrder"] = False
                    tt["lastOrderResult"] = "success_quota_reached"
                atomic_write_json(self.targets_path, self.targets)
            active.unlink(missing_ok=True)
            self.log_event("ORDER_SUCCESS", target_id, datacenter, note=f"Bare Metal order {order_id}")
            return
        except Exception as e:
            text = str(e)
            precheckout = stage in {"cart_create","assign","add_plan","configure_item","add_options","payment_method"}
            stock_miss = bool(re.search(r"(?i)(out[- ]of[- ]stock|not available|unavailable|not enough stock)", text))
            if precheckout:
                active.unlink(missing_ok=True)
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["lastOrderAt"] = stamp
                        tt["lastOrderResult"] = "stock_miss" if stock_miss else f"baremetal_precheckout_error:{stage}"
                        if not stock_miss:
                            tt["autoOrder"] = False
                        tt["lastError"] = text[-1600:]
                        atomic_write_json(self.targets_path, self.targets)
                if stock_miss:
                    self.log_event("ORDER_MISS", target_id, datacenter, "Bare Metal stock race lost before checkout.")
                else:
                    self.log_error(f"Bare Metal pre-checkout {stage} {target_id}: {text}")
                return
            reason = (
                f"Bare Metal order became transaction-ambiguous after stage={stage}. "
                f"checkoutConfirmed={checkout_confirmed} orderId={order_id}\n{text}"
            )
            self._enter_review(target_id, reason)
            return
        finally:
            if cart_id and not checkout_confirmed:
                self._delete_public_pricing_cart(cart_id)

    def _perform_single_vps_order(
        self, target_id: str, datacenter: str, price_duration: str, price_mode: str,
        budget_info: dict[str, Any]
    ) -> None:
        with self.state_lock:
            t = dict(self.targets[target_id])
        active = self._active_order_path(target_id)
        if not self._write_active_order_marker(
            target_id,
            f"ACTIVE VPS ORDER\nStarted={now_iso()}\nTarget={target_id}\nDatacenter={datacenter}\n"
            f"Price={price_duration}/{price_mode}\nBudgetReserve={budget_info.get('reservedAmount', 0)} "
            f"{budget_info.get('currency', '')}\n",
            "VPS active-order marker",
        ):
            return
        stamp = now_iso()
        cart_id = ""
        stage = "cart_create"
        checkout_confirmed = False
        order_id = None
        try:
            cart_id = self._create_public_pricing_cart()
            stage = "assign"
            self._ovh_signed_json("POST", f"/order/cart/{cart_id}/assign")
            stage = "add_plan"
            add = self._ovh_signed_json(
                "POST", f"/order/cart/{cart_id}/vps",
                body={
                    "duration": price_duration,
                    "planCode": str(t.get("planCode", "")),
                    "pricingMode": price_mode,
                    "quantity": 1,
                },
            )
            item_id = int((add or {}).get("itemId") or 0)
            if item_id <= 0:
                raise RuntimeError(f"VPS cart add returned no itemId: {add!r}")

            stage = "configure_item"
            dc_value = self._vps_raw_datacenter_value(t, datacenter)
            for label, value in (("vps_datacenter", dc_value), ("vps_os", str(t.get("vpsOs", "")))):
                self._ovh_signed_json(
                    "POST", f"/order/cart/{cart_id}/item/{item_id}/configuration",
                    body={"label": label, "value": value},
                )

            stage = "add_options"
            for opt in list(t.get("resolvedVpsOptions", []) or []):
                self._ovh_signed_json(
                    "POST", f"/order/cart/{cart_id}/vps/options",
                    body={
                        "duration": price_duration,
                        "itemId": item_id,
                        "planCode": str(opt.get("planCode", "")),
                        "pricingMode": price_mode,
                        "quantity": 1,
                    },
                )

            # No order exists until checkout. Failures before the checkout call
            # are safe to stop/retry after disabling a broken target.
            stage = "payment_method"
            payment_methods = self._ovh_signed_json("GET", "/me/payment/method", query={"default": "true"})
            ids = payment_methods if isinstance(payment_methods, list) else []
            if not ids:
                raise RuntimeError("OVH account has no default payment method")

            stage = "checkout"
            checkout = self._ovh_signed_json("POST", f"/order/cart/{cart_id}/checkout")
            order_id = (checkout or {}).get("orderId")
            if not order_id:
                raise RuntimeError(f"VPS checkout returned no orderId: {checkout!r}")
            checkout_confirmed = True

            stage = "payment"
            self._ovh_signed_json(
                "POST", f"/me/order/{order_id}/pay",
                body={"paymentMethod": {"id": ids[0]}},
            )

            receipt = self.data / "receipts" / (
                f"{self._target_hash(target_id)}-success-"
                f"{max(int(t.get('completedQty',0) or 0), len(self._receipt_glob(target_id))) + 1:03d}.txt"
            )
            durable_write_text(
                receipt,
                f"SUCCESS\nTime={stamp}\nProduct=VPS\nTarget={target_id}\nDatacenter={datacenter}\n"
                f"OS={t.get('vpsOs','')}\nPriceDuration={price_duration}\nPriceMode={price_mode}\n"
                f"BasePrice={float(budget_info.get('baseAmount', 0) or 0):.2f}\n"
                f"Currency={budget_info.get('currency', '')}\n"
                f"BudgetReserve={float(budget_info.get('reservedAmount', 0) or 0):.2f}\n"
                f"OrderId={order_id}\n",
            )
            self._append_budget_entry(
                receipt.name, target_id,
                float(budget_info.get("baseAmount", 0) or 0),
                float(budget_info.get("reservedAmount", 0) or 0),
                str(budget_info.get("currency", "")),
                price_duration, price_mode,
            )
            with self.state_lock:
                tt = self.targets[target_id]
                completed = max(int(tt.get("completedQty", 0) or 0) + 1, len(self._valid_success_receipts(target_id)))
                tt["completedQty"] = completed
                tt["lastOrderResult"] = "success"
                tt["lastOrderAt"] = stamp
                tt["lastOrderId"] = str(order_id)
                if completed >= max(1, int(tt.get("desiredQty", 1) or 1)):
                    tt["autoOrder"] = False
                    tt["lastOrderResult"] = "success_quota_reached"
                atomic_write_json(self.targets_path, self.targets)
            active.unlink(missing_ok=True)
            self.log_event("ORDER_SUCCESS", target_id, datacenter, note=f"VPS order {order_id}")
            return
        except Exception as e:
            text = str(e)
            precheckout = stage in {"cart_create", "assign", "add_plan", "configure_item", "add_options", "payment_method"}
            stock_miss = bool(re.search(r"(?i)(out[- ]of[- ]stock|not available|unavailable|not enough stock)", text))
            if precheckout:
                active.unlink(missing_ok=True)
                with self.state_lock:
                    tt = self.targets.get(target_id)
                    if tt:
                        tt["lastOrderAt"] = stamp
                        tt["lastOrderResult"] = "stock_miss" if stock_miss else f"vps_precheckout_error:{stage}"
                        if not stock_miss:
                            tt["autoOrder"] = False
                        tt["lastError"] = text[-1600:]
                        atomic_write_json(self.targets_path, self.targets)
                if stock_miss:
                    self.log_event("ORDER_MISS", target_id, datacenter, "VPS stock race lost before checkout.")
                else:
                    self.log_error(f"VPS pre-checkout {stage} {target_id}: {text}")
                return
            reason = (
                f"VPS order became transaction-ambiguous after account-bound stage={stage}. "
                f"checkoutConfirmed={checkout_confirmed} orderId={order_id}\n{text}"
            )
            self._enter_review(target_id, reason)
            return
        finally:
            if cart_id and not checkout_confirmed:
                self._delete_public_pricing_cart(cart_id)

    def _perform_single_order(
        self, target_id: str, datacenter: str, price_duration: str, price_mode: str,
        budget_info: dict[str, Any]
    ) -> None:
        with self.state_lock:
            t = dict(self.targets[target_id])
        active = self._active_order_path(target_id)
        if not self._write_active_order_marker(
            target_id,
            f"ACTIVE ORDER\nStarted={now_iso()}\nTarget={target_id}\nDatacenter={datacenter}\n"
            f"Price={price_duration}/{price_mode}\nBudgetReserve={budget_info.get('reservedAmount', 0)} "
            f"{budget_info.get('currency', '')}\n",
            "Eco active-order marker",
        ):
            return

        args = [
            "order",
            "--plan-code", t["planCode"],
            "--endpoint", str(self.settings["endpoint"]),
            "--country", str(self.settings["country"]),
            "-d", datacenter,
            "--quantity", "1",
            "--price-duration", price_duration,
            "--price-mode", price_mode,
        ]
        item_opts = []
        if t.get("orderMemoryOption"):
            item_opts.append(f"memory={t['orderMemoryOption']}")
        if t.get("orderStorageOption"):
            item_opts.append(f"storage={t['orderStorageOption']}")
        if item_opts:
            args += ["--item-option", ",".join(item_opts)]
        if bool(t.get("autoPay", self.settings["orderDefaults"]["autoPay"])):
            args.append("--auto-pay")

        stamp = now_iso()
        try:
            with self.orders_path.open("a", encoding="utf-8") as f:
                f.write("\n" + "=" * 70 + "\n")
                f.write(
                    f"{stamp}\nTarget: {target_id}\nCommand: {format_command(args)}\n"
                    f"BudgetReserve: {budget_info.get('reservedAmount', 0):.2f} {budget_info.get('currency', '')}\n"
                )
                f.flush()
        except Exception as e:
            # No notifier/cart call has happened yet. This is a deterministic
            # local precheckout failure, not a financially ambiguous result.
            if _storage_capacity_error(e):
                self._mark_storage_fault(e, "Eco precheckout order-log write")
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["autoOrder"] = False
                    tt["lastOrderResult"] = "precheckout_log_write_failed"
                    tt["lastError"] = f"{type(e).__name__}: {e}"[:1600]
                    try:
                        atomic_write_json(self.targets_path, self.targets)
                    except Exception as persist_error:
                        if _storage_capacity_error(persist_error):
                            self._mark_storage_fault(persist_error, "Eco precheckout failure persistence")
                        else:
                            self.log_error(
                                f"Eco precheckout failure persistence {target_id}: "
                                f"{type(persist_error).__name__}: {persist_error}"
                            )
            try:
                active.unlink(missing_ok=True)
            except Exception:
                pass
            self.log_error(
                f"Eco precheckout order-log write {target_id}: {type(e).__name__}: {e}"
            )
            return

        try:
            r = self.run_cli(args, timeout=180)
        except OSError as e:
            # Process creation failures (missing executable, permission/Win32
            # spawn errors) happen before notifier code can execute.
            reason = f"Order process could not start: {type(e).__name__}: {e}"
            try:
                active.unlink(missing_ok=True)
            except Exception:
                pass
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastOrderAt"] = stamp
                    tt["lastOrderResult"] = "cli_spawn_failed"
                    tt["lastError"] = reason[-4000:]
                    tt["autoOrder"] = False
                    try:
                        atomic_write_json(self.targets_path, self.targets)
                    except Exception as persist_error:
                        if _storage_capacity_error(persist_error):
                            self._mark_storage_fault(persist_error, "CLI spawn failure persistence")
                        else:
                            self.log_error(
                                f"CLI spawn failure persistence {target_id}: "
                                f"{type(persist_error).__name__}: {persist_error}"
                            )
            self.log_error(f"order process spawn failure {target_id}: {reason[-1500:]}")
            return
        except Exception:
            # Unknown Commander-side failures do NOT prove that the child never
            # crossed the cart/account boundary. Preserve the active marker and
            # let the outer checkout guard force REVIEW.
            raise

        text = r.output or ""
        with self.orders_path.open("a", encoding="utf-8") as f:
            f.write(f"ExitCode: {r.code}\n{text}\n")

        completed_line = next((line for line in text.splitlines() if "order completed:" in line.lower()), None)
        if r.code == 0 and completed_line:
            # CheckoutCart only prints this line after its HTTP call returned
            # without error. Persist financial evidence before clearing the active
            # marker. If any persistence step fails, the marker survives and the
            # outer gate blocks every automatic retry.
            with self.state_lock:
                tt = self.targets[target_id]
                durable_count = len(self._receipt_glob(target_id))
                next_n = max(int(tt.get("completedQty", 0) or 0), durable_count) + 1
            receipt = self.data / "receipts" / f"{self._target_hash(target_id)}-success-{next_n:03d}.txt"
            durable_write_text(
                receipt,
                f"SUCCESS\nTime={stamp}\nTarget={target_id}\nDatacenter={datacenter}\n"
                f"PriceDuration={price_duration}\nPriceMode={price_mode}\n"
                f"BasePrice={float(budget_info.get('baseAmount', 0) or 0):.2f}\n"
                f"Currency={budget_info.get('currency', '')}\n"
                f"BudgetReserve={float(budget_info.get('reservedAmount', 0) or 0):.2f}\n"
                f"ExitCode={r.code}\nConfirmation={completed_line}\n",
            )
            self._append_budget_entry(
                receipt.name, target_id,
                float(budget_info.get("baseAmount", 0) or 0),
                float(budget_info.get("reservedAmount", 0) or 0),
                str(budget_info.get("currency", "")),
                price_duration, price_mode,
            )
            with self.state_lock:
                tt = self.targets[target_id]
                completed = max(int(tt.get("completedQty", 0) or 0) + 1, len(self._valid_success_receipts(target_id)))
                tt["completedQty"] = completed
                tt["lastOrderResult"] = "success"
                tt["lastOrderAt"] = stamp
                desired = max(1, int(tt.get("desiredQty", 1) or 1))
                if completed >= desired:
                    tt["autoOrder"] = False
                    tt["lastOrderResult"] = "success_quota_reached"
                atomic_write_json(self.targets_path, self.targets)

            # At this point success evidence, budget ledger and target quota are
            # durable. It is now safe to clear the ambiguous-attempt marker.
            active.unlink(missing_ok=True)
            self.log_event("ORDER_SUCCESS", target_id, datacenter, completed_line)
            return

        has_not_available = bool(re.search(r"(?im)datacenter\s+\S+\s+not available", text))
        has_explicit_error = bool(re.search(r"(?im)^\s*>\s*error:", text))
        if r.code == 0 and has_not_available and not has_explicit_error:
            with self.state_lock:
                tt = self.targets[target_id]
                tt["lastOrderResult"] = "stock_miss"
                tt["lastOrderAt"] = stamp
                atomic_write_json(self.targets_path, self.targets)
            # kimsufi-notifier prints this only when CheckoutCart returned the
            # explicit OVH not-available error. No completed order was confirmed.
            active.unlink(missing_ok=True)
            self.log_event("ORDER_MISS", target_id, datacenter, "Clean stock race lost; safe to retry.")
            return

        # Observed live on retired Eco plans: checkout can return an explicit
        # HTTP 400 saying the plan is not present in the current ecoProd catalog,
        # even after the cart was assigned.  This is a deterministic rejection,
        # not a financial ambiguity, so it must not create REVIEW.
        catalog_rejected = bool(re.search(
            r"(?i)\bplan\s+'[^']+'\s+was\s+not\s+found\s+in\s+the\s+catalog\b",
            text,
        ))
        if catalog_rejected:
            active.unlink(missing_ok=True)
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastOrderAt"] = stamp
                    tt["lastOrderResult"] = "catalog_rejected"
                    tt["lastError"] = text[-4000:]
                    tt["catalogPresent"] = False
                    tt["catalogMissingAt"] = tt.get("catalogMissingAt") or stamp
                    tt["autoOrder"] = False
                    atomic_write_json(self.targets_path, self.targets)
            self.log_event(
                "ORDER_CATALOG_REJECTED", target_id, datacenter,
                "OVH checkout explicitly rejected a plan missing from the current ecoProd catalog.",
            )
            return

        # Upstream kimsufi-notifier bug: if dedicated_datacenter has one
        # allowed value, its auto-config stage adds it before the later datacenter
        # loop adds the same field again. OVH explicitly rejects the duplicate.
        # This is deterministic HTTP 400 rejection, not a financial ambiguity.
        duplicated_datacenter = bool(re.search(
            r"(?is)Custom\s+field\s+dedicated_datacenter\s+is\s+duplicated",
            text,
        ))
        if duplicated_datacenter:
            active.unlink(missing_ok=True)
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastOrderAt"] = stamp
                    tt["lastOrderResult"] = "upstream_configuration_rejected"
                    tt["lastError"] = text[-4000:]
                    tt["upstreamCompatibilityIssue"] = "kimsufi_notifier_duplicate_dedicated_datacenter"
                    tt["autoOrder"] = False
                    atomic_write_json(self.targets_path, self.targets)
            self.log_event(
                "ORDER_UPSTREAM_REJECTED", target_id, datacenter,
                "kimsufi-notifier duplicated dedicated_datacenter; explicit OVH HTTP 400, no REVIEW required.",
            )
            return

        # Upstream prints "> cart assigned" only after all unauthenticated
        # catalog/cart construction has succeeded and the cart is attached to
        # the OVH account. If the process failed before that line, checkout was
        # never reached: this is a deterministic pre-checkout failure, not an
        # ambiguous financial state. Do not poison the target with REVIEW.
        cart_assigned = bool(re.search(r"(?im)^\s*>\s*cart assigned\s*$", text))
        if not cart_assigned:
            active.unlink(missing_ok=True)
            reason = (
                "Order stopped before cart assignment; checkout was never reached. "
                f"ExitCode={r.code}. {text[-3000:]}"
            )
            with self.state_lock:
                tt = self.targets.get(target_id)
                if tt:
                    tt["lastOrderAt"] = stamp
                    tt["lastOrderResult"] = "precheckout_error"
                    tt["lastError"] = reason[-4000:]
                    # A deterministic configuration/catalog failure should not
                    # be retried every poll. Monitoring remains enabled.
                    tt["autoOrder"] = False
                    atomic_write_json(self.targets_path, self.targets)
            self.log_error(f"order precheckout {target_id}: {reason[-1500:]}")
            return

        self._enter_review(
            target_id,
            "Automatic ordering disarmed for this target because no positive "
            "\"order completed:\" confirmation was seen and the result was not "
            f"a clean stock race.\nExitCode={r.code}\n\n{text[-8000:]}",
        )
        # Deliberately keep active marker on ambiguous outcomes. Manual
        # clear_review() removes both REVIEW and active markers together.

    def _enter_review(self, target_id: str, reason: str) -> None:
        lock = self._review_lock_path(target_id)
        durable_write_text(
            lock,
            f"REVIEW REQUIRED\nTime={now_iso()}\nTarget={target_id}\n\n{reason}\n",
        )
        with self.state_lock:
            t = self.targets.get(target_id)
            if t:
                t["review"] = True
                t["reviewReason"] = reason
                t["lastOrderResult"] = "review"
                t["autoOrder"] = False
                atomic_write_json(self.targets_path, self.targets)
            # An ambiguous checkout is an account-level financial uncertainty,
            # not merely a target-level inconvenience. Stop every automatic order
            # until the operator checks OVH and explicitly re-arms the system.
            self.settings["autoOrderArmed"] = False
            atomic_write_json(self.settings_path, self.settings)
        self.log_event("ORDER_REVIEW", target_id, note=reason[:1000])

    # ---------- settings / runtime ----------

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if bool(patch.get("autoOrderArmed")) and not self.storage_writable:
            raise ValueError("存储当前不可写；为避免无法持久化订单安全状态，自动下单总开关保持关闭。")
        allowed_top = {
            "exe", "endpoint", "country", "category", "categories", "productFamilies", "cloudProjectService", "pollIntervalSeconds",
            "catalogRefreshSeconds", "catalogWorkers", "autoOrderArmed",
            "orderDefaults", "budgetPolicy", "notifications", "dcStrategy",
        }
        patch = {k: v for k, v in patch.items() if k in allowed_top}
        if "category" in patch and "categories" not in patch:
            patch["categories"] = [patch["category"]]
        catalog_scope_changed = False
        with self.state_lock:
            old_exe = str(self.settings.get("exe", ""))
            old_endpoint = str(self.settings.get("endpoint", ""))
            old_country = str(self.settings.get("country", ""))
            old_categories = tuple(normalize_categories(self.settings.get("categories"), self.settings.get("category")))
            old_product_families = tuple(normalize_product_families(self.settings.get("productFamilies")))
            old_cloud_project = str(self.settings.get("cloudProjectService") or "")
            self.settings = deep_merge(self.settings, patch)
            self.settings["categories"] = normalize_categories(
                self.settings.get("categories"), self.settings.get("category", "kimsufi")
            )
            self.settings["category"] = self.settings["categories"][0]
            self.settings["productFamilies"] = normalize_product_families(self.settings.get("productFamilies"))
            self.settings["cloudProjectService"] = str(self.settings.get("cloudProjectService") or "").strip()[:256]
            self.settings["pollIntervalSeconds"] = max(10, min(3600, int(self.settings.get("pollIntervalSeconds", 30))))
            self.settings["catalogRefreshSeconds"] = max(60, min(86400, int(self.settings.get("catalogRefreshSeconds", 900))))
            self.settings["catalogWorkers"] = max(1, min(8, int(self.settings.get("catalogWorkers", 4))))
            st = self.settings["dcStrategy"]
            st["mode"] = st.get("mode") if st.get("mode") in {"any","fixed","whitelist","priority","exclude"} else "any"
            st["fallback"] = st.get("fallback") if st.get("fallback") in {"wait","any"} else "wait"
            st["selected"] = [str(x).lower() for x in st.get("selected", [])]
            st["priority"] = list(dict.fromkeys([str(x).lower() for x in st.get("priority", KNOWN_DCS)] + KNOWN_DCS))
            self.settings["autoOrderArmed"] = bool(self.settings.get("autoOrderArmed"))
            bp = self.settings.get("budgetPolicy", {})
            bp["enabled"] = bool(bp.get("enabled"))
            bp["currency"] = str(bp.get("currency", "EUR") or "EUR").upper()[:8]
            for key in ("totalLimit", "baselineReserved", "perOrderReserveCap", "bufferPercent", "bufferFixed"):
                bp[key] = max(0.0, float(bp.get(key, 0) or 0))
            bp["bufferPercent"] = min(500.0, bp["bufferPercent"])
            bp["requireFiniteForAutoPay"] = bool(bp.get("requireFiniteForAutoPay", True))
            self.settings["budgetPolicy"] = bp
            if self.settings.get("autoOrderArmed") and bp.get("requireFiniteForAutoPay", True):
                default_auto_pay = bool(self.settings.get("orderDefaults", {}).get("autoPay", True))
                has_autopay_target = any(
                    bool(t.get("autoOrder")) and bool(t.get("autoPay", default_auto_pay))
                    for t in self.targets.values()
                )
                if has_autopay_target and (not bp.get("enabled") or float(bp.get("totalLimit", 0) or 0) <= 0):
                    self.settings["autoOrderArmed"] = False
                    atomic_write_json(self.settings_path, self.settings)
                    raise ValueError("AutoPay 无人值守安全模式要求先启用预算闸门并设置有限的自动购买总预算 (> 0)。")
            nt = self.settings.get("notifications", {})
            nt["enabled"] = bool(nt.get("enabled", True))
            nt["desktop"] = bool(nt.get("desktop", True))
            nt["telegramEnabled"] = bool(nt.get("telegramEnabled", False))
            nt["telegramChatId"] = str(nt.get("telegramChatId", ""))[:256]
            nt["telegramTokenEnv"] = re.sub(r"[^A-Za-z0-9_]", "", str(nt.get("telegramTokenEnv", "KSC_TELEGRAM_BOT_TOKEN")))[:128] or "KSC_TELEGRAM_BOT_TOKEN"
            nt["heartbeatHours"] = max(0.0, min(168.0, float(nt.get("heartbeatHours", 6) or 0)))
            allowed_events = {
                "AVAILABLE", "DC_CHANGE", "SOLD_OUT", "ORDER_SUCCESS", "ORDER_MISS", "ORDER_REVIEW",
                "BUDGET_BLOCKED", "PRICE_BLOCKED", "CREDENTIALS_MISSING", "POLL_ERROR", "HEARTBEAT"
            }
            nt["events"] = [str(x) for x in nt.get("events", []) if str(x) in allowed_events]
            nt["silentEvents"] = [str(x) for x in nt.get("silentEvents", []) if str(x) in allowed_events]
            self.settings["notifications"] = nt
            cli_changed = old_exe != str(self.settings.get("exe", ""))
            endpoint_or_country_changed = (
                old_endpoint != str(self.settings.get("endpoint", ""))
                or old_country != str(self.settings.get("country", ""))
            )
            ordering_context_changed = endpoint_or_country_changed or cli_changed
            catalog_scope_changed = (
                ordering_context_changed
                or old_categories != tuple(self.settings.get("categories", []))
                or old_product_families != tuple(self.settings.get("productFamilies", []))
                or old_cloud_project != str(self.settings.get("cloudProjectService") or "")
            )
            if cli_changed:
                self.cli_capabilities = None
            if ordering_context_changed:
                for target in self.targets.values():
                    product_family = str(target.get("productFamily") or "eco")
                    category = normalize_category_key(target.get("category")) or "kimsufi"
                    if product_family == "eco" and category == "kimsufi":
                        continue
                    if target.get("autoOrder"):
                        target["autoOrder"] = False
                        target["lastOrderResult"] = "configuration_preflight_stale"
                    target["orderConfigurationValidationStatus"] = "stale"
                    target["orderConfigurationValidationReason"] = "CLI/endpoint/country changed; revalidate before auto-order"
                    target["orderConfigurationValidationContext"] = ""
                atomic_write_json(self.targets_path, self.targets)
                self.price_cache = {}
                self.config_price_cache = {}
                self.ovh_pricing_cache = {}
                atomic_write_json(self.price_cache_path, self.price_cache)
                atomic_write_json(self.config_price_cache_path, self.config_price_cache)
                atomic_write_json(self.ovh_pricing_cache_path, self.ovh_pricing_cache)
            atomic_write_json(self.settings_path, self.settings)
        if catalog_scope_changed:
            self.catalog_refresh_event.set()
        self.force_poll_event.set()
        self.invalidate_snapshot()
        return dict(self.settings)

    def invalidate_snapshot(self) -> int:
        """Mark cached /api/state as stale after a mutable-state change."""
        with self.state_lock:
            self.snapshot_generation += 1
            # Preserve the last snapshot for stale-while-revalidate callers, but
            # force the next free builder to rebuild immediately.
            self.snapshot_cache_at = 0.0
            return self.snapshot_generation

    def core_state_snapshot(self) -> dict[str, Any]:
        """Fast mutable/runtime state for the high-frequency UI loop."""
        return self.light_snapshot()

    def eco_catalog_section(self) -> dict[str, Any]:
        """Eco rows + orderability only; no configuration price expansion."""
        with self.state_lock:
            catalog = [dict(x) for x in self.catalog]
            revision = int(self.snapshot_generation)
            updated_at = self.catalog_updated_at
            refreshing = bool(self.catalog_refreshing)
            error = self.last_catalog_error
        orderability = {
            str(row.get("id", "")): self.catalog_row_orderability(row)
            for row in catalog
        }
        return {
            "version": APP_VERSION,
            "stateRevision": revision,
            "catalog": catalog,
            "orderability": orderability,
            "runtime": {
                "catalogUpdatedAt": updated_at,
                "catalogRefreshing": refreshing,
                "catalogError": error,
            },
        }

    def eco_pricing_section(self) -> dict[str, Any]:
        """Eco pricing is intentionally independent from catalog/state transport."""
        with self.state_lock:
            catalog = [dict(x) for x in self.catalog]
            targets = {k: dict(v) for k, v in self.targets.items()}
            revision = int(self.snapshot_generation)
        orderability: dict[str, Any] = {}
        period_previews: dict[str, Any] = {}
        monthly_previews: dict[str, Any] = {}
        for row in catalog:
            rid = str(row.get("id", ""))
            target = targets.get(rid)
            ord_state = self.catalog_row_orderability(row)
            orderability[rid] = ord_state
            duration, mode = self.effective_price_config(target or {})
            period_previews[rid] = self.estimate_catalog_row_price(
                row, duration, mode, force_options=False, target=target,
                orderability_hint=ord_state,
            )
            monthly_previews[rid] = self.estimate_catalog_row_price(
                row, "P1M", "default", force_options=False, target=target,
                orderability_hint=ord_state,
            )
        return {
            "version": APP_VERSION,
            "stateRevision": revision,
            "paymentProfiles": self.payment_profile_snapshot(catalog),
            "configurationPricePreviews": period_previews,
            "configurationMonthlyPricePreviews": monthly_previews,
            "orderability": orderability,
        }

    def product_catalog_section(self, family: str = "") -> dict[str, Any]:
        """Independent VPS/Bare Metal/Public Cloud catalog transport."""
        wanted = str(family or "").strip()
        families = [wanted] if wanted in {"vps", "baremetalServers", "publicCloud"} else [
            "vps", "baremetalServers", "publicCloud"
        ]
        with self.state_lock:
            revision = int(self.snapshot_generation)
            refs = {
                fam: self.product_catalogs.get(fam, []) or []
                for fam in families
            }
            updated = {
                fam: self.product_catalog_updated_at.get(fam)
                for fam in families
            }
            errors = {
                fam: self.product_catalog_errors.get(fam, "")
                for fam in families
                if self.product_catalog_errors.get(fam)
            }
        # Product catalog lists are replaced wholesale by refresh; copy the
        # potentially huge Bare Metal rows outside state_lock so core polling
        # and settings writes stay responsive while this section serializes.
        catalogs = {
            fam: [dict(x) for x in refs[fam]]
            for fam in families
        }
        return {
            "version": APP_VERSION,
            "stateRevision": revision,
            "productCatalogs": catalogs,
            "runtime": {
                "productCatalogUpdatedAt": updated,
                "productCatalogErrors": errors,
            },
        }

    def product_pricing_estimates(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Automatically estimate currently rendered VPS/Bare Metal rows.

        Pricing fetch is grouped by product+plan and cached; the table can load
        independently while this background request is running.
        """
        raw_ids = payload.get("ids") if isinstance(payload, dict) else []
        ids = [str(x) for x in (raw_ids if isinstance(raw_ids, list) else []) if str(x)]
        ids = list(dict.fromkeys(ids))[:600]
        if not ids:
            return {"estimates": {}, "errors": {}}

        row_map: dict[str, dict[str, Any]] = {}
        wanted_ids = set(ids)
        with self.state_lock:
            targets = {k: dict(v) for k, v in self.targets.items()}
            enabled_families = set(normalize_product_families(self.settings.get("productFamilies")))
            product_refs = {
                fam: self.product_catalogs.get(fam, []) or []
                for fam in ("vps", "baremetalServers")
                if fam in enabled_families
            }
        for fam, rows in product_refs.items():
            for row in rows:
                rid = str(row.get("id", ""))
                if rid in wanted_ids:
                    row_map[rid] = dict(row)

        plans_by_family: dict[str, set[str]] = {"vps": set(), "baremetalServers": set()}
        for rid in ids:
            row = row_map.get(rid)
            if not row:
                continue
            fam = str(row.get("productFamily") or "")
            if fam in plans_by_family and row.get("planCode"):
                plans_by_family[fam].add(str(row.get("planCode")))

        errors: dict[str, str] = {}
        for fam, plans in plans_by_family.items():
            if not plans:
                continue
            for plan, error in self.refresh_public_product_pricing(
                fam, sorted(plans), force=False
            ).items():
                errors[f"{fam}|{plan}"] = error

        estimates: dict[str, Any] = {}
        for rid in ids:
            row = row_map.get(rid)
            if not row:
                continue
            fam = str(row.get("productFamily") or "")
            target = targets.get(rid) or {}
            duration, mode = self.effective_price_config(target)
            try:
                if fam == "vps":
                    estimate = self.estimate_product_checkout(
                        "vps", str(row.get("planCode", "")), duration, mode, force=False
                    )
                elif fam == "baremetalServers":
                    estimate = self._estimate_baremetal_checkout(
                        row, duration, mode, force=False
                    )
                else:
                    continue
            except Exception as e:
                estimate = self._project_catalog_row_checkout(
                    row, duration, mode, str(e)
                )
            estimate = dict(estimate)
            estimate["duration"] = duration
            estimate["mode"] = mode
            estimates[rid] = estimate
        return {"estimates": estimates, "errors": errors}

    def _build_snapshot(self) -> dict[str, Any]:
        started = time.monotonic()
        ok, missing = self.auth_ready()

        # Copy only the mutable primitives while holding state_lock.  The heavy
        # derived views below intentionally run outside it so settings saves,
        # polling and other API calls cannot be starved by a large catalog.
        with self.state_lock:
            catalog = [dict(x) for x in self.catalog]
            targets = {k: dict(v) for k, v in self.targets.items()}
            settings = json.loads(json.dumps(self.settings))
            notifications = list(reversed([dict(x) for x in self.notification_history[-50:]]))
            runtime_base = {
                "catalogRefreshing": self.catalog_refreshing,
                "catalogUpdatedAt": self.catalog_updated_at,
                "catalogError": self.last_catalog_error,
                "lastPollAt": self.last_poll_at,
                "startedAt": self.started_at,
                "notificationLastError": self.notification_last_error,
                "workerAlive": bool(self.worker_thread and self.worker_thread.is_alive()),
                "workerStartedAt": self.worker_started_at,
                "workerLastHeartbeatAt": self.worker_last_heartbeat_at,
                "workerRestartCount": int(self.worker_restart_count),
                "workerLastError": self.worker_last_error,
                "storageWritable": bool(self.storage_writable),
                "storageError": self.storage_error,
                "storageDegradedAt": self.storage_degraded_at,
                "storageRecoveredAt": self.storage_recovered_at,
                "storageFailureCount": int(self.storage_failure_count),
                "storageAutoOrderDisarmed": bool(self.storage_autoorder_disarmed),
                "storageLastProbeAt": self.storage_last_probe_at,
                "pythonBits": int(PYTHON_BITS),
                "memoryDegraded": bool(self.memory_degraded),
                "memoryError": self.memory_error,
                "memoryDegradedAt": self.memory_degraded_at,
                "memoryFailureCount": int(self.memory_failure_count),
                "memoryAutoOrderDisarmed": bool(self.memory_autoorder_disarmed),
                "stockHistoryFileBytes": self.stock_history_path.stat().st_size if self.stock_history_path.exists() else 0,
                "stockHistoryCacheEntries": len(self._stock_history_cache),
            }

        dcs = self.known_datacenters()

        # Compute orderability once per row and reuse it for both price views.
        orderability: dict[str, Any] = {}
        period_previews: dict[str, Any] = {}
        monthly_previews: dict[str, Any] = {}
        for row in catalog:
            rid = str(row.get("id", ""))
            target = targets.get(rid)
            ord_state = self.catalog_row_orderability(row)
            orderability[rid] = ord_state
            duration, mode = self.effective_price_config(target or {})
            period_previews[rid] = self.estimate_catalog_row_price(
                row, duration, mode, force_options=False, target=target,
                orderability_hint=ord_state,
            )
            monthly_previews[rid] = self.estimate_catalog_row_price(
                row, "P1M", "default", force_options=False, target=target,
                orderability_hint=ord_state,
            )

        built_ms = round((time.monotonic() - started) * 1000.0, 1)
        runtime_base.update({
            "cliFound": self.cli_exists(),
            "cliCapabilities": dict(self.cli_capabilities or {"status": "not_probed"}),
            "productCatalogUpdatedAt": dict(self.product_catalog_updated_at),
            "productCatalogErrors": dict(self.product_catalog_errors),
            "authReady": ok,
            "missingCredentials": missing,
            "knownDatacenters": dcs,
            "telegramTokenReady": bool(os.environ.get(str(settings.get("notifications", {}).get("telegramTokenEnv", "KSC_TELEGRAM_BOT_TOKEN")))),
            "snapshotBuildMs": built_ms,
            "snapshotBuilding": True,
        })
        return {
            "version": APP_VERSION,
            "stateRevision": int(self.snapshot_generation),
            "demo": self.demo,
            "settings": settings,
            "catalog": catalog,
            "productCatalogs": json.loads(json.dumps(self.product_catalogs)),
            "targets": targets,
            "budget": self.budget_summary(),
            "paymentProfiles": self.payment_profile_snapshot(catalog),
            "configurationPricePreviews": period_previews,
            "configurationMonthlyPricePreviews": monthly_previews,
            "orderability": orderability,
            "notifications": notifications,
            "runtime": runtime_base,
        }

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        cached = self.snapshot_cache
        current_generation = int(self.snapshot_generation)
        # Reuse only a cache that belongs to the current logical state revision.
        if (cached is not None and self.snapshot_cache_generation == current_generation
                and now - self.snapshot_cache_at < 0.75):
            return cached

        if not self.snapshot_build_lock.acquire(blocking=False):
            # Never queue duplicate expensive state builds. A stale cache is still
            # preferable to connection pile-up; the Web UI keeps optimistic target
            # edits overlaid until a snapshot at/after the save acknowledges them.
            if cached is not None:
                return cached
            self.snapshot_build_lock.acquire()
            self.snapshot_build_lock.release()
            if self.snapshot_cache is not None:
                return self.snapshot_cache
            self.snapshot_build_lock.acquire()
        try:
            self.snapshot_building = True
            # If state mutates while a snapshot is being built, rebuild once from
            # the newer revision instead of committing the stale result.
            snap = None
            built_generation = -1
            for _attempt in range(2):
                built_generation = int(self.snapshot_generation)
                candidate = self._build_snapshot()
                if int(self.snapshot_generation) == built_generation:
                    snap = candidate
                    break
                snap = candidate
            assert snap is not None
            self.snapshot_last_build_ms = float(snap.get("runtime", {}).get("snapshotBuildMs", 0) or 0)
            snap["stateRevision"] = int(built_generation)
            snap["runtime"]["snapshotBuilding"] = False
            snap["runtime"]["snapshotAgeMs"] = 0
            # Only cache a snapshot that still represents the current state.
            if int(self.snapshot_generation) == built_generation:
                self.snapshot_cache = snap
                self.snapshot_cache_generation = built_generation
                self.snapshot_cache_at = time.monotonic()
            return snap
        finally:
            self.snapshot_building = False
            if self.snapshot_build_lock.locked():
                self.snapshot_build_lock.release()

    def light_snapshot(self) -> dict[str, Any]:
        """Small high-frequency state view with non-blocking stale fallback.

        Heavy catalog/pricing data stays in independent APIs.  If a background
        mutation temporarily owns state_lock, return the last completed core
        snapshot immediately rather than making the browser wait behind it.
        """
        ok, missing = self.auth_ready()

        acquired = self.state_lock.acquire(blocking=False)
        if not acquired:
            cached = self.light_snapshot_cache
            if cached is not None:
                out = {
                    **cached,
                    "runtime": {
                        **dict(cached.get("runtime") or {}),
                        "coreStateStale": True,
                        "coreStateContention": True,
                    },
                }
                return out
            # Startup prewarms this cache before the worker starts. This blocking
            # fallback only exists for unusual direct/test callers before prewarm.
            self.state_lock.acquire()
            acquired = True

        try:
            settings = json.loads(json.dumps(self.settings))
            targets = {k: dict(v) for k, v in self.targets.items()}
            notifications = list(reversed([dict(x) for x in self.notification_history[-50:]]))
            revision = int(self.snapshot_generation)
            runtime = {
                "catalogRefreshing": self.catalog_refreshing,
                "catalogUpdatedAt": self.catalog_updated_at,
                "catalogError": self.last_catalog_error,
                "lastPollAt": self.last_poll_at,
                "startedAt": self.started_at,
                "notificationLastError": self.notification_last_error,
                "workerAlive": bool(self.worker_thread and self.worker_thread.is_alive()),
                "workerStartedAt": self.worker_started_at,
                "workerLastHeartbeatAt": self.worker_last_heartbeat_at,
                "workerRestartCount": int(self.worker_restart_count),
                "workerLastError": self.worker_last_error,
                "storageWritable": bool(self.storage_writable),
                "storageError": self.storage_error,
                "storageDegradedAt": self.storage_degraded_at,
                "storageRecoveredAt": self.storage_recovered_at,
                "storageFailureCount": int(self.storage_failure_count),
                "storageAutoOrderDisarmed": bool(self.storage_autoorder_disarmed),
                "storageLastProbeAt": self.storage_last_probe_at,
                "pythonBits": int(PYTHON_BITS),
                "memoryDegraded": bool(self.memory_degraded),
                "memoryError": self.memory_error,
                "memoryDegradedAt": self.memory_degraded_at,
                "memoryFailureCount": int(self.memory_failure_count),
                "memoryAutoOrderDisarmed": bool(self.memory_autoorder_disarmed),
                "stockHistoryCacheEntries": len(self._stock_history_cache),
                "snapshotBuildMs": self.snapshot_last_build_ms,
                "snapshotBuilding": bool(self.snapshot_building),
                "snapshotAgeMs": (round(max(0.0, (time.monotonic() - self.snapshot_cache_at) * 1000.0), 1)
                                  if self.snapshot_cache is not None and self.snapshot_cache_at > 0 else None),
                "cliCapabilities": dict(self.cli_capabilities or {"status": "not_probed"}),
                "productCatalogUpdatedAt": dict(self.product_catalog_updated_at),
                "productCatalogErrors": dict(self.product_catalog_errors),
                "authReady": ok,
                "missingCredentials": missing,
                "knownDatacenters": list(self._known_datacenters_cache),
                "coreStateStale": False,
                "coreStateContention": False,
            }
            budget_policy = dict(self.settings.get("budgetPolicy", {}))
            budget_ledger = [dict(x) for x in self.budget_ledger]
        finally:
            if acquired:
                self.state_lock.release()

        # Filesystem/environment probes are deliberately outside state_lock.
        try:
            history_bytes = self.stock_history_path.stat().st_size if self.stock_history_path.exists() else 0
        except OSError:
            history_bytes = 0
        runtime["stockHistoryFileBytes"] = history_bytes
        runtime["cliFound"] = self.cli_exists()
        runtime["telegramTokenReady"] = bool(os.environ.get(
            str(settings.get("notifications", {}).get("telegramTokenEnv", "KSC_TELEGRAM_BOT_TOKEN"))
        ))

        currency = str(budget_policy.get("currency", "EUR") or "EUR").upper()
        baseline = max(0.0, float(budget_policy.get("baselineReserved", 0) or 0))
        ledger_reserved = sum(
            max(0.0, float(x.get("reservedAmount", 0) or 0))
            for x in budget_ledger
            if str(x.get("currency", "")).upper() == currency
        )
        foreign = sum(
            1 for x in budget_ledger
            if x.get("currency") and str(x.get("currency")).upper() != currency
        )
        used = round(baseline + ledger_reserved, 2)
        limit = max(0.0, float(budget_policy.get("totalLimit", 0) or 0))
        budget = {
            "enabled": bool(budget_policy.get("enabled")),
            "currency": currency,
            "totalLimit": limit,
            "baselineReserved": round(baseline, 2),
            "ledgerReserved": round(ledger_reserved, 2),
            "usedReserved": used,
            "remaining": None if limit <= 0 else round(max(0.0, limit - used), 2),
            "foreignEntryCount": foreign,
            "entries": list(reversed(budget_ledger[-20:])),
        }
        result = {
            "version": APP_VERSION,
            "stateRevision": revision,
            "demo": self.demo,
            "light": True,
            "settings": settings,
            "targets": targets,
            "budget": budget,
            "notifications": notifications,
            "runtime": runtime,
        }
        self.light_snapshot_cache = result
        return result

    def health_status(self) -> dict[str, Any]:
        age_ms = None
        if self.snapshot_cache is not None and self.snapshot_cache_at > 0:
            age_ms = round(max(0.0, (time.monotonic() - self.snapshot_cache_at) * 1000.0), 1)
        return {
            "ok": True,
            "version": APP_VERSION,
            "snapshotBuilding": bool(self.snapshot_building),
            "snapshotAgeMs": age_ms,
            "snapshotLastBuildMs": self.snapshot_last_build_ms,
            "stateRevision": int(self.snapshot_generation),
            "snapshotRevision": int(self.snapshot_cache_generation),
            "workerAlive": bool(self.worker_thread and self.worker_thread.is_alive()),
            "workerStartedAt": self.worker_started_at,
            "workerLastHeartbeatAt": self.worker_last_heartbeat_at,
            "workerRestartCount": int(self.worker_restart_count),
            "workerLastError": self.worker_last_error,
            "storageWritable": bool(self.storage_writable),
            "storageError": self.storage_error,
            "storageDegradedAt": self.storage_degraded_at,
            "storageRecoveredAt": self.storage_recovered_at,
            "storageFailureCount": int(self.storage_failure_count),
            "storageAutoOrderDisarmed": bool(self.storage_autoorder_disarmed),
            "storageLastProbeAt": self.storage_last_probe_at,
            "pythonBits": int(PYTHON_BITS),
            "memoryDegraded": bool(self.memory_degraded),
            "memoryError": self.memory_error,
            "memoryDegradedAt": self.memory_degraded_at,
            "memoryFailureCount": int(self.memory_failure_count),
            "memoryAutoOrderDisarmed": bool(self.memory_autoorder_disarmed),
            "stockHistoryFileBytes": self.stock_history_path.stat().st_size if self.stock_history_path.exists() else 0,
            "stockHistoryCacheEntries": len(self._stock_history_cache),
            "cliFound": self.cli_exists(),
            "cliCapabilities": dict(self.cli_capabilities or {"status": "not_probed"}),
        }

    def start_worker(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            return
        self.worker_thread = threading.Thread(target=self._worker_supervisor_loop, name="stock-worker", daemon=True)
        self.worker_thread.start()

    def _worker_supervisor_loop(self) -> None:
        self.worker_started_at = now_iso()
        while not self.stop_event.is_set():
            try:
                self._worker_loop()
                if self.stop_event.is_set():
                    break
                raise RuntimeError("stock worker loop returned unexpectedly")
            except Exception as e:
                self.worker_restart_count += 1
                self._handle_runtime_exception(e, "stock-worker supervisor")
                self.stop_event.wait(2.0 if not self.storage_writable else 1.0)

    def _worker_loop(self) -> None:
        next_catalog = 0.0
        next_poll = 0.0
        last_heartbeat = time.monotonic()
        while not self.stop_event.is_set():
            self.worker_last_heartbeat_at = now_iso()
            if not self.storage_writable:
                if not self._probe_storage_recovery():
                    self.stop_event.wait(2.0)
                    continue
                next_catalog = 0.0
                next_poll = 0.0
            now = time.monotonic()
            selected_products = normalize_product_families(self.settings.get("productFamilies"))
            any_catalog_ready = bool(self.catalog) or any(
                bool(self.product_catalogs.get(family))
                for family in selected_products if family != "eco"
            )
            if self.catalog_refresh_event.is_set() or now >= next_catalog or not any_catalog_ready:
                self.catalog_refresh_event.clear()
                self.refresh_catalog()
                next_catalog = time.monotonic() + int(self.settings.get("catalogRefreshSeconds", 900))

            if self.force_poll_event.is_set() or now >= next_poll:
                self.force_poll_event.clear()
                with self.state_lock:
                    tids = [
                        tid for tid, _ in sorted(
                            ((tid, t) for tid, t in self.targets.items() if t.get("watch")),
                            key=lambda item: (
                                1 if item[1].get("autoOrder") else 0,
                                int(item[1].get("orderPriority", 50)),
                            ),
                            reverse=True,
                        )
                    ]
                for tid in tids:
                    if self.stop_event.is_set():
                        break
                    try:
                        self.poll_target(tid)
                    except Exception as e:
                        self._handle_runtime_exception(e, f"poll target {tid}")
                        if not self.storage_writable:
                            break
                if self.storage_writable:
                    self.last_poll_at = now_iso()
                next_poll = time.monotonic() + int(self.settings.get("pollIntervalSeconds", 30))

            heartbeat_hours = float(self.settings.get("notifications", {}).get("heartbeatHours", 6) or 0)
            if heartbeat_hours > 0 and now - last_heartbeat >= max(60.0, heartbeat_hours * 3600.0):
                watched = sum(1 for t in self.targets.values() if t.get("watch"))
                armed = bool(self.settings.get("autoOrderArmed"))
                self.log_event("HEARTBEAT", note=f"运行正常 · watched={watched} · autoOrderArmed={armed}")
                last_heartbeat = now
            elif heartbeat_hours <= 0:
                last_heartbeat = now

            self.stop_event.wait(0.5)


def _parse_event_datetime(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except Exception:
        return None


def _safe_event_epoch(value: Any) -> float:
    dt = _parse_event_datetime(value)
    if dt is None:
        return 0.0
    try:
        return dt.timestamp()
    except Exception:
        return 0.0


def _normalize_history_dcs(value: Any) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").split(",")
    return list(dict.fromkeys(str(x).strip().lower() for x in raw if str(x).strip()))


def _poll_seconds(value: Any) -> int | None:
    try:
        n = int(value)
        return n if n > 0 else None
    except Exception:
        return None


def _stock_record_key(rec: dict[str, Any]) -> str:
    dcs = ",".join(_normalize_history_dcs(rec.get("datacenters")))
    raw = "\x1f".join([
        str(rec.get("time", "")).strip(),
        str(rec.get("event", "")).strip().upper(),
        str(rec.get("targetId", "")).strip(),
        dcs,
        str(rec.get("note", "")).strip(),
    ])
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def build_stock_episodes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert stock transition observations into detection windows.

    A repeated AVAILABLE while an episode is already open is treated as a
    resumption after a transient error, not a new restock. Orphan SOLD_OUT rows
    (common when a watcher starts while already unavailable) are ignored.
    """
    ordered = sorted(records, key=lambda x: _safe_event_epoch(x.get("time")))
    open_by_target: dict[str, dict[str, Any]] = {}
    episodes: list[dict[str, Any]] = []

    for rec in ordered:
        event = str(rec.get("event", "")).upper()
        target_id = str(rec.get("targetId", "")).strip()
        if event == "SESSION_START":
            when = str(rec.get("time", ""))
            epoch = _safe_event_epoch(when)
            if epoch > 0:
                for current in open_by_target.values():
                    current["continuityUncertain"] = True
                    current.setdefault("sessionBreaks", []).append({"time": when, "sessionId": str(rec.get("sessionId", ""))})
            continue
        if not target_id or event not in {"AVAILABLE", "SOLD_OUT", "DC_CHANGE"}:
            continue
        when = str(rec.get("time", ""))
        epoch = _safe_event_epoch(when)
        if epoch <= 0:
            continue
        dcs = _normalize_history_dcs(rec.get("datacenters"))
        poll = _poll_seconds(rec.get("pollIntervalSeconds"))
        current = open_by_target.get(target_id)

        if event == "AVAILABLE":
            if current is not None:
                current["availableDetections"] = int(current.get("availableDetections", 1)) + 1
                current["lastObservation"] = when
                current["datacenters"] = list(dict.fromkeys(current.get("datacenters", []) + dcs))
                continue
            ep = {
                "targetId": target_id,
                "start": when,
                "startEpoch": epoch,
                "end": None,
                "endEpoch": None,
                "closed": False,
                "observedSeconds": None,
                "datacenters": list(dcs),
                "startDatacenters": list(dcs),
                "startPollSeconds": poll,
                "endPollSeconds": None,
                "uncertaintyMinusSeconds": None,
                "uncertaintyPlusSeconds": poll,
                "availableDetections": 1,
                "dcTransitions": [],
                "continuityUncertain": False,
                "sessionBreaks": [],
                "lastObservation": when,
            }
            open_by_target[target_id] = ep
            episodes.append(ep)
            continue

        if event == "DC_CHANGE":
            if current is None:
                continue
            current["datacenters"] = list(dict.fromkeys(current.get("datacenters", []) + dcs))
            current["dcTransitions"].append({"time": when, "datacenters": list(dcs), "note": str(rec.get("note", ""))})
            current["lastObservation"] = when
            continue

        if event == "SOLD_OUT":
            if current is None:
                continue
            current["end"] = when
            current["endEpoch"] = epoch
            current["closed"] = True
            current["observedSeconds"] = max(0, int(round(epoch - float(current.get("startEpoch", epoch)))))
            current["endPollSeconds"] = poll
            current["uncertaintyMinusSeconds"] = poll
            current["uncertaintyPlusSeconds"] = current.get("startPollSeconds")
            current["lastObservation"] = when
            open_by_target.pop(target_id, None)

    return episodes


def simulation_budget_reserve(target: dict[str, Any], budget_policy: dict[str, Any], currency: str) -> float | None:
    override = max(0.0, float(target.get("budgetReserveOverride", 0) or 0))
    if override > 0:
        return round(override, 2)
    prior = max(0.0, float(target.get("budgetReserveAmount", 0) or 0))
    prior_currency = str(target.get("budgetCurrency", "") or "").upper()
    if prior > 0 and (not prior_currency or prior_currency == currency):
        return round(prior, 2)
    resolved = max(0.0, float(target.get("resolvedCheckoutEstimateAmount", target.get("resolvedPriceAmount", 0)) or 0))
    resolved_currency = str(target.get("resolvedCheckoutEstimateCurrency", target.get("resolvedPriceCurrency", "")) or "").upper()
    if resolved > 0 and (not resolved_currency or resolved_currency == currency):
        return compute_budget_reserve(
            resolved,
            float(budget_policy.get("bufferPercent", 0) or 0),
            float(budget_policy.get("bufferFixed", 0) or 0),
            0,
        )
    return None


def first_poll_hit(segments: list[tuple[float, float]], interval_seconds: int, phase_seconds: int) -> float | None:
    interval = max(1.0, float(interval_seconds))
    phase = float(phase_seconds) % interval
    best = None
    for a, b in segments:
        a, b = float(a), float(b)
        if b <= a:
            continue
        k = math.ceil((a - phase) / interval)
        t = phase + k * interval
        if t < b - 1e-9:
            best = t if best is None else min(best, t)
    return best


def normalize_replay_dc_strategy(strategy: dict[str, Any], known_dcs: list[str]) -> dict[str, Any]:
    mode = str(strategy.get("mode", "any") or "any").lower()
    if mode not in {"any", "fixed", "whitelist", "priority", "exclude"}:
        mode = "any"
    selected = list(dict.fromkeys(str(x).lower().strip() for x in strategy.get("selected", []) if str(x).strip()))
    priority = list(dict.fromkeys(str(x).lower().strip() for x in strategy.get("priority", []) if str(x).strip()))
    priority += [x for x in known_dcs if x not in priority]
    fallback = str(strategy.get("fallback", "wait") or "wait").lower()
    if fallback not in {"wait", "any"}:
        fallback = "wait"
    return {
        "mode": mode,
        "fixed": str(strategy.get("fixed", "") or "").lower().strip(),
        "selected": selected,
        "priority": priority,
        "fallback": fallback,
    }


def replay_dc_matches(dcs: list[str], strategy: dict[str, Any]) -> bool:
    av = [str(x).lower() for x in dcs if str(x).strip()]
    if not av:
        return str(strategy.get("mode", "any")) == "any"
    mode = str(strategy.get("mode", "any"))
    selected = [str(x).lower() for x in strategy.get("selected", [])]
    fixed = str(strategy.get("fixed", "")).lower()
    fallback = str(strategy.get("fallback", "wait"))
    if mode == "any":
        return True
    if mode == "fixed":
        return fixed in av
    if mode == "exclude":
        return any(x not in selected for x in av)
    if mode in {"whitelist", "priority"}:
        if any(x in selected for x in av):
            return True
        return fallback == "any"
    return False


def _episode_dc_segments(ep: dict[str, Any]) -> list[tuple[float, float, list[str]]]:
    start = float(ep.get("startEpoch", 0) or 0)
    end = float(ep.get("endEpoch", 0) or 0)
    if start <= 0 or end <= start:
        return []
    current = list(ep.get("startDatacenters", []) or [])
    if not current:
        current = list(ep.get("datacenters", []) or [])
    transitions = []
    for row in ep.get("dcTransitions", []) or []:
        t = _safe_event_epoch(row.get("time"))
        if start < t < end:
            transitions.append((t, list(row.get("datacenters", []) or [])))
    transitions.sort(key=lambda x: x[0])
    out: list[tuple[float, float, list[str]]] = []
    cursor = start
    for t, dcs in transitions:
        if t > cursor:
            out.append((cursor, t, list(current)))
        current = list(dcs)
        cursor = t
    if end > cursor:
        out.append((cursor, end, list(current)))
    return out


def _clip_segments(segments: list[tuple[float, float]], start: float, end: float) -> list[tuple[float, float]]:
    out = []
    for a, b in segments:
        x, y = max(float(a), start), min(float(b), end)
        if y > x:
            out.append((x, y))
    return out


def build_replay_episode(ep: dict[str, Any], strategy: dict[str, Any]) -> dict[str, Any]:
    start = float(ep.get("startEpoch", 0) or 0)
    end = float(ep.get("endEpoch", 0) or 0)
    timeline = _episode_dc_segments(ep)
    dcs_union = list(ep.get("datacenters", []) or [])
    dc_unknown = not dcs_union and not any(seg[2] for seg in timeline)

    eligible_segments = [(a, b) for a, b, dcs in timeline if replay_dc_matches(dcs, strategy)]
    if not timeline and start > 0 and end > start:
        # Legacy history may lack a DC transition timeline. For 'any' the window
        # is still known to have existed; for DC-specific modes use union evidence.
        if str(strategy.get("mode", "any")) == "any" or (dcs_union and replay_dc_matches(dcs_union, strategy)):
            eligible_segments = [(start, end)]
    dc_eligible = bool(eligible_segments)

    start_poll = _poll_seconds(ep.get("startPollSeconds"))
    end_poll = _poll_seconds(ep.get("endPollSeconds"))
    bounds_known = start_poll is not None and end_poll is not None
    lower_segments = list(eligible_segments)
    upper_segments = list(eligible_segments)
    if bounds_known:
        conservative_end = max(start, end - float(end_poll))
        lower_segments = _clip_segments(eligible_segments, start, conservative_end)
        optimistic_start = start - float(start_poll)
        upper_segments = list(eligible_segments)
        # The pre-detection extension inherits the initial observed DC set.
        initial_dcs = list(ep.get("startDatacenters", []) or dcs_union)
        if replay_dc_matches(initial_dcs, strategy) or str(strategy.get("mode", "any")) == "any":
            upper_segments.append((optimistic_start, start))
        upper_segments.sort(key=lambda x: x[0])

    return {
        "start": ep.get("start"), "end": ep.get("end"),
        "observedSeconds": ep.get("observedSeconds"),
        "datacenters": dcs_union,
        "dcUnknown": dc_unknown, "dcEligible": dc_eligible,
        "nominalSegments": eligible_segments,
        "lowerSegments": lower_segments,
        "upperSegments": upper_segments,
        "boundsKnown": bounds_known,
        "startPollSeconds": start_poll, "endPollSeconds": end_poll,
    }


def _merge_linear_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    rows = sorted((float(a), float(b)) for a, b in intervals if float(b) > float(a))
    if not rows:
        return []
    out = [rows[0]]
    for a, b in rows[1:]:
        pa, pb = out[-1]
        if a <= pb:
            out[-1] = (pa, max(pb, b))
        else:
            out.append((a, b))
    return out


def phase_capture_probability(segments: list[tuple[float, float]], interval_seconds: int) -> float:
    """Exact fraction of polling phases that hit >=1 segment for fixed cadence.

    Phase is uniformly distributed in [0, interval). Each availability segment
    maps to an arc on that phase circle. The union of arcs gives the fraction of
    all possible schedule phases that would observe at least one available point.
    """
    interval = max(1.0, float(interval_seconds))
    arcs: list[tuple[float, float]] = []
    for a, b in segments:
        a, b = float(a), float(b)
        if b <= a:
            continue
        length = b - a
        if length >= interval:
            return 1.0
        start_mod = a % interval
        end_mod = start_mod + length
        if end_mod <= interval:
            arcs.append((start_mod, end_mod))
        else:
            arcs.append((start_mod, interval))
            arcs.append((0.0, end_mod - interval))
    merged = _merge_linear_intervals(arcs)
    covered = sum(b - a for a, b in merged)
    return max(0.0, min(1.0, covered / interval))


def choose_replay_interval(
    rows: list[dict[str, Any]], retain_percent: float = 95.0, max_calls_per_day: int = 0
) -> dict[str, Any] | None:
    if not rows:
        return None
    allowed = [r for r in rows if max_calls_per_day <= 0 or int(r.get("callsPerDayPerTarget", 0)) <= max_calls_per_day]
    if not allowed:
        return {
            "intervalSeconds": None,
            "reason": "No tested interval satisfies the max calls/day limit.",
            "targetCaptureRatePercent": None,
        }
    best = max(float(r.get("nominalCaptureRatePercent", 0) or 0) for r in allowed)
    threshold = best * max(0.0, min(1.0, float(retain_percent) / 100.0))
    candidates = [r for r in allowed if float(r.get("nominalCaptureRatePercent", 0) or 0) + 1e-9 >= threshold]
    chosen = max(candidates, key=lambda r: int(r.get("intervalSeconds", 0))) if candidates else max(allowed, key=lambda r: float(r.get("nominalCaptureRatePercent", 0) or 0))
    return {
        "intervalSeconds": int(chosen.get("intervalSeconds")),
        "nominalCaptureRatePercent": float(chosen.get("nominalCaptureRatePercent", 0) or 0),
        "callsPerDayPerTarget": int(chosen.get("callsPerDayPerTarget", 0) or 0),
        "bestNominalCaptureRatePercent": round(best, 1),
        "targetCaptureRatePercent": round(threshold, 1),
        "retainPercent": float(retain_percent),
        "reason": f"Slowest tested interval retaining at least {float(retain_percent):.1f}% of the best nominal capture rate within the call limit.",
    }


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def _utc_slot(epoch: float) -> tuple[int, int]:
    dt = datetime.fromtimestamp(float(epoch), timezone.utc)
    return dt.weekday(), dt.hour


def _circular_distance(a: int, b: int, period: int) -> int:
    d = abs(int(a) - int(b))
    return min(d, period - d)


def _slot_density(
    episodes: list[dict[str, Any]], query_epoch: float, now_epoch: float, half_life_days: float
) -> float:
    qwd, qhr = _utc_slot(query_epoch)
    total = 0.0
    for ep in episodes:
        start = float(ep.get("startEpoch", 0) or 0)
        if start <= 0:
            continue
        wd, hr = _utc_slot(start)
        hour_dist = _circular_distance(hr, qhr, 24)
        day_dist = _circular_distance(wd, qwd, 7)
        hour_kernel = math.exp(-0.5 * (hour_dist / 1.6) ** 2)
        day_kernel = math.exp(-0.5 * (day_dist / 1.15) ** 2)
        age_days = max(0.0, (now_epoch - start) / 86400.0)
        recency = math.exp(-math.log(2.0) * age_days / max(1.0, half_life_days))
        total += hour_kernel * day_kernel * recency
    return total


def _slot_peak_density(episodes: list[dict[str, Any]], now_epoch: float, half_life_days: float) -> float:
    if not episodes:
        return 0.0
    base_dt = datetime.fromtimestamp(now_epoch, timezone.utc)
    monday = now_epoch - (base_dt.weekday() * 24 + base_dt.hour) * 3600
    strongest = 0.0
    for wd in range(7):
        for hr in range(24):
            strongest = max(strongest, _slot_density(episodes, monday + (wd * 24 + hr) * 3600, now_epoch, half_life_days))
    return strongest


def _normalized_slot_score(
    episodes: list[dict[str, Any]], query_epoch: float, now_epoch: float, half_life_days: float,
    strongest: float | None = None
) -> float:
    if not episodes:
        return 0.0
    current = _slot_density(episodes, query_epoch, now_epoch, half_life_days)
    peak = _slot_peak_density(episodes, now_epoch, half_life_days) if strongest is None else strongest
    return round(100.0 * current / peak, 1) if peak > 0 else 0.0


def _cadence_stats(episodes: list[dict[str, Any]], query_epoch: float) -> tuple[float, float | None, float | None, int]:
    starts = sorted(float(e.get("startEpoch", 0) or 0) for e in episodes if float(e.get("startEpoch", 0) or 0) > 0)
    gaps = [b - a for a, b in zip(starts, starts[1:]) if b - a >= 60]
    last_start = starts[-1] if starts else None
    elapsed = max(0.0, query_epoch - last_start) if last_start is not None else None
    if not gaps or elapsed is None:
        return 50.0, (statistics.median(gaps) if gaps else None), elapsed, len(gaps)
    median_gap = float(statistics.median(gaps))
    if median_gap <= 0:
        return 50.0, median_gap, elapsed, len(gaps)
    return round(_clamp(100.0 * elapsed / median_gap), 1), median_gap, elapsed, len(gaps)


def _capture_margin_score(episodes: list[dict[str, Any]], poll_seconds: int) -> tuple[float, float | None, int]:
    durations = [
        float(e.get("observedSeconds")) for e in episodes
        if e.get("closed") and e.get("observedSeconds") is not None and not e.get("continuityUncertain")
    ]
    if not durations:
        return 50.0, None, 0
    median_duration = float(statistics.median(durations))
    ratio = median_duration / max(1.0, float(poll_seconds))
    score = 100.0 * (1.0 - math.exp(-ratio / 3.0))
    return round(_clamp(score), 1), median_duration, len(durations)


def _prediction_confidence(episode_count: int, gap_count: int, duration_count: int, continuity_good: int) -> float:
    if episode_count <= 0:
        return 0.0
    sample = 1.0 - math.exp(-episode_count / 8.0)
    gap_factor = 0.55 + 0.45 * min(1.0, gap_count / 5.0)
    duration_factor = 0.70 + 0.30 * min(1.0, duration_count / 5.0)
    continuity_factor = 0.70 + 0.30 * (continuity_good / max(1, episode_count))
    return _clamp(100.0 * sample * gap_factor * duration_factor * continuity_factor)


def build_watch_prediction(
    episodes: list[dict[str, Any]], now_epoch: float, current_poll_seconds: int,
    half_life_days: float, dc_fit_score: float = 100.0, horizon_hours: int = 24
) -> dict[str, Any]:
    episodes = sorted(episodes, key=lambda e: float(e.get("startEpoch", 0) or 0))
    if not episodes:
        return {
            "watchIndex": 0.0, "confidence": 0.0, "band": "样本不足",
            "components": {"slotActivity": 0.0, "cadenceDue": 0.0, "dcFit": dc_fit_score, "captureMargin": 0.0},
            "forecast": [], "nextPeak": None, "sampleCount": 0,
        }

    continuity_good = sum(1 for e in episodes if not e.get("continuityUncertain"))
    capture_score, median_duration, duration_count = _capture_margin_score(episodes, current_poll_seconds)
    cadence_score, median_gap, elapsed, gap_count = _cadence_stats(episodes, now_epoch)
    confidence = _prediction_confidence(len(episodes), gap_count, duration_count, continuity_good)
    slot_peak = _slot_peak_density(episodes, now_epoch, half_life_days)

    def score_at(epoch: float) -> tuple[float, dict[str, float]]:
        slot = _normalized_slot_score(episodes, epoch, now_epoch, half_life_days, slot_peak)
        cadence, _, _, _ = _cadence_stats(episodes, epoch)
        components = {
            "slotActivity": round(slot, 1),
            "cadenceDue": round(cadence, 1),
            "dcFit": round(_clamp(dc_fit_score), 1),
            "captureMargin": round(capture_score, 1),
        }
        raw = (
            0.40 * components["slotActivity"] + 0.30 * components["cadenceDue"] +
            0.15 * components["dcFit"] + 0.15 * components["captureMargin"]
        )
        conf = confidence / 100.0
        index = _clamp(raw * (0.35 + 0.65 * conf))
        return round(index, 1), components

    watch_index, current_components = score_at(now_epoch)
    forecast = []
    for offset in range(max(1, min(72, int(horizon_hours)))):
        epoch = now_epoch + offset * 3600
        idx, comps = score_at(epoch)
        forecast.append({
            "offsetHours": offset,
            "epoch": int(epoch),
            "timeUtc": datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="minutes"),
            "watchIndex": idx,
            "slotActivity": comps["slotActivity"],
            "cadenceDue": comps["cadenceDue"],
        })
    peak = max(forecast, key=lambda x: (float(x.get("watchIndex", 0)), -int(x.get("offsetHours", 0)))) if forecast else None

    if confidence < 25:
        band = "样本不足"
    elif watch_index >= 75:
        band = "高"
    elif watch_index >= 55:
        band = "中高"
    elif watch_index >= 35:
        band = "中"
    else:
        band = "低"

    return {
        "watchIndex": watch_index,
        "confidence": round(confidence, 1),
        "band": band,
        "components": current_components,
        "sampleCount": len(episodes),
        "gapCount": gap_count,
        "durationSampleCount": duration_count,
        "medianGapSeconds": round(median_gap, 1) if median_gap is not None else None,
        "elapsedSinceLastStartSeconds": round(elapsed, 1) if elapsed is not None else None,
        "medianObservedSeconds": round(median_duration, 1) if median_duration is not None else None,
        "halfLifeDays": round(float(half_life_days), 1),
        "weights": {"slotActivity": 0.40, "cadenceDue": 0.30, "dcFit": 0.15, "captureMargin": 0.15},
        "forecast": forecast,
        "nextPeak": peak,
    }


def parse_upstream_semver(text: str) -> tuple[int, int, int] | None:
    value = str(text or "")
    m = re.search(r"(?i)\bversion\s+v?(\d+)\.(\d+)\.(\d+)\b", value)
    if not m:
        m = re.search(r"(?i)(?<![A-Za-z0-9])v?(\d+)\.(\d+)\.(\d+)(?![A-Za-z0-9])", value)
    if not m:
        return None
    return tuple(int(m.group(i)) for i in (1, 2, 3))


def parse_required_configurations_output(text: str) -> dict[str, list[str]]:
    """Parse `order --list-configurations` output.

    Upstream also prints cart progress lines containing '=' (for example
    `> cart created id=...`), so only accept plain label=value rows.
    """
    rows: dict[str, list[str]] = {}
    for line in text.splitlines():
        s = line.strip()
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_.-]*)=(.+)", s)
        if not m:
            continue
        label, value = m.group(1), m.group(2).strip()
        if not value:
            continue
        bucket = rows.setdefault(label, [])
        if value not in bucket:
            bucket.append(value)
    return rows


def parse_list_output(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("plancode") or set(s) <= {"-", " "}:
            continue
        parts = re.split(r"\s{2,}", s)
        if len(parts) < 5:
            continue
        plan_code, category, name = parts[0], parts[1], parts[2]
        m = re.match(r"([0-9]+(?:\.[0-9]+)?)\s+([A-Z]{3})$", parts[3].strip())
        if not m:
            continue
        status = parts[4].strip().lower()
        dcs = split_dcs(parts[5] if len(parts) > 5 else "")
        rows.append({
            "planCode": plan_code,
            "category": category,
            "name": name,
            "price": float(m.group(1)),
            "currency": m.group(2),
            "status": status,
            "datacenters": dcs,
        })
    return rows


def parse_check_output(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("plancode") or set(s) <= {"-", " "}:
            continue
        parts = re.split(r"\s{2,}", s)
        if len(parts) < 4:
            continue
        status = parts[3].strip().lower()
        if status not in {"available", "unavailable"}:
            continue
        rows.append({
            "planCode": parts[0].strip(),
            "memory": parts[1].strip(),
            "storage": parts[2].strip(),
            "status": status,
            "datacenters": split_dcs(parts[4] if len(parts) >= 5 else ""),
        })
    return rows


def parse_catalog_options_output(text: str) -> dict[str, list[dict[str, Any]]]:
    """Parse `check --list-options` robustly even when description is empty.

    kimsufi-notifier prints: option<TAB>description<TAB>default.  With an empty
    description, tabwriter collapses the visible output to effectively two
    fields: `option ... true`.  Older parsers treated `true` as the description
    and silently set default=False.  Parse the trailing boolean first.
    """
    families: dict[str, list[dict[str, Any]]] = {}
    for line in text.splitlines():
        s = line.rstrip()
        stripped = s.strip()
        if not stripped or stripped.lower().startswith("option") or set(stripped) <= {"-", " "}:
            continue

        # The final column is always the boolean `default`.  Detect it from the
        # right so an empty description does not shift columns.
        m_default = re.search(r"(?:\t+|\s{2,})(true|false)\s*$", s, re.IGNORECASE)
        if m_default:
            default = m_default.group(1).lower() == "true"
            left = s[:m_default.start()].rstrip()
        else:
            # Fallback for unusual rendering with a single space before bool.
            m_default = re.search(r"\s+(true|false)\s*$", s, re.IGNORECASE)
            if not m_default:
                continue
            default = m_default.group(1).lower() == "true"
            left = s[:m_default.start()].rstrip()

        parts = re.split(r"\t+|\s{2,}", left, maxsplit=1)
        option_token = parts[0].strip() if parts else ""
        description = parts[1].strip() if len(parts) >= 2 else ""
        if "=" not in option_token:
            continue
        family, value = option_token.split("=", 1)
        family, value = family.strip(), value.strip()
        if not family or not value:
            continue
        families.setdefault(family, []).append({
            "value": value,
            "description": description,
            "default": default,
        })
    return families

def catalog_option_variants(plan_code: str, families: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    memories = [x.get("value", "") for x in families.get("memory", [])] or [""]
    storages = [x.get("value", "") for x in families.get("storage", [])] or [""]
    rows: list[dict[str, Any]] = []
    for memory in memories:
        for storage in storages:
            rows.append({"planCode": plan_code, "memory": memory, "storage": storage, "status": "unavailable", "datacenters": []})
    return rows


def parse_order_options_output(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("item-option") or set(s) <= {"-", " "}:
            continue
        parts = re.split(r"\s{2,}|\t+", s, maxsplit=2)
        if len(parts) < 2 or "=" not in parts[0]:
            continue
        family, plan_code = parts[0].split("=", 1)
        price = parts[2].strip() if len(parts) >= 3 else ""
        price_known = bool(price)
        amount, currency = parse_money_text(price) if price_known else (None, "")
        rows.append({
            "family": family.strip(), "planCode": plan_code.strip(),
            "name": parts[1].strip(), "price": price, "amount": amount, "currency": currency,
            "priceKnown": price_known,
        })
    return rows


def _normalize_option_text(value: str) -> str:
    s = str(value or "").lower().replace("×", "x")
    s = s.replace("_", "-")
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9.+-]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s


def _plan_suffix_candidates(plan_code: str) -> list[str]:
    plan = _normalize_option_text(plan_code)
    out = []
    if plan:
        out.append(plan)
        out.append(re.sub(r"-v\d+$", "", plan))
    # Keep stable order, remove empties/duplicates.
    return [x for i, x in enumerate(out) if x and x not in out[:i]]


def _strip_known_plan_suffix(value: str, plan_code: str) -> str:
    s = _normalize_option_text(value)
    for suffix in sorted(_plan_suffix_candidates(plan_code), key=len, reverse=True):
        if s.endswith("-" + suffix):
            return s[:-(len(suffix) + 1)]
    return s


def _memory_signature(value: str) -> dict[str, Any]:
    s = _normalize_option_text(value)
    gb = None
    speed = None
    m = re.search(r"(?:ram-)?(\d{1,4})g(?:b)?(?:-|$)", s)
    if not m:
        m = re.search(r"(\d{1,4})-?gb(?:-|$)", s)
    if m:
        gb = int(m.group(1))
    # Prefer explicit MHz; then a 4-digit DDR-ish token.
    m = re.search(r"(\d{3,5})-?mhz", s)
    if not m:
        nums = [int(x) for x in re.findall(r"(?:^|-)(\d{4})(?:-|$)", s)]
        plausible = [x for x in nums if 1000 <= x <= 10000]
        if plausible:
            speed = plausible[-1]
    else:
        speed = int(m.group(1))
    ecc = None
    if "noecc" in s or "non-ecc" in s or "nonecc" in s:
        ecc = False
    elif re.search(r"(?:^|-)ecc(?:-|$)", s):
        ecc = True
    return {"gb": gb, "speed": speed, "ecc": ecc, "text": s}


def _storage_groups(value: str) -> list[dict[str, Any]]:
    s = _normalize_option_text(value)
    # Human labels often normalize to forms like '2-x-4-tb-sata-hdd'.
    # Collapse the separator around x so the compact and human parsers share one grammar.
    s = re.sub(r'(\d+)-x-(\d)', r'\1x\2', s)
    groups: list[dict[str, Any]] = []

    # Compact OVH tokens: 2x4000sa, 2x500nvme, 4x960ssd, etc.
    for m in re.finditer(r"(\d+)x(\d+)(nvme|ssd|sas|sa)(?:-|$)", s):
        count, size, kind = int(m.group(1)), int(m.group(2)), m.group(3)
        media = "nvme" if kind == "nvme" else ("ssd" if kind == "ssd" else ("sas" if kind == "sas" else "hdd"))
        groups.append({"count": count, "gb": size, "media": media})

    # Human text after normalization: 2x4-tb-sata-hdd / 2x500-gb-nvme
    human_pat = re.compile(
        r"(\d+)x(\d+(?:\.\d+)?)-(tb|gb)(?:-[a-z0-9]+){0,3}?-(nvme|ssd|sata|hdd|sas)(?:-|$)"
    )
    for m in human_pat.finditer(s):
        count = int(m.group(1))
        size = float(m.group(2))
        unit = m.group(3)
        media_raw = m.group(4)
        gb = int(round(size * 1000)) if unit == "tb" else int(round(size))
        media = "nvme" if media_raw == "nvme" else ("ssd" if media_raw == "ssd" else ("sas" if media_raw == "sas" else "hdd"))
        cand = {"count": count, "gb": gb, "media": media}
        if cand not in groups:
            groups.append(cand)

    return groups


def _capacity_close(a: int | None, b: int | None) -> bool:
    if a is None or b is None:
        return False
    if a == b:
        return True
    # Marketing TB vs decimal GB / near-capacity naming.
    common = {(4000, 4096), (2000, 2048), (1000, 1024), (500, 512)}
    if (a, b) in common or (b, a) in common:
        return True
    return abs(a - b) <= max(10, int(max(a, b) * 0.03))


def _semantic_option_score(
    family: str, generic_value: str, option: dict[str, Any], plan_code: str
) -> tuple[float, list[str]]:
    family = str(family or "")
    generic = _normalize_option_text(generic_value)
    raw_plan = _normalize_option_text(option.get("planCode", ""))
    name = _normalize_option_text(option.get("name", ""))
    combined = "-".join(x for x in (raw_plan, name) if x)
    reasons: list[str] = []
    score = 0.0

    if family == "memory":
        want = _memory_signature(generic)
        got_plan = _memory_signature(_strip_known_plan_suffix(raw_plan, plan_code))
        got_name = _memory_signature(name)
        # Merge candidate facts, preferring planCode then human name.
        got = {
            "gb": got_plan["gb"] if got_plan["gb"] is not None else got_name["gb"],
            "speed": got_plan["speed"] if got_plan["speed"] is not None else got_name["speed"],
            "ecc": got_plan["ecc"] if got_plan["ecc"] is not None else got_name["ecc"],
        }
        if want["gb"] is not None and got["gb"] == want["gb"]:
            score += 100
            reasons.append("memory_gb")
        elif want["gb"] is not None:
            return -1000.0, ["memory_gb_mismatch"]
        if want["ecc"] is not None and got["ecc"] is not None:
            if want["ecc"] == got["ecc"]:
                score += 20
                reasons.append("ecc")
            else:
                score -= 35
                reasons.append("ecc_mismatch")
        if want["speed"] is not None and got["speed"] is not None:
            if want["speed"] == got["speed"]:
                score += 18
                reasons.append("speed")
            else:
                # Speed naming can differ between catalog/option generations.
                score -= min(12, abs(want["speed"] - got["speed"]) / 200.0)
                reasons.append("speed_diff")
        if generic and generic in combined:
            score += 40
            reasons.append("token_contains")

    elif family == "storage":
        want = _storage_groups(generic)
        got = _storage_groups(_strip_known_plan_suffix(raw_plan, plan_code) + "-" + name)
        if not want:
            return -1000.0, ["storage_signature_missing"]
        used = set()
        matched = 0
        for wg in want:
            best = None
            best_score = -1
            for i, gg in enumerate(got):
                if i in used:
                    continue
                s = 0
                if wg["media"] == gg["media"]:
                    s += 50
                elif {wg["media"], gg["media"]} <= {"hdd", "sas"}:
                    s += 25
                else:
                    continue
                if wg["count"] == gg["count"]:
                    s += 30
                else:
                    continue
                if _capacity_close(wg["gb"], gg["gb"]):
                    s += 50
                else:
                    continue
                if s > best_score:
                    best_score = s
                    best = i
            if best is not None:
                used.add(best)
                score += best_score
                matched += 1
        if matched != len(want):
            return -1000.0, [f"storage_groups_{matched}/{len(want)}"]
        reasons.append("storage_signature")
        if generic and generic in combined:
            score += 40
            reasons.append("token_contains")
    else:
        if generic and generic in combined:
            score += 80
            reasons.append("generic_contains")

    return score, reasons


def _family_alias_kind(value: str) -> str:
    f = _normalize_option_text(value)
    if f in {"memory", "ram", "mem", "memory-ram"} or "memory" in f or re.search(r"(?:^|-)ram(?:-|$)", f):
        return "memory"
    if f in {"storage", "disk", "disks", "drive", "drives", "harddisk", "hard-disk"} or "storage" in f or "disk" in f or "drive" in f:
        return "storage"
    return "other"


def find_order_option_match(
    rows: list[dict[str, Any]], family: str, generic_value: str, full_value: str, plan_code: str
) -> tuple[dict[str, Any] | None, str, float, list[str]]:
    family = str(family or "")
    generic = _normalize_option_text(generic_value)
    full = _normalize_option_text(full_value)
    plan = _normalize_option_text(plan_code)
    all_rows = list(rows or [])
    preferred = [x for x in all_rows if _family_alias_kind(str(x.get("family", ""))) == family]
    same_exact = [x for x in all_rows if str(x.get("family", "")) == family]

    if full:
        hit = next((x for x in all_rows if _normalize_option_text(x.get("planCode", "")) == full), None)
        if hit:
            return hit, "full_exact", 1000.0, []

    search_sets: list[tuple[list[dict[str, Any]], str]] = []
    if same_exact:
        search_sets.append((same_exact, "family"))
    if preferred:
        search_sets.append((preferred, "alias_family"))
    search_sets.append((all_rows, "all_families"))
    seen_sets: set[tuple[int, ...]] = set()
    for candidates, label in search_sets:
        sig = tuple(id(x) for x in candidates)
        if sig in seen_sets:
            continue
        seen_sets.add(sig)
        if generic:
            exact_expected = f"{generic}-{plan}" if plan else generic
            hit = next((x for x in candidates if _normalize_option_text(x.get("planCode", "")) == exact_expected), None)
            if hit:
                return hit, f"{label}_generic_plus_plan_exact", 950.0, []
            hit = next((x for x in candidates if _normalize_option_text(x.get("planCode", "")) == generic), None)
            if hit:
                return hit, f"{label}_generic_exact", 940.0, []
            canonical = [x for x in candidates if _strip_known_plan_suffix(str(x.get("planCode", "")), plan_code) == generic]
            if len(canonical) == 1:
                return canonical[0], f"{label}_canonical_suffix", 920.0, []
            contains = [
                x for x in candidates
                if str(x.get("planCode", "")).lower().startswith(generic + "-")
                or generic in str(x.get("planCode", "")).lower()
            ]
            if len(contains) == 1:
                return contains[0], f"{label}_token_contains", 880.0, []

    scored: list[tuple[float, str, dict[str, Any], list[str]]] = []
    for x in all_rows:
        actual_kind = _family_alias_kind(str(x.get("family", "")))
        if actual_kind in {"memory", "storage"} and actual_kind != family:
            continue
        score, reasons = _semantic_option_score(family, generic, x, plan_code)
        if score > 0:
            if actual_kind == family:
                score += 25
                reasons = list(reasons) + ["family_alias"]
            scored.append((score, str(x.get("planCode", "")), x, reasons))
    if not scored:
        return None, ("family_missing" if not preferred else "no_match"), 0.0, []
    scored.sort(key=lambda t: (-t[0], len(t[1]), t[1]))
    top = scored[0]
    threshold = 90.0 if family == "memory" else 120.0 if family == "storage" else 70.0
    if top[0] < threshold:
        return None, "semantic_below_threshold", top[0], top[3]
    if len(scored) > 1 and abs(top[0] - scored[1][0]) < 8.0:
        return None, "semantic_ambiguous", top[0], top[3]
    method = "semantic_cross_family" if _family_alias_kind(str(top[2].get("family", ""))) != family else "semantic"
    return top[2], method, top[0], top[3]

def find_order_option_row(
    rows: list[dict[str, Any]], family: str, generic_value: str, full_value: str, plan_code: str
) -> dict[str, Any] | None:
    match, _, _, _ = find_order_option_match(rows, family, generic_value, full_value, plan_code)
    return match

def price_duration_months(duration: str) -> float | None:
    s = str(duration or "").upper().strip()
    m = re.fullmatch(r"P(?:(\d+)Y)?(?:(\d+)M)?", s)
    if not m:
        return None
    years = int(m.group(1) or 0)
    months = int(m.group(2) or 0)
    total = years * 12 + months
    return float(total) if total > 0 else None


def price_profile_sort_key(duration: str, mode: str) -> tuple[float, str, str]:
    months = price_duration_months(duration)
    return (months if months is not None else 99999.0, str(duration), str(mode))


def parse_price_output(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("price-duration") or set(s) <= {"-", " "}:
            continue
        parts = re.split(r"\s{2,}|\t+", s, maxsplit=3)
        if len(parts) < 3:
            continue
        duration, mode, price = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not duration.startswith("P") or not mode:
            continue
        amount, currency = parse_money_text(price)
        rows.append({
            "duration": duration,
            "mode": mode,
            "price": price,
            "amount": amount,
            "currency": currency,
            "description": parts[3].strip() if len(parts) >= 4 else "",
        })
    return rows


def money_value(price: dict[str, Any] | None) -> float | None:
    if not isinstance(price, dict):
        return None
    value = price.get("value")
    try:
        if value is not None:
            return float(value)
    except (TypeError, ValueError):
        pass
    micro = price.get("priceInUcents")
    try:
        if micro is not None:
            return float(micro) / 100000000.0
    except (TypeError, ValueError):
        pass
    text = str(price.get("text", "") or "").strip()
    if not text:
        return None
    amount, _ = parse_money_text(text)
    return amount


def option_price_for_config(option: dict[str, Any], duration: str, mode: str) -> dict[str, Any] | None:
    for p in option.get("prices", []) or []:
        if str(p.get("duration", "")) == str(duration) and str(p.get("mode", p.get("pricingMode", ""))) == str(mode):
            amount = p.get("amount")
            if amount is None and isinstance(p.get("price"), dict):
                amount = money_value(p.get("price"))
            if amount is None:
                return None
            currency = str(p.get("currency", "") or "")
            if not currency and isinstance(p.get("price"), dict):
                currency = str(p["price"].get("currencyCode", "") or "")
            return {
                "duration": str(p.get("duration", "")),
                "mode": str(p.get("mode", p.get("pricingMode", ""))),
                "amount": float(amount),
                "currency": currency.upper(),
                "text": str(p.get("text", "") or (p.get("price", {}) or {}).get("text", "") or ""),
            }
    return None


def cheapest_mandatory_option(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]
    priced: list[tuple[float, str, dict[str, Any]]] = []
    for row in rows:
        p = option_price_for_config(row, "P1M", "default")
        if p is None:
            continue
        priced.append((float(p.get("amount", 0) or 0), str(row.get("planCode", "")), row))
    if not priced:
        return None
    priced.sort(key=lambda x: (x[0], x[1]))
    return priced[0][2]


def parse_money_text(text: str) -> tuple[float, str]:
    s = str(text or "").strip()
    if not s:
        return 0.0, ""
    # Accept both "307.69 EUR" and OVH-localized forms such as "307.69 €".
    compact = s.replace("\u00a0", " ").replace(" ", "")
    symbol_map = {"€": "EUR", "$": "USD", "£": "GBP", "C$": "CAD"}
    currency = ""
    for sym, code in sorted(symbol_map.items(), key=lambda x: -len(x[0])):
        if sym in compact:
            currency = code
            compact = compact.replace(sym, "")
            break
    mcode = re.search(r"([A-Za-z]{3})", compact)
    if mcode:
        currency = mcode.group(1).upper()
        compact = compact.replace(mcode.group(1), "")
    # Handle comma decimal when no dot is present; otherwise commas are thousands separators.
    if "," in compact and "." not in compact:
        compact = compact.replace(",", ".")
    else:
        compact = compact.replace(",", "")
    m = re.search(r"[-+]?[0-9]+(?:\.[0-9]+)?", compact)
    if not m:
        return 0.0, currency
    try:
        return float(m.group(0)), currency
    except ValueError:
        return 0.0, currency


def compute_budget_reserve(
    base_amount: float, buffer_percent: float = 0.0,
    buffer_fixed: float = 0.0, override: float = 0.0
) -> float:
    override = max(0.0, float(override or 0))
    if override > 0:
        return round(override, 2)
    base = max(0.0, float(base_amount or 0))
    pct = max(0.0, min(500.0, float(buffer_percent or 0)))
    fixed = max(0.0, float(buffer_fixed or 0))
    return round(base * (1.0 + pct / 100.0) + fixed, 2)


def split_dcs(text: str) -> list[str]:
    return [x.strip().lower() for x in text.split(",") if x.strip()]


def parse_ram_gb(token: str) -> int | None:
    m = re.search(r"ram-(\d+)g", token.lower())
    return int(m.group(1)) if m else None


def humanize_memory(token: str) -> str:
    gb = parse_ram_gb(token)
    if gb is None:
        return token or "—"
    extras = []
    low = token.lower()
    if "ecc" in low and "noecc" not in low:
        extras.append("ECC")
    m = re.search(r"-(\d{3,4})(?:-|$)", low)
    if m:
        extras.append(m.group(1) + " MHz")
    return f"{gb} GB" + (f" {' '.join(extras)}" if extras else "")


def disk_types(token: str) -> list[str]:
    low = token.lower()
    out = []
    if "nvme" in low:
        out.append("nvme")
    if "ssd" in low:
        out.append("ssd")
    if re.search(r"\d+(?:sa|sas)(?:-|$)", low) or "hdd" in low:
        out.append("hdd")
    return out or (["other"] if token else [])


def humanize_storage(token: str) -> str:
    if not token:
        return "—"
    low = token.lower()
    m = re.search(r"(\d+)x(\d+)(nvme|ssd|sas|sa)", low)
    if not m:
        return token
    count = int(m.group(1))
    size = int(m.group(2))
    kind = m.group(3)
    if size >= 1000 and size % 1000 == 0:
        size_label = f"{size // 1000} TB"
    else:
        size_label = f"{size} GB"
    type_label = {"nvme": "NVMe", "ssd": "SATA SSD", "sa": "HDD", "sas": "SAS HDD"}[kind]
    return f"{count}×{size_label} {type_label}"


def resolve_full_option(output: str, kind: str, base: str, plan: str) -> str:
    if not base:
        return ""
    exact = f"{base}-{plan}"
    if exact in output:
        return exact

    candidates = set()
    # Accept tokens after "memory=" / "storage=" as well as bare values.
    for line in output.splitlines():
        for m in re.finditer(rf"(?:{re.escape(kind)}\s*=\s*)?([A-Za-z0-9][A-Za-z0-9._-]+)", line):
            tok = m.group(1)
            if base in tok and tok != base:
                candidates.add(tok)
    preferred = [x for x in candidates if x.startswith(base + "-")]
    if preferred:
        preferred.sort(key=lambda x: (0 if plan in x else 1, len(x), x))
        return preferred[0]
    return ""


def format_command(args: list[str]) -> str:
    # Do not include OVH secrets: they are environment variables, not command args.
    if os.name == "nt":
        return subprocess.list2cmdline(args)
    return " ".join(shlex.quote(x) for x in args)


class Handler(BaseHTTPRequestHandler):
    commander: Commander
    server_version = f"KimsufiStockCommander/{APP_VERSION}"
    auth_enabled: bool = False
    read_token: str = ""
    admin_token: str = ""
    legacy_token: str = ""
    auth_mode: str = "disabled"
    auth_config_requested: bool = False
    configured_credential_sources: tuple[str, ...] = ()
    read_token_env: str = ""
    admin_token_env: str = ""
    legacy_token_env: str = "KSC_API_TOKEN"

    FULL_CONTROL_CAPABILITIES = (
        "state:read",
        "notifications:read",
        "analytics:read",
        "pricing:read",
        "replay:run",
        "optimizer:run",
        "settings:write",
        "runtime:control",
        "notifications:test",
        "targets:write",
        "pricing:scan",
        "orders:control",
        "automation:control",
    )
    # Compatibility aliases for older tests/integrations; both now mean full control.
    READ_CAPABILITIES = FULL_CONTROL_CAPABILITIES
    ADMIN_CAPABILITIES = FULL_CONTROL_CAPABILITIES

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _presented_bearer_token(self) -> str:
        raw = str(self.headers.get("Authorization") or "")
        m = re.match(r"^\s*Bearer\s+(.+?)\s*$", raw, flags=re.IGNORECASE)
        return m.group(1) if m else ""

    @staticmethod
    def _token_matches(presented: str, expected: str) -> bool:
        if not presented or not expected:
            return False
        return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))

    def _auth_role(self) -> str:
        if not self.auth_enabled:
            return "admin"
        presented = self._presented_bearer_token()
        # Trusted-zone rule: application auth is a single optional boundary, not
        # a second RBAC hierarchy. Any configured API credential grants the same
        # full-control role; localhost/VPN deployments normally disable auth.
        if any(self._token_matches(presented, token) for token in (
            self.admin_token, self.read_token, self.legacy_token
        )):
            return "admin"
        return ""

    def _capabilities_for_role(self, role: str) -> list[str]:
        return list(self.FULL_CONTROL_CAPABILITIES) if role else []

    def _admin_available(self) -> bool:
        # v0.25.6: every accepted API credential is full-control.
        return (not self.auth_enabled) or bool(self.read_token or self.admin_token or self.legacy_token)

    def _send_unauthorized(self) -> None:
        data = json.dumps({
            "error": "authentication_required",
            "authRequired": True,
            "authenticated": False,
        }, ensure_ascii=False).encode("utf-8")
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("WWW-Authenticate", 'Bearer realm="KimsufiStockCommander"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_forbidden(self, capability: str) -> None:
        self._send_json({
            "error": "capability_forbidden",
            "authenticated": True,
            "role": "admin",
            "requiredCapability": capability,
            "authMode": self.auth_mode,
        }, HTTPStatus.FORBIDDEN)

    def _require_authenticated(self) -> str:
        role = self._auth_role()
        if role:
            return role
        self._send_unauthorized()
        return ""

    def _require_capability(self, capability: str) -> str:
        role = self._require_authenticated()
        if not role:
            return ""
        if capability in self._capabilities_for_role(role):
            return role
        self._send_forbidden(capability)
        return ""

    def _send_json(self, obj: Any, status: int = 200) -> None:
        """Stream JSON instead of materializing both a giant str and bytes object.

        BaseHTTPRequestHandler speaks HTTP/1.0 by default, so closing the connection
        cleanly delimits a response without Content-Length. This keeps peak memory
        bounded by encoder chunks instead of roughly duplicating the whole payload.
        """
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Connection", "close")
            self.end_headers()
            for chunk in encoder.iterencode(obj):
                self.wfile.write(chunk.encode("utf-8"))
            self.close_connection = True
        except MemoryError as e:
            self.commander._mark_memory_fault(e, "HTTP JSON streaming")
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _send_memory_pressure(self, context: str) -> None:
        # Use a literal payload so the error path itself does not call json.dumps.
        data = b'{"error":"memory_pressure","message":"server memory exhausted; auto-order has been disarmed"}'
        try:
            self.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            pass
        self.close_connection = True

    def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8", filename: str | None = None) -> None:
        data = text.encode("utf-8-sig" if "csv" in content_type else "utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _read_json(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length") or "0")
        if n > 2_000_000:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _serve_file(self, rel: str) -> None:
        rel = rel.lstrip("/") or "index.html"
        path = (self.commander.ui / rel).resolve()
        if self.commander.ui.resolve() not in path.parents and path != self.commander.ui.resolve():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime = "text/plain; charset=utf-8"
        if path.suffix == ".html":
            mime = "text/html; charset=utf-8"
        elif path.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif path.suffix == ".css":
            mime = "text/css; charset=utf-8"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        p = urlparse(self.path)
        if p.path == "/api/health":
            role = self._auth_role()
            if self.auth_enabled and not role:
                self._send_json({
                    "ok": True,
                    "version": APP_VERSION,
                    "authRequired": True,
                    "authenticated": False,
                    "authMode": self.auth_mode,
                    "authConfigRequested": bool(self.auth_config_requested),
                    "configuredCredentialSources": list(self.configured_credential_sources),
                })
            else:
                health = dict(self.commander.health_status())
                health.update({
                    "authRequired": bool(self.auth_enabled),
                    "authenticated": bool(role),
                    "role": role or "admin",
                    "capabilities": self._capabilities_for_role(role or "admin"),
                    "adminAvailable": self._admin_available(),
                    "authMode": self.auth_mode,
                    "authConfigRequested": bool(self.auth_config_requested),
                    "configuredCredentialSources": list(self.configured_credential_sources),
                })
                self._send_json(health)
            return

        if p.path == "/api/auth/check":
            role = self._require_authenticated()
            if not role:
                return
            self._send_json({
                "ok": True,
                "version": APP_VERSION,
                "authRequired": bool(self.auth_enabled),
                "authenticated": True,
                "role": role,
                "capabilities": self._capabilities_for_role(role),
                "adminAvailable": self._admin_available(),
                "authMode": self.auth_mode,
            })
            return

        get_caps = {
            "/api/state": "state:read",
            "/api/state/core": "state:read",
            "/api/catalog/eco": "state:read",
            "/api/catalog/products": "state:read",
            "/api/pricing/eco": "pricing:read",
            "/api/notifications": "notifications:read",
            "/api/analytics": "analytics:read",
            "/api/analytics/export": "analytics:read",
        }
        if p.path.startswith("/api/"):
            cap = get_caps.get(p.path, "state:read")
            if not self._require_capability(cap):
                return

        if p.path == "/api/state":
            try:
                qs = parse_qs(p.query or "")
                light = str((qs.get("light") or [""])[0]).lower() in {"1", "true", "yes"}
                self._send_json(self.commander.light_snapshot() if light else self.commander.snapshot())
            except MemoryError as e:
                self.commander._mark_memory_fault(e, "HTTP /api/state")
                gc.collect()
                self._send_memory_pressure("/api/state")
            return
        if p.path == "/api/state/core":
            self._send_json(self.commander.core_state_snapshot())
            return
        if p.path == "/api/catalog/eco":
            self._send_json(self.commander.eco_catalog_section())
            return
        if p.path == "/api/catalog/products":
            qs = parse_qs(p.query or "")
            family = str((qs.get("family") or [""])[0])
            self._send_json(self.commander.product_catalog_section(family))
            return
        if p.path == "/api/pricing/eco":
            self._send_json(self.commander.eco_pricing_section())
            return
        if p.path == "/api/notifications":
            self._send_json({"notifications": list(reversed(self.commander.notification_history[-50:]))})
            return
        if p.path in {"/api/analytics", "/api/analytics/export"}:
            qs = parse_qs(p.query or "")
            target_id = str((qs.get("targetId") or [""])[0])
            try:
                lookback_days = int((qs.get("lookbackDays") or ["30"])[0])
            except ValueError:
                lookback_days = 30
            lookback_days = max(0, min(3650, lookback_days))
            if p.path == "/api/analytics":
                self._send_json(self.commander.stock_analytics(target_id, lookback_days))
            else:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                self._send_text(
                    self.commander.export_stock_analytics_csv(target_id, lookback_days),
                    "text/csv; charset=utf-8",
                    f"kimsufi-stock-history-{stamp}.csv",
                )
            return
        if p.path.startswith("/api/"):
            self._send_json({"error": "not found"}, 404)
            return
        self._serve_file(p.path)

    def do_POST(self) -> None:
        p = urlparse(self.path)
        # Authenticate before reading/parsing the request body.  This preserves
        # v0.20's fail-closed boundary even though v0.21 chooses a more specific
        # capability after inspecting the already-authenticated payload.
        role = ""
        if p.path.startswith("/api/"):
            role = self._require_authenticated()
            if not role:
                return
        try:
            payload = self._read_json()
            if p.path == "/api/settings":
                cap = "automation:control" if "autoOrderArmed" in payload else "settings:write"
            else:
                post_caps = {
                    "/api/catalog/refresh": "runtime:control",
                    "/api/poll": "runtime:control",
                    "/api/notifications/test": "notifications:test",
                    "/api/replay": "replay:run",
                    "/api/replay/portfolio": "replay:run",
                    "/api/optimizer": "optimizer:run",
                    "/api/target": "targets:write",
                    "/api/target/remove": "targets:write",
                    "/api/target/resolve-options": "targets:write",
                    "/api/prices": "pricing:read",
                    "/api/prices/scan": "pricing:scan",
                    "/api/prices/config-scan": "pricing:scan",
                    "/api/pricing/diagnostics": "pricing:read",
                    "/api/pricing/products": "pricing:read",
                    "/api/diagnostics/eco-compat": "pricing:read",
                    "/api/diagnostics/public-cloud-compat": "pricing:read",
                    "/api/target/clear-review": "orders:control",
                }
                cap = post_caps.get(p.path, "state:read")
            if p.path.startswith("/api/") and cap not in self._capabilities_for_role(role):
                self._send_forbidden(cap)
                return

            if p.path == "/api/settings":
                self._send_json({"settings": self.commander.update_settings(payload)})
            elif p.path == "/api/catalog/refresh":
                self.commander.catalog_refresh_event.set()
                self._send_json({"accepted": True}, 202)
            elif p.path == "/api/poll":
                self.commander.force_poll_event.set()
                self._send_json({"accepted": True}, 202)
            elif p.path == "/api/notifications/test":
                item = self.commander.notify_event("TEST", note=str(payload.get("message") or "通知链测试成功"), force=True)
                self._send_json({"ok": True, "notification": item})
            elif p.path == "/api/replay":
                self._send_json(self.commander.strategy_replay(payload))
            elif p.path == "/api/replay/portfolio":
                self._send_json(self.commander.portfolio_replay(payload))
            elif p.path == "/api/optimizer":
                self._send_json(self.commander.optimize_strategies(payload))
            elif p.path == "/api/target":
                self._send_json({"target": self.commander.upsert_target(payload)})
            elif p.path == "/api/target/remove":
                self.commander.remove_target(str(payload.get("id", "")))
                self._send_json({"ok": True})
            elif p.path == "/api/target/resolve-options":
                self._send_json({"target": self.commander.resolve_order_options(str(payload.get("id", "")))})
            elif p.path == "/api/prices":
                plan = str(payload.get("planCode", "")).strip()
                self._send_json({"planCode": plan, "prices": self.commander.list_prices(plan, force=True)})
            elif p.path == "/api/prices/scan":
                self._send_json(self.commander.scan_payment_profiles(force=bool(payload.get("force", True))))
            elif p.path == "/api/prices/config-scan":
                self._send_json(self.commander.scan_configuration_prices(force=bool(payload.get("force", True))))
            elif p.path == "/api/pricing/diagnostics":
                self._send_json(self.commander.pricing_diagnostics(str(payload.get("id", "")), force=bool(payload.get("force", False))))
            elif p.path == "/api/pricing/products":
                self._send_json(self.commander.product_pricing_estimates(payload))
            elif p.path == "/api/diagnostics/eco-compat":
                raw_categories = payload.get("categories")
                categories = raw_categories if isinstance(raw_categories, list) else None
                self._send_json(self.commander.eco_compatibility_audit(
                    categories=categories,
                    sample_per_category=int(payload.get("samplePerCategory", 1) or 1),
                ))
            elif p.path == "/api/diagnostics/public-cloud-compat":
                self._send_json(self.commander.public_cloud_compatibility_audit())
            elif p.path == "/api/target/clear-review":
                self._send_json({"target": self.commander.clear_review(
                    str(payload.get("id", "")),
                    str(payload.get("resolution", "")),
                )})
            else:
                self._send_json({"error": "not found"}, 404)
        except (ValueError, KeyError) as e:
            self._send_json({"error": str(e)}, 400)
        except Exception as e:
            if _storage_capacity_error(e):
                self.commander._mark_storage_fault(e, f"HTTP {p.path}")
                self._send_json({
                    "error": "storage_unavailable",
                    "message": "data storage is full/unwritable; auto-order has been disarmed",
                }, 507)
            else:
                self.commander.log_error(f"HTTP {p.path}: {traceback.format_exc()}")
                self._send_json({"error": "internal error; see data/errors.log"}, 500)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Kimsufi Stock Commander")
    p.add_argument("--host", default="127.0.0.1", help="bind address; keep loopback unless you add your own access control")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--open-browser", action="store_true")
    p.add_argument("--demo", action="store_true", help="use built-in fake catalog; checkout is always blocked")
    return p




def _global_instance_lock_path() -> Path:
    """Per-user lock outside the extracted app folder.

    Prevents two v0.18+ copies from different directories from auto-ordering
    against the same account at the same time.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.environ.get("TEMP")
    if base:
        return Path(base) / "KimsufiStockCommander" / "global-instance.lock"
    return Path.home() / ".kimsufi-stock-commander" / "global-instance.lock"

def _config_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    token = str(value).strip().lower()
    if token in {"1", "true", "yes", "on"}:
        return True
    if token in {"0", "false", "no", "off", ""}:
        return False
    return default


def _server_security_config(root: Path) -> dict[str, Any]:
    raw = load_json(root / "KimsufiServer.json", {})
    return {
        "authEnabled": _config_bool(raw.get("authEnabled", False), False),
        # Token variable names are retained as compatibility aliases only.
        # All non-empty configured credentials grant the same full-control role.
        "readTokenEnv": str(raw.get("readTokenEnv", "") or "").strip(),
        "adminTokenEnv": str(raw.get("adminTokenEnv", "") or "").strip(),
        "authTokenEnv": str(raw.get("authTokenEnv", "KSC_API_TOKEN") or "KSC_API_TOKEN").strip(),
    }


def main() -> int:
    args = build_arg_parser().parse_args()
    if os.name == "nt" and PYTHON_BITS < 64:
        print(
            "WARNING: 32-bit Python detected. Kimsufi Stock Commander strongly recommends 64-bit Python; "
            "large catalog/history snapshots can exhaust a 32-bit process address space.",
            file=sys.stderr,
        )
    root = Path(__file__).resolve().parent
    security = _server_security_config(root)
    auth_enabled = bool(security.get("authEnabled"))
    read_token_env = str(security.get("readTokenEnv") or "")
    admin_token_env = str(security.get("adminTokenEnv") or "")
    legacy_token_env = str(security.get("authTokenEnv") or "KSC_API_TOKEN")
    configured_read_token = str(os.environ.get(read_token_env, "") or "") if read_token_env else ""
    configured_admin_token = str(os.environ.get(admin_token_env, "") or "") if admin_token_env else ""
    configured_legacy_token = str(os.environ.get(legacy_token_env, "") or "")
    auth_config_requested = bool(auth_enabled)
    configured_sources = tuple(
        env_name for env_name, token in (
            (read_token_env, configured_read_token),
            (admin_token_env, configured_admin_token),
            (legacy_token_env, configured_legacy_token),
        ) if env_name and token
    )
    read_token = ""
    admin_token = ""
    legacy_token = ""
    auth_mode = "disabled"

    def validate_configured_token(env_name: str, token: str) -> bool:
        if token and len(token) < 24:
            print(
                f"API token environment variable {env_name!r} is too short (minimum 24 characters). Refusing to start.",
                file=sys.stderr,
            )
            return False
        return True

    if auth_enabled:
        # Trusted-zone rule: there is no application-level Read/Admin ladder.
        # authEnabled=false means no app token at all. If auth is explicitly
        # enabled, every configured token name is accepted as the same
        # full-control credential boundary for backward compatibility.
        configured = [
            (read_token_env, configured_read_token),
            (admin_token_env, configured_admin_token),
            (legacy_token_env, configured_legacy_token),
        ]
        for env_name, token in configured:
            if token and not validate_configured_token(env_name, token):
                return 3
        if not any(token for _, token in configured):
            expected = ", ".join(
                env_name for env_name, _ in configured if env_name
            ) or "KSC_API_TOKEN"
            print(
                "API authentication is enabled, but no configured token was found in "
                f"{expected}. Refusing to start rather than disabling authentication.",
                file=sys.stderr,
            )
            return 3
        else:
            read_token = configured_read_token
            admin_token = configured_admin_token
            legacy_token = configured_legacy_token
            auth_mode = "single-full-control"

    # Hold both a folder-local lock and a per-user global lock for the full
    # process lifetime.  The global lock prevents two v0.18+ copies extracted in
    # different directories from maintaining separate receipts and buying the
    # same target independently.
    instance_lock = None
    global_instance_lock = None
    try:
        instance_lock = ExclusiveFileLock(root / "data" / "instance.lock", nonblocking=True)
        instance_lock.__enter__()
        global_instance_lock = ExclusiveFileLock(_global_instance_lock_path(), nonblocking=True)
        global_instance_lock.__enter__()
    except OSError:
        if instance_lock is not None:
            try:
                instance_lock.__exit__(None, None, None)
            except Exception:
                pass
        print("Another Kimsufi Stock Commander v0.18+ instance is already running for this user.", file=sys.stderr)
        return 2

    commander = Commander(root, demo=args.demo)
    Handler.commander = commander
    Handler.auth_enabled = auth_enabled
    Handler.read_token = read_token if auth_enabled else ""
    Handler.admin_token = admin_token if auth_enabled else ""
    Handler.legacy_token = legacy_token if auth_enabled else ""
    Handler.auth_mode = auth_mode
    Handler.auth_config_requested = auth_config_requested
    Handler.configured_credential_sources = configured_sources
    Handler.read_token_env = read_token_env
    Handler.admin_token_env = admin_token_env
    Handler.legacy_token_env = legacy_token_env
    commander.light_snapshot()
    commander.start_worker()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    url = f"http://{args.host}:{args.port}/"
    print(f"Kimsufi Stock Commander v{APP_VERSION}")
    print(f"Dashboard: {url}")
    print(f"Mode: {'DEMO (checkout blocked)' if args.demo else 'LIVE backend (auto-order remains disarmed until enabled in UI)'}")
    print(f"API auth requested by config: {'yes' if auth_config_requested else 'no'}")
    print(
        "API credential variables present: "
        + (", ".join(configured_sources) if configured_sources else "none")
    )
    print(f"Effective API auth: {'ENABLED (' + auth_mode + ')' if auth_enabled else 'disabled'}")
    if args.open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        commander.stop_event.set()
        server.shutdown()
        server.server_close()
        if global_instance_lock is not None:
            global_instance_lock.__exit__(None, None, None)
        if instance_lock is not None:
            instance_lock.__exit__(None, None, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
