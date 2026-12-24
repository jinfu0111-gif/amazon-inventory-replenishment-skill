#!/usr/bin/env python3
"""Minimal, zero-dependency read-only Amazon SP-API client for replenishment.

Uses only Python standard library modules. Never logs secrets, tokens, or
raw API error payloads.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ENDPOINTS = {
    "NA": "https://sellingpartnerapi-na.amazon.com",
    "EU": "https://sellingpartnerapi-eu.amazon.com",
    "FE": "https://sellingpartnerapi-fe.amazon.com",
}

MARKETPLACES = {
    "US": ("NA", "ATVPDKIKX0DER"),
    "CA": ("NA", "A2EUQ1WTGCTBG2"),
    "MX": ("NA", "A1AM78C64UM0Y8"),
    "UK": ("EU", "A1F83G8C2ARO7P"),
    "DE": ("EU", "A1PA6795UKMFR9"),
    "FR": ("EU", "A13V1IB3VIYZZH"),
    "IT": ("EU", "APJ6JRA9NG5V4"),
    "ES": ("EU", "A1RKKUPIHCS9HS"),
    "JP": ("FE", "A1VC38T7YXB528"),
    "AU": ("FE", "A39IBJ37TRP1C6"),
}

PLANNING_REPORT_TYPE = "GET_FBA_INVENTORY_PLANNING_DATA"
LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"


class AmazonRequestError(RuntimeError):
    """Safe structured error without response bodies, headers, or credentials."""

    def __init__(self, status: int | None = None, *, retry_after: float = 0, auth_required: bool = False):
        self.status = status
        self.retry_after = retry_after
        self.auth_required = auth_required
        super().__init__(f"Amazon HTTP {status}" if status else "Amazon network error")


def _safe_http_error(error: urllib.error.HTTPError) -> AmazonRequestError:
    retry = error.headers.get("Retry-After", "0") if error.headers else "0"
    try:
        delay = max(0.0, float(retry))
    except (TypeError, ValueError):
        try:
            delay = max(0.0, parsedate_to_datetime(retry).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            delay = 0.0
    auth = error.code == 401
    try:
        body = json.loads(error.read())
        auth = auth or body.get("error") == "invalid_grant"
    except (ValueError, AttributeError, OSError):
        pass
    return AmazonRequestError(error.code, retry_after=delay, auth_required=auth)


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(marketplace: str | None = None, env_path: Path | None = None) -> dict[str, str]:
    load_env(env_path or (Path.cwd() / ".env"))
    required = ["SP_API_CLIENT_ID", "SP_API_CLIENT_SECRET"]
    if marketplace is None:
        required += ["SP_API_REGION", "SP_API_MARKETPLACE_ID"]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError("Missing SP-API environment variables: " + ", ".join(missing))

    default_region = os.environ.get("SP_API_REGION", "").upper()
    if marketplace is None:
        region = default_region
        marketplace_id = os.environ["SP_API_MARKETPLACE_ID"]
        marketplace_code = next(
            (code for code, pair in MARKETPLACES.items() if pair[1] == marketplace_id),
            marketplace_id,
        )
    else:
        marketplace_code = marketplace.upper()
        if marketplace_code not in MARKETPLACES:
            raise ValueError("Unsupported marketplace: " + marketplace_code)
        region, marketplace_id = MARKETPLACES[marketplace_code]

    if region not in ENDPOINTS:
        raise RuntimeError("SP_API_REGION must be one of: NA, EU, FE.")

    regional_token_name = f"SP_API_{region}_REFRESH_TOKEN"
    refresh_token = os.environ.get(regional_token_name, "")
    if not refresh_token and region == default_region:
        refresh_token = os.environ.get("SP_API_REFRESH_TOKEN", "")
    if not refresh_token:
        raise RuntimeError(
            f"Missing {regional_token_name} (or SP_API_REFRESH_TOKEN). Configure it privately in .env."
        )

    return {
        "client_id": os.environ["SP_API_CLIENT_ID"],
        "client_secret": os.environ["SP_API_CLIENT_SECRET"],
        "refresh_token": refresh_token,
        "region": region,
        "marketplace_id": marketplace_id,
        "marketplace_code": marketplace_code,
        "seller_id": os.environ.get(f"SP_API_{region}_SELLER_ID", "")
        or os.environ.get("SP_API_SELLER_ID", ""),
        "user_agent": os.environ.get(
            "SP_API_USER_AGENT",
            "AmazonInventoryReplenishment/1.0 (Language=Python/3)",
        ),
    }


def _request_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict | None = None,
    timeout: int = 60,
) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if body is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as error:
        raise _safe_http_error(error) from None
    except urllib.error.URLError:
        raise AmazonRequestError() from None


def get_access_token(cfg: dict[str, str], *, token_url: str = LWA_TOKEN_URL) -> str:
    form = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "refresh_token": cfg["refresh_token"],
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return str(payload["access_token"])
    except urllib.error.HTTPError as error:
        raise _safe_http_error(error) from None
    except urllib.error.URLError:
        raise AmazonRequestError() from None


def sp_request(
    cfg: dict[str, str],
    token: str,
    path: str,
    method: str = "GET",
    body: dict | None = None,
    *,
    max_attempts: int = 10,
) -> dict:
    endpoint = ENDPOINTS[cfg["region"]]
    host = urllib.parse.urlparse(endpoint).netloc
    delay = 1.0
    for attempt in range(max_attempts):
        headers = {
            "host": host,
            "x-amz-access-token": token,
            "x-amz-date": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            "user-agent": cfg["user_agent"],
            "accept": "application/json",
        }
        try:
            return _request_json(endpoint + path, method=method, headers=headers, body=body)
        except AmazonRequestError as error:
            retryable = error.status in (429, 500, 502, 503, 504) or error.status is None
            if not retryable or attempt == max_attempts - 1:
                raise
            wait_for = max(delay, error.retry_after)
            print(f"Transient SP-API error ({error}); retrying in {wait_for:.1f}s ({attempt + 1}/{max_attempts})", flush=True)
            time.sleep(wait_for)
            delay = min(delay * 2, 30.0)
    raise RuntimeError("SP-API retry limit reached")


def fetch_fba_inventory_summaries(cfg: dict[str, str], token: str) -> list[dict]:
    """GET /fba/inventory/v1/summaries with nextToken pagination."""
    items: list[dict] = []
    next_token = ""
    while True:
        params: list[tuple[str, str]] = [
            ("details", "true"),
            ("granularityType", "Marketplace"),
            ("granularityId", cfg["marketplace_id"]),
            ("marketplaceIds", cfg["marketplace_id"]),
        ]
        if next_token:
            params.append(("nextToken", next_token))
        query = urllib.parse.urlencode(params, doseq=True)
        resp = sp_request(cfg, token, f"/fba/inventory/v1/summaries?{query}")
        payload = resp.get("payload") or {}
        items.extend(payload.get("inventorySummaries") or [])
        next_token = str((resp.get("pagination") or {}).get("nextToken") or "")
        if not next_token:
            return items


def fetch_sku_daily_sales(
    cfg: dict[str, str],
    token: str,
    sku: str,
    lookback_days: int = 30,
    time_zone: str = "America/Los_Angeles",
) -> list[int]:
    """GET /sales/v1/orderMetrics for one SKU across complete marketplace days."""
    tz = ZoneInfo(time_zone)
    end_day = datetime.now(tz).date()
    start_day = end_day - timedelta(days=lookback_days)
    start_iso = datetime.combine(start_day, datetime.min.time(), tzinfo=tz).isoformat()
    end_iso = datetime.combine(end_day, datetime.min.time(), tzinfo=tz).isoformat()
    params = [
        ("marketplaceIds", cfg["marketplace_id"]),
        ("interval", f"{start_iso}--{end_iso}"),
        ("granularity", "Day"),
        ("granularityTimeZone", time_zone),
        ("buyerType", "All"),
        ("sku", sku),
    ]
    query = urllib.parse.urlencode(params, doseq=True)
    resp = sp_request(cfg, token, f"/sales/v1/orderMetrics?{query}")
    by_day: dict[str, int] = {}
    for metric in resp.get("payload") or []:
        interval_start = str(metric.get("interval") or "").split("--", 1)[0]
        try:
            day_key = datetime.fromisoformat(interval_start).date().isoformat()
        except ValueError:
            continue
        by_day[day_key] = int(metric.get("unitCount") or 0)
    return [by_day.get((start_day + timedelta(days=i)).isoformat(), 0) for i in range(lookback_days)]


def _parse_iso_dt(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def fetch_inventory_planning_report(
    cfg: dict[str, str],
    token: str,
    output_dir: Path,
    *,
    reuse_hours: float = 6.0,
    force: bool = False,
    poll_seconds: float = 5.0,
    max_polls: int = 24,
) -> Path:
    """Request/reuse, poll, download, and decompress GET_FBA_INVENTORY_PLANNING_DATA."""
    doc_id = ""
    if not force:
        query = urllib.parse.urlencode(
            {"reportTypes": PLANNING_REPORT_TYPE, "processingStatuses": "DONE", "pageSize": 3}
        )
        recent = sp_request(cfg, token, f"/reports/2021-06-30/reports?{query}")
        now = datetime.now(timezone.utc)
        for report in recent.get("reports") or []:
            candidate = str(report.get("reportDocumentId") or "").strip()
            created = _parse_iso_dt(str(report.get("createdTime") or ""))
            if candidate and created and (now - created).total_seconds() <= reuse_hours * 3600:
                doc_id = candidate
                break

    if not doc_id:
        created_resp = sp_request(
            cfg,
            token,
            "/reports/2021-06-30/reports",
            method="POST",
            body={"reportType": PLANNING_REPORT_TYPE, "marketplaceIds": [cfg["marketplace_id"]]},
        )
        report_id = str(created_resp.get("reportId") or "").strip()
        if not report_id:
            raise RuntimeError("SP-API did not return reportId for planning report.")
        for _ in range(max_polls):
            status_resp = sp_request(cfg, token, f"/reports/2021-06-30/reports/{report_id}")
            state = str(status_resp.get("processingStatus") or "UNKNOWN")
            if state == "DONE":
                doc_id = str(status_resp.get("reportDocumentId") or "").strip()
                break
            if state in {"CANCELLED", "FATAL"}:
                raise RuntimeError(f"Planning report failed with status: {state}")
            time.sleep(poll_seconds)

    if not doc_id:
        raise RuntimeError("Planning report polling timed out.")

    meta = sp_request(cfg, token, f"/reports/2021-06-30/documents/{doc_id}")
    with urllib.request.urlopen(str(meta["url"]), timeout=90) as resp:
        content = resp.read()
    if meta.get("compressionAlgorithm") == "GZIP":
        content = gzip.decompress(content)

    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"inventory_planning_{datetime.now().strftime('%Y%m%d_%H%M%S')}.tsv"
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(content)
    tmp.replace(target)
    return target


def fetch_inbound_shipment_items(cfg: dict[str, str], token: str, shipment_id: str) -> list[dict]:
    """Optional helper: GET /fba/inbound/v0/shipments/{shipmentId}/items."""
    items: list[dict] = []
    next_token = ""
    encoded_id = urllib.parse.quote(shipment_id, safe="")
    while True:
        path = f"/fba/inbound/v0/shipments/{encoded_id}/items"
        if next_token:
            path += "?" + urllib.parse.urlencode({"NextToken": next_token})
        resp = sp_request(cfg, token, path)
        payload = resp.get("payload") or {}
        items.extend(payload.get("ItemData") or [])
        next_token = str(payload.get("NextToken") or "")
        if not next_token:
            return items


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["test", "inventory-snapshot"])
    parser.add_argument("--marketplace", help="Optional marketplace code, e.g. US, UK, DE, JP")
    parser.add_argument("--env", type=Path, help="Path to .env file")
    parser.add_argument("--output", type=Path, help="Output JSON file path")
    args = parser.parse_args()

    cfg = load_config(args.marketplace, args.env)
    token = get_access_token(cfg)
    if args.command == "test":
        payload = sp_request(cfg, token, "/sellers/v1/marketplaceParticipations")
        print(f"SP-API connection OK ({cfg['region']} / {cfg['marketplace_code']})")
        for entry in payload.get("payload") or []:
            mp = entry.get("marketplace") or {}
            print(f"- {mp.get('name', 'Unknown')} ({mp.get('id', 'Unknown')})")
        return

    items = fetch_fba_inventory_summaries(cfg, token)
    result = {
        "marketplace": cfg["marketplace_code"],
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "source": "Amazon SP-API /fba/inventory/v1/summaries",
        "count": len(items),
        "items": items,
    }
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Saved {len(items)} items to {args.output}")
    else:
        print(text)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
