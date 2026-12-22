"""Automatický DDS/QoS Compliance Evaluator (01-bronze -> 02-silver).

Vyhodnocuje surový balíček běhu (run_manifest.json, dds_qos_audit.jsonl,
telemetry_raw.jsonl, isolation_audit.json) vůči compliance pravidlům:
  1. Izolace sběrnice: dds_external_rtps_observed_total == 0 a mode == strict
  2. DDS QoS shoda: přítomnost discovery událostí, 0x IncompatibleQos, shoda s qos_expected
  3. SLA telemetrie: ztrátovost a P99 latence dle zvoleného 5G profilu
Generuje compliance_report.json a compliance_report.html pro uložení do Kadi4Mat (02-silver).
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def evaluate_compliance_bundle(
    bundle_dir: Path,
    max_loss_pct: float = 1.0,
    max_p99_latency_ms: float = 50.0,
) -> Dict[str, Any]:
    """Vyhodnotí surový balíček v bundle_dir a zapíše compliance_report.json + .html."""
    manifest_path = bundle_dir / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    iso_path = bundle_dir / "isolation_audit.json"
    iso = json.loads(iso_path.read_text(encoding="utf-8")) if iso_path.exists() else {}

    qos_events = _load_jsonl(bundle_dir / "dds_qos_audit.jsonl")
    telemetry = _load_jsonl(bundle_dir / "telemetry_raw.jsonl")

    checks: List[Dict[str, Any]] = []

    # 1. Izolace sběrnice (nepřekročitelný invariant)
    leaks = int(iso.get("dds_external_rtps_observed_total", manifest.get("dds_external_rtps_observed_total", 0)))
    iso_mode = str(iso.get("isolation_mode", manifest.get("isolation_mode", "strict")))
    iso_ok = leaks == 0 and iso_mode == "strict"
    checks.append(
        {
            "check": "dds_isolation_guard",
            "status": "PASS" if iso_ok else "FAIL",
            "detail": f"mode={iso_mode}, external_rtps_observed={leaks} (required: strict and 0 leaks)",
        }
    )

    # 2. DDS QoS & Discovery audit
    incompatible = [e for e in qos_events if "INCOMPATIBLE" in str(e.get("event_type", "")).upper()]
    pubs = [e for e in qos_events if e.get("event_type") == "PUBLICATION_DISCOVERED"]
    subs = [e for e in qos_events if e.get("event_type") == "SUBSCRIPTION_DISCOVERED"]

    expected_qos = manifest.get("qos_expected") or {}
    qos_mismatches: List[str] = []
    if expected_qos:
        app_eps = [e for e in (pubs + subs) if not str(e.get("topic_name", "")).startswith("DCPS")]
        probe_eps = [e for e in app_eps if e.get("topic_name") == "robot/telemetry"]
        checked_eps = probe_eps if probe_eps else app_eps
        for ev in checked_eps:
            q = ev.get("qos") or {}
            if "reliability" in expected_qos:
                actual_rel = ""
                if isinstance(q.get("Reliability"), dict):
                    actual_rel = str(q["Reliability"].get("kind", "")).upper()
                elif "Reliability.Reliable" in q:
                    actual_rel = "RELIABLE"
                elif "Reliability.BestEffort" in q:
                    actual_rel = "BEST_EFFORT"
                if actual_rel and actual_rel != str(expected_qos["reliability"]).upper():
                    qos_mismatches.append(f"{ev.get('topic_name')}: reliability={actual_rel} != {expected_qos['reliability']}")
            if "durability" in expected_qos:
                actual_dur = ""
                if isinstance(q.get("Durability"), dict):
                    actual_dur = str(q["Durability"].get("kind", "")).upper()
                elif "Durability.TransientLocal" in q:
                    actual_dur = "TRANSIENT_LOCAL"
                elif "Durability.Volatile" in q:
                    actual_dur = "VOLATILE"
                if actual_dur and actual_dur != str(expected_qos["durability"]).upper():
                    qos_mismatches.append(f"{ev.get('topic_name')}: durability={actual_dur} != {expected_qos['durability']}")

    if incompatible or qos_mismatches:
        qos_status = "FAIL"
    elif not qos_events:
        qos_status = "WARN"
    else:
        qos_status = "PASS"

    checks.append(
        {
            "check": "dds_qos_compliance",
            "status": qos_status,
            "detail": (
                f"events={len(qos_events)} (pubs={len(pubs)}, subs={len(subs)}), "
                f"incompatible={len(incompatible)}, mismatches={len(qos_mismatches)}"
            ),
            "mismatches": qos_mismatches,
        }
    )

    # 3. SLA telemetrie (latence a ztrátovost)
    latencies = [float(t["latency_ms"]) for t in telemetry if "latency_ms" in t]
    seq_nums = [int(t["seq_num"]) for t in telemetry if "seq_num" in t]
    loss_pct = 0.0
    if seq_nums:
        expected_cnt = max(seq_nums) - min(seq_nums) + 1
        missed = max(0, expected_cnt - len(seq_nums))
        loss_pct = round((missed / expected_cnt) * 100.0, 3) if expected_cnt > 0 else 0.0
    p99_ms = _percentile(latencies, 99.0)
    avg_ms = round(sum(latencies) / len(latencies), 3) if latencies else 0.0

    if not telemetry:
        sla_status = "WARN"
        sla_detail = "No telemetry samples found in telemetry_raw.jsonl"
    elif loss_pct > max_loss_pct or p99_ms > max_p99_latency_ms:
        sla_status = "FAIL"
        sla_detail = f"samples={len(telemetry)}, loss={loss_pct}% (limit {max_loss_pct}%), p99={p99_ms} ms (limit {max_p99_latency_ms} ms)"
    else:
        sla_status = "PASS"
        sla_detail = f"samples={len(telemetry)}, loss={loss_pct}%, avg={avg_ms} ms, p99={p99_ms} ms"

    checks.append({"check": "sla_telemetry", "status": sla_status, "detail": sla_detail})

    statuses = {c["status"] for c in checks}
    if "FAIL" in statuses:
        verdict = "FAIL"
    elif "WARN" in statuses:
        verdict = "WARN"
    else:
        verdict = "PASS"

    report = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": manifest.get("run_id", bundle_dir.name),
        "project_id": manifest.get("project_id", ""),
        "site_profile": manifest.get("site_profile", "home"),
        "dds_vendor": manifest.get("dds_vendor", "CycloneDDS"),
        "network_5g_profile": manifest.get("network_5g_profile", ""),
        "pcap_mode": manifest.get("pcap_mode", "headers_only"),
        "verdict": verdict,
        "metrics": {
            "telemetry_samples": len(telemetry),
            "loss_pct": loss_pct,
            "avg_latency_ms": avg_ms,
            "p99_latency_ms": p99_ms,
            "qos_events_total": len(qos_events),
            "external_rtps_leaks": leaks,
        },
        "checks": checks,
    }

    json_path = bundle_dir / "compliance_report.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    rows = "\n".join(
        f"<tr><td><code>{html.escape(c['check'])}</code></td>"
        f"<td><b>{html.escape(c['status'])}</b></td>"
        f"<td>{html.escape(c['detail'])}</td></tr>"
        for c in checks
    )
    html_doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <title>Compliance Report – {html.escape(str(report['run_id']))}</title>
    <style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;}}
    table{{border-collapse:collapse;width:100%;margin-top:1rem;}}
    th,td{{border:1px solid #cbd5e1;padding:8px 10px;text-align:left;}}
    th{{background:#1e293b;color:#fff;}}</style></head><body>
    <h1>DDS Compliance Report: {html.escape(str(report['run_id']))}</h1>
    <p><b>Verdict:</b> {html.escape(verdict)} | <b>Site:</b> {html.escape(str(report['site_profile']))}
    | <b>Vendor:</b> {html.escape(str(report['dds_vendor']))} | <b>PCAP:</b> {html.escape(str(report['pcap_mode']))}</p>
    <table><thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead><tbody>{rows}</tbody></table>
    </body></html>"""
    html_path = bundle_dir / "compliance_report.html"
    html_path.write_text(html_doc, encoding="utf-8")

    return {"report": report, "json_path": json_path, "html_path": html_path}
