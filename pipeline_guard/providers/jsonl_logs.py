"""
JSONL Request Log TelemetryProvider for PipelineGuard.
Computes baseline vs. incident statistics, failing request samples, endpoint deltas,
and automatic anomaly detection from real structured JSONL HTTP logs.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pipeline_guard.providers.base import TelemetryProvider, parse_iso_timestamp


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(float(ordered[lo]), 2)
    frac = idx - lo
    interp = ordered[lo] * (1.0 - frac) + ordered[hi] * frac
    return round(float(interp), 2)


@dataclass
class LogEntry:
    timestamp: str
    ts: datetime
    service: str
    endpoint: str
    status_code: int
    latency_ms: float
    method: Optional[str] = None
    error: Optional[str] = None
    upstream: Optional[str] = None

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400 or bool(self.error)

    @property
    def is_5xx(self) -> bool:
        return self.status_code >= 500 or (self.status_code < 400 and bool(self.error))

    @property
    def is_4xx(self) -> bool:
        return 400 <= self.status_code < 500


class JsonlLogTelemetryProvider(TelemetryProvider):
    """
    TelemetryProvider backed by a real JSONL request log file.

    Expected JSONL fields per line:
      - timestamp (ISO-8601 string)
      - endpoint (str)
      - status_code (int)
      - latency_ms (float)
      - service (optional str, defaults to `default_service`)
      - method (optional str)
      - error (optional str)
      - upstream (optional str)
    """

    def __init__(
        self,
        log_path: str,
        default_service: str = "app",
        incident_window_minutes: int = 10,
        baseline_window_minutes: Optional[int] = None,
    ):
        self.log_path = Path(log_path).resolve()
        if not self.log_path.exists() or not self.log_path.is_file():
            raise FileNotFoundError(f"JSONL log file does not exist: {self.log_path}")

        self.default_service = default_service
        self.incident_window_minutes = incident_window_minutes
        self.baseline_window_minutes = baseline_window_minutes
        self.malformed_lines = 0

        self.entries = self._load_entries()
        if not self.entries:
            raise ValueError(f"No valid JSONL request entries found in '{self.log_path}'.")

        self.baseline_entries, self.incident_entries = self._split_windows(self.entries)

    def _load_entries(self) -> List[LogEntry]:
        parsed: List[LogEntry] = []
        with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    raw = json.loads(stripped)
                    ts_str = str(raw["timestamp"])
                    ts = parse_iso_timestamp(ts_str)
                    parsed.append(
                        LogEntry(
                            timestamp=ts_str,
                            ts=ts,
                            service=str(raw.get("service") or self.default_service),
                            endpoint=str(raw["endpoint"]),
                            status_code=int(raw["status_code"]),
                            latency_ms=float(raw.get("latency_ms", 0.0)),
                            method=raw.get("method"),
                            error=raw.get("error"),
                            upstream=raw.get("upstream"),
                        )
                    )
                except Exception:
                    self.malformed_lines += 1
        parsed.sort(key=lambda e: e.ts)
        return parsed

    def _split_windows(self, entries: List[LogEntry]) -> Tuple[List[LogEntry], List[LogEntry]]:
        max_ts = entries[-1].ts
        inc_start = max_ts - timedelta(minutes=self.incident_window_minutes)
        incident = [e for e in entries if e.ts >= inc_start]
        baseline = [e for e in entries if e.ts < inc_start]

        if self.baseline_window_minutes is not None and baseline:
            base_start = inc_start - timedelta(minutes=self.baseline_window_minutes)
            baseline = [e for e in baseline if e.ts >= base_start]

        # Fallback for short demo/test captures where all entries fall inside one window
        if not baseline:
            if len(entries) >= 4:
                split_idx = max(1, int(len(entries) * 0.7))
                baseline = entries[:split_idx]
                incident = entries[split_idx:]
            else:
                baseline = list(entries)
                incident = list(entries)

        return baseline, incident

    def _filter_entries(
        self,
        entries: List[LogEntry],
        service: Optional[str] = None,
        endpoint: Optional[str] = None,
    ) -> List[LogEntry]:
        svc_norm = service.lower().strip() if service else None
        out: List[LogEntry] = []
        for e in entries:
            if svc_norm and e.service.lower() != svc_norm:
                continue
            if endpoint and e.endpoint != endpoint:
                continue
            out.append(e)
        return out

    @staticmethod
    def _window_rps(entries: List[LogEntry]) -> float:
        if len(entries) < 2:
            return 0.0
        span = (entries[-1].ts - entries[0].ts).total_seconds()
        effective_span = max(span, 1.0)
        return round(len(entries) / effective_span, 3)

    @staticmethod
    def _bucketed_error_stats(entries: List[LogEntry]) -> Tuple[float, float]:
        if not entries:
            return 0.0, 0.0
        if len(entries) < 3:
            rate = sum(1 for e in entries if e.is_error) / len(entries)
            return round(rate, 4), 0.0

        min_ts = entries[0].ts
        max_ts = entries[-1].ts
        total_sec = max((max_ts - min_ts).total_seconds(), 1.0)
        bucket_sec = max(total_sec / min(len(entries), 10), 1.0)

        buckets: Dict[int, List[LogEntry]] = defaultdict(list)
        for e in entries:
            idx = int((e.ts - min_ts).total_seconds() // bucket_sec)
            buckets[idx].append(e)

        rates = [sum(1 for x in grp if x.is_error) / len(grp) for grp in buckets.values()]
        mean_err = sum(rates) / len(rates)
        variance = sum((r - mean_err) ** 2 for r in rates) / len(rates)
        return round(mean_err, 4), round(math.sqrt(variance), 4)

    def _error_rate_stats(
        self,
        service: str,
        endpoint: str,
        base: List[LogEntry],
        inc: List[LogEntry],
    ) -> Dict[str, Any]:
        mean_err, std_err = self._bucketed_error_stats(base)
        p99_err = round(min(1.0, mean_err + 3 * std_err), 4)
        inc_err = round(sum(1 for e in inc if e.is_error) / len(inc), 4) if inc else 0.0
        return {
            "service": service,
            "endpoint": endpoint,
            "baseline_sample_count": len(base),
            "incident_sample_count": len(inc),
            "mean_error_rate": mean_err,
            "std_error_rate": std_err,
            "p99_error_rate": p99_err,
            "incident_error_rate": inc_err,
            "baseline_status": "ESTABLISHED" if base else "NO_BASELINE_DATA",
        }

    def get_historical_error_rate(self, service: str, endpoint: str) -> Dict[str, Any]:
        base = self._filter_entries(self.baseline_entries, service=service, endpoint=endpoint)
        if not base:
            base = self._filter_entries(self.baseline_entries, endpoint=endpoint)
        inc = self._filter_entries(self.incident_entries, service=service, endpoint=endpoint)
        return self._error_rate_stats(service, endpoint, base, inc)

    @staticmethod
    def _latency_stats(
        service: str,
        endpoint: str,
        base: List[LogEntry],
        inc: List[LogEntry],
    ) -> Dict[str, Any]:
        base_lat = [e.latency_ms for e in base]
        inc_lat = [e.latency_ms for e in inc]
        return {
            "service": service,
            "endpoint": endpoint,
            "p50_ms": _percentile(base_lat, 50),
            "p95_ms": _percentile(base_lat, 95),
            "p99_ms": _percentile(base_lat, 99),
            "incident_p50_ms": _percentile(inc_lat, 50),
            "incident_p95_ms": _percentile(inc_lat, 95),
            "incident_p99_ms": _percentile(inc_lat, 99),
            "unit": "ms",
        }

    def get_latency_history(self, service: str, endpoint: str) -> Dict[str, Any]:
        base = self._filter_entries(self.baseline_entries, service=service, endpoint=endpoint)
        if not base:
            base = self._filter_entries(self.baseline_entries, endpoint=endpoint)
        inc = self._filter_entries(self.incident_entries, service=service, endpoint=endpoint)
        return self._latency_stats(service, endpoint, base, inc)

    def _baseline_stats(self, service: str, base: List[LogEntry], inc: List[LogEntry]) -> Dict[str, Any]:
        if not base and not inc:
            base = self.baseline_entries
            inc = self.incident_entries

        base_rps = self._window_rps(base)
        observed_rps = self._window_rps(inc)
        inc_err = (sum(1 for e in inc if e.is_error) / len(inc)) if inc else 0.0
        slo = 0.999
        allowed_err = 1.0 - slo
        burn_rate = round(inc_err / allowed_err, 2) if allowed_err > 0 else 1.0
        traffic_surge = base_rps > 0 and len(inc) >= 10 and observed_rps >= base_rps * 2.5

        return {
            "service": service,
            "baseline_rps": base_rps,
            "observed_rps": observed_rps,
            "slo_availability_target": slo,
            "error_budget_burn_rate": burn_rate,
            "traffic_surge_detected": traffic_surge,
        }

    def get_baseline_stats(self, service: str) -> Dict[str, Any]:
        base = self._filter_entries(self.baseline_entries, service=service)
        inc = self._filter_entries(self.incident_entries, service=service)
        return self._baseline_stats(service, base, inc)

    def inspect_endpoint_changes(
        self,
        service: str,
        current_endpoints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        base = self._filter_entries(self.baseline_entries, service=service)
        inc = self._filter_entries(self.incident_entries, service=service)

        base_eps = sorted({e.endpoint for e in base})
        inc_healthy_eps = {e.endpoint for e in inc if e.status_code != 404}
        inc_404_eps = {e.endpoint for e in inc if e.status_code == 404}

        active = set(current_endpoints) if current_endpoints is not None else inc_healthy_eps
        removed = sorted(ep for ep in base_eps if (ep in inc_404_eps and ep not in inc_healthy_eps) or ep not in active)
        added = sorted(ep for ep in inc_healthy_eps if ep not in base_eps)

        return {
            "service": service,
            "known_baseline_endpoints": base_eps,
            "removed_endpoints": removed,
            "added_endpoints": added,
        }

    @staticmethod
    def _extract_error_type(err_msg: Optional[str], status_code: int) -> str:
        if err_msg and ":" in err_msg:
            return err_msg.split(":", 1)[0].strip()
        if status_code == 404:
            return "NotFound"
        if status_code >= 500:
            return f"HTTP_{status_code}"
        return f"HTTP_{status_code}"

    def inspect_anomalous_requests(
        self,
        service: str,
        condition: Optional[str] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        inc = self._filter_entries(self.incident_entries, service=service)
        if not inc:
            inc = list(self.incident_entries)

        failing = [e for e in inc if e.is_error]
        if not failing:
            failing = [e for e in self._filter_entries(self.entries, service=service) if e.is_error]

        cond = condition.lower().strip() if condition else None
        if cond:
            filtered: List[LogEntry] = []
            for e in failing:
                err_lower = (e.error or "").lower()
                if cond in ("5xx", "error_rate_5xx") and e.is_5xx:
                    filtered.append(e)
                elif cond in ("4xx", "error_rate_4xx") and e.is_4xx:
                    filtered.append(e)
                elif cond in ("timeout", "latency") and (e.status_code in (503, 504) or "timeout" in err_lower or e.latency_ms >= 500):
                    filtered.append(e)
                elif cond in err_lower or cond in e.endpoint.lower() or cond == str(e.status_code):
                    filtered.append(e)
            failing = filtered

        # Deduplicate by (status_code, endpoint, error) keeping latest timestamp and occurrence count
        grouped: Dict[Tuple[int, str, str], Dict[str, Any]] = {}
        for e in failing:
            err_text = e.error or f"HTTP {e.status_code}"
            key = (e.status_code, e.endpoint, err_text)
            if key not in grouped:
                grouped[key] = {
                    "status_code": e.status_code,
                    "endpoint": e.endpoint,
                    "error_type": self._extract_error_type(e.error, e.status_code),
                    "error_message": err_text,
                    "timestamp": e.timestamp,
                    "count": 1,
                }
            else:
                grouped[key]["count"] += 1
                grouped[key]["timestamp"] = e.timestamp

        samples = sorted(grouped.values(), key=lambda x: x["count"], reverse=True)[:limit]
        return {
            "service": service,
            "condition": condition,
            "sample_count": len(samples),
            "samples": samples,
        }

    def check_dependency_health(
        self,
        upstream: str,
        downstream: Optional[str] = None,
    ) -> Dict[str, Any]:
        up_clean = upstream.lower().strip()
        inc = self._filter_entries(self.incident_entries, service=downstream) if downstream else self.incident_entries

        matched = [
            e for e in inc
            if (e.upstream and up_clean in e.upstream.lower())
            or (e.error and up_clean in e.error.lower())
        ]

        if not matched:
            return {
                "upstream_service": upstream,
                "downstream_service": downstream,
                "status": "HEALTHY",
                "error_rate": 0.0,
                "latency_p99_ms": 0.0,
                "issues": [],
            }

        err_count = sum(1 for e in matched if e.is_error)
        err_rate = round(err_count / len(matched), 4)
        p99 = _percentile([e.latency_ms for e in matched], 99)
        issues = list({e.error for e in matched if e.error})[:5]
        status = "DEGRADED" if err_rate >= 0.05 or p99 >= 1000.0 else "HEALTHY"

        return {
            "upstream_service": upstream,
            "downstream_service": downstream,
            "status": status,
            "error_rate": err_rate,
            "latency_p99_ms": p99,
            "issues": issues,
        }

    def detect_anomalies(
        self,
        service: Optional[str] = None,
        endpoint: Optional[str] = None,
        symptom: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Detects candidate anomalies comparing incident window vs. baseline window.
        Supports optional manual filtering/overrides (`service`, `endpoint`, `symptom`).
        """
        base_by_svc: Dict[str, List[LogEntry]] = defaultdict(list)
        base_by_svc_ep: Dict[Tuple[str, str], List[LogEntry]] = defaultdict(list)
        base_by_ep: Dict[str, List[LogEntry]] = defaultdict(list)
        for entry in self.baseline_entries:
            svc_key = entry.service.lower()
            base_by_svc[svc_key].append(entry)
            base_by_svc_ep[(svc_key, entry.endpoint)].append(entry)
            base_by_ep[entry.endpoint].append(entry)

        inc_by_svc: Dict[str, List[LogEntry]] = defaultdict(list)
        inc_by_svc_ep: Dict[Tuple[str, str], List[LogEntry]] = defaultdict(list)
        for entry in self.incident_entries:
            svc_key = entry.service.lower()
            inc_by_svc[svc_key].append(entry)
            inc_by_svc_ep[(svc_key, entry.endpoint)].append(entry)

        services = [service] if service else sorted({e.service for e in self.incident_entries})
        candidates: List[Tuple[float, Dict[str, Any]]] = []
        sym_lower = symptom.lower().strip() if symptom else None

        for svc in services:
            svc_key = svc.lower().strip()
            svc_base = base_by_svc.get(svc_key, [])
            svc_inc = inc_by_svc.get(svc_key, [])
            if not svc_inc:
                continue

            svc_stats = self._baseline_stats(svc, svc_base, svc_inc)
            eps = [endpoint] if endpoint else sorted({e.endpoint for e in svc_inc})

            # Check service-wide traffic surge with failures/slowness
            svc_err = sum(1 for e in svc_inc if e.is_error) / len(svc_inc)
            if svc_stats["traffic_surge_detected"] and (svc_err >= 0.05 or sym_lower in ("traffic", "surge", "rps")):
                top_ep = endpoint or max(eps, key=lambda ep: len(inc_by_svc_ep.get((svc_key, ep), [])))
                candidates.append((
                    200.0 + svc_stats["observed_rps"],
                    {
                        "service": svc,
                        "endpoint": top_ep,
                        "metric": "traffic_rps_and_errors",
                        "observed_value": svc_stats["observed_rps"],
                        "baseline_value": svc_stats["baseline_rps"],
                        "anomaly_type": "TRAFFIC_SURGE",
                    },
                ))

            for ep in eps:
                ep_inc = inc_by_svc_ep.get((svc_key, ep), [])
                if not ep_inc:
                    continue
                ep_base = base_by_svc_ep.get((svc_key, ep), [])
                stat_base = ep_base if ep_base else base_by_ep.get(ep, [])

                err_info = self._error_rate_stats(svc, ep, stat_base, ep_inc)
                lat_info = self._latency_stats(svc, ep, stat_base, ep_inc)

                inc_5xx = sum(1 for e in ep_inc if e.is_5xx) / len(ep_inc)
                inc_4xx = sum(1 for e in ep_inc if e.is_4xx) / len(ep_inc)
                inc_404 = sum(1 for e in ep_inc if e.status_code == 404) / len(ep_inc)
                base_non_404 = sum(1 for e in ep_base if e.status_code != 404)

                # Endpoint missing (worked in baseline, 404 now)
                if base_non_404 >= 2 and inc_404 >= 0.8:
                    candidates.append((
                        95.0,
                        {
                            "service": svc,
                            "endpoint": ep,
                            "metric": "error_rate_404",
                            "observed_value": round(inc_404, 4),
                            "baseline_value": err_info["mean_error_rate"],
                            "anomaly_type": "ENDPOINT_MISSING",
                        },
                    ))

                # 5xx spike
                if inc_5xx >= 0.05 and (
                    inc_5xx > max(err_info["p99_error_rate"], 0.02)
                    or sum(1 for e in ep_inc if e.is_5xx) >= 2
                ):
                    candidates.append((
                        80.0 + inc_5xx * 100.0,
                        {
                            "service": svc,
                            "endpoint": ep,
                            "metric": "error_rate_5xx",
                            "observed_value": round(inc_5xx, 4),
                            "baseline_value": err_info["mean_error_rate"],
                            "anomaly_type": "ERROR_RATE_SPIKE",
                        },
                    ))

                # 4xx spike (excluding 404 missing endpoint already recorded)
                if inc_4xx >= 0.05 and inc_404 < 0.8 and inc_4xx > max(err_info["p99_error_rate"], 0.02):
                    candidates.append((
                        70.0 + inc_4xx * 100.0,
                        {
                            "service": svc,
                            "endpoint": ep,
                            "metric": "error_rate_4xx",
                            "observed_value": round(inc_4xx, 4),
                            "baseline_value": err_info["mean_error_rate"],
                            "anomaly_type": "ERROR_RATE_SPIKE",
                        },
                    ))

                # Latency regression
                if lat_info["p95_ms"] > 0 and lat_info["incident_p95_ms"] > max(lat_info["p95_ms"] * 2.5, lat_info["p95_ms"] + 100.0):
                    candidates.append((
                        60.0 + (lat_info["incident_p95_ms"] / max(lat_info["p95_ms"], 1.0)),
                        {
                            "service": svc,
                            "endpoint": ep,
                            "metric": "latency_p95_ms",
                            "observed_value": lat_info["incident_p95_ms"],
                            "baseline_value": lat_info["p95_ms"],
                            "anomaly_type": "LATENCY_REGRESSION",
                        },
                    ))

        if sym_lower:
            candidates = [
                (score, anom)
                for score, anom in candidates
                if sym_lower in anom["metric"].lower() or sym_lower in anom["anomaly_type"].lower()
            ]

        # If manual service/endpoint/symptom were explicitly supplied and nothing tripped thresholds,
        # construct a targeted anomaly descriptor from the raw incident window so investigation still runs.
        if not candidates and (endpoint or symptom):
            target_svc = service or self.default_service
            target_ep = endpoint or self.incident_entries[-1].endpoint
            ep_inc = self._filter_entries(self.incident_entries, service=target_svc, endpoint=target_ep)
            err_rate = round(sum(1 for e in ep_inc if e.is_error) / len(ep_inc), 4) if ep_inc else 0.0
            metric_name = "latency_p95_ms" if (sym_lower and "lat" in sym_lower) else (
                "error_rate_4xx" if (sym_lower and "4xx" in sym_lower) else "error_rate_5xx"
            )
            anom_type = "LATENCY_REGRESSION" if metric_name == "latency_p95_ms" else "ERROR_RATE_SPIKE"
            obs_val = _percentile([e.latency_ms for e in ep_inc], 95) if metric_name == "latency_p95_ms" else err_rate
            candidates.append((
                10.0,
                {
                    "service": target_svc,
                    "endpoint": target_ep,
                    "metric": metric_name,
                    "observed_value": obs_val,
                    "anomaly_type": anom_type,
                },
            ))

        candidates.sort(key=lambda x: x[0], reverse=True)
        return [anom for _, anom in candidates]
