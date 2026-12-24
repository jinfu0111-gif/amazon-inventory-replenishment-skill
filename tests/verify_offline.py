#!/usr/bin/env python3
"""Offline verification suite: formulas, statuses, HTML bundle integrity, and desensitization scan."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))

from replenishment_engine import (  # noqa: E402
    InventoryItem,
    ReplenishmentSettings,
    build_demo_dataset,
    diagnose_item,
    parse_planning_tsv,
    parse_volume_cuft,
    round_order,
    run_from_csv,
)


def test_math_and_statuses() -> None:
    today = date(2026, 12, 24)
    assert round_order(0, 50, 10) == 0
    assert round_order(12, 50, 10) == 50
    assert round_order(53, 50, 10) == 60
    assert abs(parse_volume_cuft(0.01, "cubic meters") - 0.353146667) < 1e-6

    cfg = ReplenishmentSettings(
        lead_time_days=45, target_cover_days=60, safety_stock_days=7,
        service_level=0.95, min_order_qty=50, case_pack=10,
        overstock_days=180, recent_shipment_grace_days=21,
    )

    # Out of stock
    r_oos = diagnose_item(
        InventoryItem("T-OOS", "B0T1", "X0T1", "OOS", 0, 0, 0, 0, 0, 0),
        sales_30d=90, avg_daily_sales=3.0, daily_sales_stddev=1.0, settings=cfg, as_of=today,
    )
    assert r_oos.status == "OUT_OF_STOCK"
    assert r_oos.safety_stock >= 21
    assert r_oos.recommended_order_qty > 0 and r_oos.recommended_order_qty % 10 == 0

    # Untracked dispatch reconciliation + gap alert
    r_gap = diagnose_item(
        InventoryItem("T-GAP", "B0T2", "X0T2", "Gap", 30, 0, 0, 20, 0, 0),
        sales_30d=90, avg_daily_sales=3.0, daily_sales_stddev=0.5, settings=cfg, as_of=today,
        dispatch_events=[(today - timedelta(days=5), 100)],
    )
    assert r_gap.shipped_untracked == 80
    assert r_gap.effective_inbound == 100
    assert r_gap.stockout_gap_days > 0

    # Resale isolation
    r_resale = diagnose_item(
        InventoryItem("AMZN.GR.T-OOS", "B0T1", "X0TR", "Used", 5, 1, 0, 0, 0, 0),
        sales_30d=0, avg_daily_sales=0.0, daily_sales_stddev=0.0, settings=cfg, as_of=today,
    )
    assert r_resale.status == "RESALE"
    assert r_resale.recommended_order_qty == 0

    # Demo dataset covers all 11 statuses
    demo = build_demo_dataset(today)
    statuses = {row["status"] for row in demo["rows"]}
    expected = {
        "OUT_OF_STOCK", "CRITICAL", "PARTIAL_REORDER", "REORDER",
        "REPLENISHED_OOS", "REPLENISHED", "DEAD_STOCK", "OVERSTOCK",
        "HEALTHY", "RESALE", "INACTIVE",
    }
    missing = expected - statuses
    assert not missing, f"Demo dataset missing statuses: {sorted(missing)}"

    # Example CSV template parses cleanly
    csv_bundle = run_from_csv(
        ROOT / "templates" / "inventory_input.example.csv",
        settings_csv=ROOT / "templates" / "replenishment_settings.example.csv",
        as_of=today,
    )
    assert len(csv_bundle["rows"]) == 3
    print("[PASS] Math formulas, shipping reconciliation, CSV template, and all 11 statuses verified.")


def test_documented_examples() -> None:
    guide = (ROOT / "references" / "examples-and-prompts.md").read_text(encoding="utf-8")
    inventory, dispatch = re.findall(r"```csv\n(.*?)```", guide, re.DOTALL)
    as_of = date(2026, 12, 1)
    with TemporaryDirectory(dir=ROOT) as folder:
        source = Path(folder) / "cases.csv"
        events = Path(folder) / "dispatch.csv"
        source.write_text(inventory, encoding="utf-8")
        events.write_text(dispatch, encoding="utf-8")
        rows = run_from_csv(source, dispatch_csv=events, as_of=as_of)["rows"]
        by_id = {row["seller_sku"]: row for row in rows}
        assert len(rows) == len(by_id) == 4
        expected = [line.split("|")[1:-1] for line in guide.splitlines() if line.startswith("| EX-")]
        assert len(expected) == 4 and {line[0].strip() for line in expected} == set(by_id)
        for fields in expected:
            sku, _, safety, point, position, qty, status = (s.strip(" `") for s in fields)
            row = by_id[sku]
            actual = (row["safety_stock"], row["reorder_point"], row["effective_position"],
                      row["recommended_order_qty"], row["status"])
            assert actual == (int(safety), int(point), int(position), int(qty), status), (sku, actual)
            print(f"[PASS] {sku} {status} order={qty} safety={safety} ROP={point} position={position}")

        assert by_id["EX-01"]["projected_stockout_date"] == "2026-12-09"
        gap = by_id["EX-02"]
        assert (gap["shipped_untracked"], gap["effective_inbound"]) == (60, 100)
        assert (gap["projected_stockout_date"], gap["next_eta_date"], gap["stockout_gap_days"]) == (
            "2026-12-11", "2026-12-26", 15
        )
        # The same input works without dispatch, settings or any domestic/factory columns.
        plain = {r["seller_sku"]: r for r in run_from_csv(source, as_of=as_of)["rows"]}
        for sku in ("EX-01", "EX-03", "EX-04"):
            assert plain[sku] == by_id[sku]
        no_events = plain["EX-02"]
        assert (no_events["effective_inbound"], no_events["recommended_order_qty"],
                no_events["next_eta_date"]) == (40, 248, "")

        # Exercise the report parser separately from the CSV's pre-summed fee.
        report = Path(folder) / "planning.tsv"
        report.write_text(
            "sku\tinv-age-181-to-270-days\tinv-age-271-to-365-days\tinv-age-365-plus-days\t"
            "estimated-ais-181-to-270-days\testimated-ais-271-to-365-days\testimated-ais-365-plus-days\n"
            "EX-03\t40\t20\t10\t4.25\t7.50\t12.60\n", encoding="utf-8"
        )
        age = parse_planning_tsv(report)["ex-03"]
        assert age.estimated_ais_usd == by_id["EX-03"]["estimated_ais_usd"] == 24.35
        assert by_id["EX-03"]["age_181_plus"] == 70
        assert by_id["EX-04"]["on_hand_cover_days"] == 34
    print("[PASS] Dispatch gap=15 days, AIS=$24.35, and CSV without optional extensions verified.")


def test_html_bundle() -> None:
    demo_html = ROOT / "demo" / "inventory-replenishment-demo.html"
    pages_html = ROOT / "docs" / "index.html"
    for path in (demo_html, pages_html):
        assert path.is_file(), f"Missing {path.relative_to(ROOT)}"
    payload = demo_html.read_bytes()
    assert pages_html.read_bytes() == payload, "docs/index.html differs from the offline demo"
    # Both copies are identical. Check markup, inline CSS, JS and dynamically assigned URLs.
    content = payload.decode("utf-8")
    external = re.search(
        r"(?:https?|ftp|file|wss?):\/\/|['\"`(]\s*//[\w.-]+/|"
        r"<[a-z][^<>]*\s(?:src|href|srcset|poster|action|data|xlink:href)\s*=|"
        r"<(?:link|iframe|object|embed|base)\b|<meta\b[^>]*http-equiv\s*=\s*['\"]?refresh|"
        r"@import\b|\burl\s*\(|\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon)\s*\(",
        content, re.IGNORECASE,
    )
    assert not external, f"External reference in demo/Pages near character {external.start()}"
    match = re.search(r'<script type="application/json" id="inventory-data">(.*?)</script>', content, re.DOTALL)
    assert match, "Embedded JSON missing!"
    data = json.loads(match.group(1))
    assert len(data["rows"]) >= 15
    assert data == build_demo_dataset(date.fromisoformat(data["meta"]["as_of"])), "Unexpected demo data"
    js = re.findall(r"<script>(.*?)</script>", content, re.DOTALL)
    assert js, "Missing inline JS"
    for script in js:
        check = subprocess.run(["node", "--check", "-"], input=script, capture_output=True, encoding="utf-8")
        assert check.returncode == 0, f"Bundled JS syntax error: {check.stderr}"
    print(f"[PASS] demo and docs/index.html byte-identical ({len(payload):,} bytes), offline, embedded JS valid.")


def test_js_syntax() -> None:
    for rel in ("assets/stock-visuals.js", "assets/inventory-board.js"):
        path = ROOT / rel
        res = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        assert res.returncode == 0, f"JS syntax error in {rel}: {res.stderr}"
    print("[PASS] JavaScript syntax check passed via node --check.")


# Match known private substrings without publishing the original denylist.
# Keys are character counts, then SHA-256 of the lowercase UTF-8 substring.
PRIVATE_MARKERS = {
    2: {
        "1f59159304ef404046e7888bc33f0c2c694e6e00e8e03758a92b7d658123aa21": "private warehouse",
        "ecc2155269f968152fcb033628383b51f3e9305a356c3d48e512fd5e37c19829": "private warehouse",
        "bd3511bcf7dab91acfe84ebeb097280a7841913f38558baaf0979756548a10ee": "private product niche",
        "77ff5e9f49fd4d9f89b641f13648b1723820ef991f1ced4bd5e2c9c17a473293": "private product niche",
        "c471aae1a90d63b133f99f179e3e3787233873f158f513ea4cb5f56265410ca1": "private product niche",
    },
    3: {
        "9bceddd7f83f56bad1c3393cd9e652de412c22e091343d1ffce1ef0026eec9ab": "private store",
        "59abe8d9dd12d0e46985e9bc1ae2f28be356b52df04dc07751cd3b6ac40befb8": "private product niche",
    },
    6: {
        "cead1b8ff5a902b5635c2322b0362b04c9a875f2d45a9fbf8859b383e9b4c19c": "private folder",
        "ff00e332c97a7ef4f38278049e34e8458f6add02075fbd87aee2cf656d782d1e": "private model code",
        "0561eb5a370836a702a4d3f7847d048abeb29786003fc1dd60487e4516a090e2": "private model code",
    },
    7: {
        "89de235470f65ef472d5ea61540b8daa2a92a45a33c7b684e7865fc9c7400c3e": "private drive path",
    },
    8: {
        "adbabf04d9df0ee05382e1a8d94bd73a7888b70cf4895e9c53843f579d0c9fba": "domain",
        "fbcd0d93a3bc4b2f13808e8756822d109c9d136662a568cd0725251e1b89a353": "personal handle",
        "f18b2e52533e476ddcb50d9672dc7e5f09121c2546e0f570f159461dc4f5e493": "private NAS host",
        "85a690a7f86c27c9ac9f82b736db40c9a93cd8a82fc7f1742806939abdc34af2": "private workbook",
    },
    9: {
        "6d3ed5a221c2ed52efae7b74bb83669b6015410dcb3b4909a0c81d86f10b72de": "brand name",
    },
    12: {
        "dca9475d6065c2cb0419e263e65e987fc3ecd1ddf2196e9bf9500c0bb8913fa3": "brand name",
        "71ed8f886f043a044adaf9f9cd5a53947575dd0d99afc7a29b161ca6e2b82894": "private local path",
    },
    13: {
        "480482c73d4983326c01ce085f23712af3ac571df278b0b3bb11177a06983b31": "private env prefix",
    },
}


def private_markers(text: str) -> set[str]:
    lowered = text.lower()
    labels = set()
    for size, markers in PRIVATE_MARKERS.items():
        for start in range(len(lowered) - size + 1):
            part = lowered[start:start + size]
            label = markers.get(hashlib.sha256(part.encode("utf-8")).hexdigest())
            if label:
                labels.add(label)
    return labels


def test_desensitization_scan() -> None:
    hits = []
    checked = {}
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        if ".git" in relative.parts or not path.is_file():
            continue
        if path.suffix.lower() not in {".md", ".py", ".js", ".css", ".html", ".csv", ".json", ".example"} and path.name not in {".gitignore", "LICENSE"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        # Identical demo and Pages files share one scan, with both paths reported on failure.
        if text not in checked:
            checked[text] = private_markers(text)
        for label in checked[text]:
            hits.append((str(relative), label))
        for pattern, label in (
            (r"amzn1\.application-oa2-client\.[0-9a-f]{20,}", "real client id"),
            (r"Atzr\|IwE[A-Za-z0-9_-]{20,}", "real refresh token"),
            (r"(?i)\b[a-z]:[\\/](?:users|documents and settings)[\\/]", "local user path"),
            (r"(?i)\bgithub_pat_[\w]{30,}|\bgh[pousr]_[a-z0-9]{30,}", "GitHub token"),
        ):
            if re.search(pattern, text):
                hits.append((str(relative), label))
    assert not hits, f"Sensitive strings detected: {hits}"
    print("[PASS] Desensitization scan passed (including demo and docs/index.html).")


def main() -> None:
    test_math_and_statuses()
    test_documented_examples()
    test_js_syntax()
    test_html_bundle()
    test_desensitization_scan()
    print("ALL CHECKS PASSED.")


if __name__ == "__main__":
    main()
