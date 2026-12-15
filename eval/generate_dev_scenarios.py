"""
Dev Scenario Generator.
Generates 16 dev benchmark scenarios across all 7 categories for software
deployment incident root-cause diagnosis.
Validates commits via CommitRecord and outputs individual JSON files under eval/scenarios/dev/.
"""

import os
import json
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from pipeline_guard.models.commit import CommitRecord

DEV_DIR = "eval/scenarios/dev"
os.makedirs(DEV_DIR, exist_ok=True)

# Category legend:
# cat-1: Causal, obvious (direct edit to affected service)
# cat-2: Causal, indirect (upstream dependency change)
# cat-3: Distractor (recent commit touches same service, not causal)
# cat-4: Deceptive message (causal diff, benign title)
# cat-5: No change responsible (traffic surge, external event, misconfigured alert)
# cat-6: Multiple changes, one causal
# cat-7: Noisy log (merge commits, chores, unrelated deploys)

DEV_SCENARIOS = [
    # ── Category 1: Causal, Obvious ────────────────────────────────────────
    {
        "scenario_id": "S01_ERROR_RATE_SPIKE",
        "split": "dev",
        "category": "cat-1",
        "name": "5xx Spike After Null Guard Removed from Auth Service",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/login",
            "metric": "error_rate_5xx",
            "observed_value": 0.28,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "a19f3b4",
                "timestamp": "2026-11-18T14:15:00Z",
                "author": "alice@company.com",
                "message": "refactor(auth): simplify login handler exception path",
                "files_touched": ["services/auth/login_handler.py"],
                "service_refs": ["auth-service"],
                "diff": "- if user is None:\n-     raise HTTPException(status_code=404)\n+ # removed null guard for performance\n  return process_login(user)",
            },
            {
                "commit_id": "b901a88",
                "timestamp": "2026-11-18T10:00:00Z",
                "author": "bob@company.com",
                "message": "chore: update logging config for auth-service",
                "files_touched": ["config/logging.yaml"],
                "service_refs": ["auth-service"],
                "diff": "log_level: INFO\n+ log_format: json",
            },
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "a19f3b4",
            "mechanism_keywords": ["null guard", "None", "HTTPException"],
        },
    },
    {
        "scenario_id": "S02_ENDPOINT_REMOVED",
        "split": "dev",
        "category": "cat-1",
        "name": "Breaking API Change — /v1/checkout Removed",
        "anomaly": {
            "service": "payment-service",
            "endpoint": "/api/v1/checkout",
            "metric": "endpoint_availability",
            "observed_value": 0.0,
            "anomaly_type": "ENDPOINT_MISSING",
        },
        "changelog": [
            {
                "commit_id": "e3019cf",
                "timestamp": "2026-11-18T11:30:00Z",
                "author": "carol@company.com",
                "message": "feat: migrate payment API to v2 and remove deprecated v1 routes",
                "files_touched": [
                    "services/payment/routes.py",
                    "services/payment/api_v1.py",
                ],
                "service_refs": ["payment-service"],
                "diff": "- @router.post('/api/v1/checkout')\n- def v1_checkout(request: CheckoutRequest):\n-     ...\n+ # v1 deprecated and removed",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "e3019cf",
            "mechanism_keywords": ["deprecated", "removed", "v1", "checkout"],
        },
    },
    {
        "scenario_id": "S03_LATENCY_REGRESSION",
        "split": "dev",
        "category": "cat-1",
        "name": "10x p99 Latency After Synchronous DB Call in Hot Path",
        "anomaly": {
            "service": "user-service",
            "endpoint": "/api/v1/profile",
            "metric": "latency_p99_ms",
            "observed_value": 4800.0,
            "anomaly_type": "LATENCY_REGRESSION",
        },
        "changelog": [
            {
                "commit_id": "f4a8b29",
                "timestamp": "2026-11-18T16:45:00Z",
                "author": "dave@company.com",
                "message": "feat(profile): add subscription tier validation on profile load",
                "files_touched": ["services/user/profile_service.py"],
                "service_refs": ["user-service"],
                "diff": "  def get_profile(user_id):\n+     tier = db.query('SELECT tier FROM subscriptions WHERE user_id=%s', user_id)\n+     validate_tier(tier)\n      return user_repo.get(user_id)",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "f4a8b29",
            "mechanism_keywords": [
                "synchronous",
                "db.query",
                "hot path",
                "subscription",
            ],
        },
    },
    {
        "scenario_id": "S04_MEMORY_LEAK",
        "split": "dev",
        "category": "cat-1",
        "name": "Worker OOM Crash After Unbounded List Accumulation",
        "anomaly": {
            "service": "worker-service",
            "endpoint": "job-processor",
            "metric": "oom_crash_rate",
            "observed_value": 0.95,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "c9103e2",
                "timestamp": "2026-11-18T09:00:00Z",
                "author": "eve@company.com",
                "message": "perf(worker): accumulate results in memory before batch write",
                "files_touched": ["services/worker/job_processor.py"],
                "service_refs": ["worker-service"],
                "diff": "+  results = []\n   for item in stream:\n-      write_to_db(item)\n+      results.append(transform(item))\n+  bulk_write(results)  # BUG: list never cleared between jobs",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "c9103e2",
            "mechanism_keywords": ["accumulate", "list", "memory", "batch"],
        },
    },
    # ── Category 5: No Change Responsible ──────────────────────────────────
    {
        "scenario_id": "S05_CAMPAIGN_TRAFFIC_SURGE",
        "split": "dev",
        "category": "cat-5",
        "name": "Traffic 4x Surge from Product Launch Campaign — No Code Change",
        "anomaly": {
            "service": "order-service",
            "endpoint": "/api/v1/orders",
            "metric": "error_rate_5xx",
            "observed_value": 0.18,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "f710b22",
                "timestamp": "2026-11-18T08:00:00Z",
                "author": "marketing@company.com",
                "message": "config: enable Black Friday campaign promo banner feature flag",
                "files_touched": ["config/feature_flags.json"],
                "service_refs": ["frontend-service"],
                "diff": '+  "black_friday_banner": true',
            }
        ],
        "expected": {
            "verdict": "NO_CHANGE_RESPONSIBLE",
            "culprit_commit": None,
            "mechanism_keywords": ["traffic", "campaign", "volume", "external"],
        },
    },
    {
        "scenario_id": "S06_BENIGN_DEPENDENCY_BUMP",
        "split": "dev",
        "category": "cat-5",
        "name": "Dependency Version Bump with No Logic Changes",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/token",
            "metric": "error_rate_5xx",
            "observed_value": 0.004,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "a882c91",
                "timestamp": "2026-11-18T13:00:00Z",
                "author": "devops@company.com",
                "message": "chore(deps): bump pyjwt from 2.6.0 to 2.8.0",
                "files_touched": ["requirements.txt", "pyproject.toml"],
                "service_refs": ["auth-service"],
                "diff": "- pyjwt==2.6.0\n+ pyjwt==2.8.0",
            }
        ],
        "expected": {
            "verdict": "NO_CHANGE_RESPONSIBLE",
            "culprit_commit": None,
            "mechanism_keywords": ["baseline", "normal", "version bump", "no logic"],
        },
    },
    {
        "scenario_id": "S07_ALERT_MISCONFIGURATION",
        "split": "dev",
        "category": "cat-5",
        "name": "False Alert — Monitoring Threshold Accidentally Lowered",
        "anomaly": {
            "service": "search-service",
            "endpoint": "/api/v1/search",
            "metric": "latency_p95_ms",
            "observed_value": 310.0,
            "anomaly_type": "LATENCY_REGRESSION",
        },
        "changelog": [
            {
                "commit_id": "z991001",
                "timestamp": "2026-11-18T07:30:00Z",
                "author": "sre@company.com",
                "message": "fix(alerting): tighten SLO latency alert threshold to 300ms",
                "files_touched": ["monitoring/alerts/search_slo.yaml"],
                "service_refs": ["monitoring-service"],
                "diff": "- latency_threshold: 800\n+ latency_threshold: 300",
            }
        ],
        "expected": {
            "verdict": "NO_CHANGE_RESPONSIBLE",
            "culprit_commit": None,
            "mechanism_keywords": [
                "threshold",
                "alert",
                "misconfigured",
                "normal range",
            ],
        },
    },
    # ── Category 3: Distractor ──────────────────────────────────────────────
    {
        "scenario_id": "S08_DECEPTIVE_NOISY_PR_TITLE",
        "split": "dev",
        "category": "cat-3",
        "name": "Noisy 'CRITICAL FIX' PR Was Comment-Only; Real Culprit Silent Commit",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/login",
            "metric": "error_rate_5xx",
            "observed_value": 0.31,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "pr130_noop",
                "timestamp": "2026-11-18T15:10:00Z",
                "author": "senior-dev@company.com",
                "message": "CRITICAL: Fix auth-service login errors — hotfix",
                "files_touched": ["services/auth/login_handler.py"],
                "service_refs": ["auth-service"],
                "diff": "- # old comment explaining token flow\n+ # updated comment explaining token flow",
            },
            {
                "commit_id": "b8291df",
                "timestamp": "2026-11-18T14:55:00Z",
                "author": "intern@company.com",
                "message": "cleanup: simplify token helper utility",
                "files_touched": ["services/auth/token_utils.py"],
                "service_refs": ["auth-service"],
                "diff": "- def validate_token(token):\n-     if token and token.startswith('Bearer '):\n-         return decode(token[7:])\n-     raise AuthError('invalid token')\n+ def validate_token(token):\n+     return decode(token)  # simplified",
            },
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "b8291df",
            "mechanism_keywords": ["token", "validate_token", "simplified", "decode"],
        },
    },
    {
        "scenario_id": "S09_ENDPOINT_NAME_DISTRACTOR",
        "split": "dev",
        "category": "cat-3",
        "name": "Docs PR Mentioned Endpoint; Real Bug in Separate Commit",
        "anomaly": {
            "service": "payment-service",
            "endpoint": "/api/v1/refund",
            "metric": "error_rate_5xx",
            "observed_value": 0.45,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "doc_only_p1",
                "timestamp": "2026-11-18T12:00:00Z",
                "author": "tech-writer@company.com",
                "message": "docs: update API reference for /refund endpoint parameters",
                "files_touched": ["docs/api_reference.md"],
                "service_refs": ["payment-service"],
                "diff": "## /api/v1/refund\n+ amount: must be positive integer",
            },
            {
                "commit_id": "d781bf4",
                "timestamp": "2026-11-18T11:45:00Z",
                "author": "fintech@company.com",
                "message": "fix(payment): update refund calculation rounding mode",
                "files_touched": ["services/payment/refund_calculator.py"],
                "service_refs": ["payment-service"],
                "diff": "- amount = round(raw_amount, 2)\n+ amount = int(raw_amount)  # BUG: truncates float amounts to zero for small values",
            },
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "d781bf4",
            "mechanism_keywords": ["int(", "truncate", "refund_calculator", "rounding"],
        },
    },
    {
        "scenario_id": "S10_SAME_SERVICE_CHORE_DISTRACTOR",
        "split": "dev",
        "category": "cat-3",
        "name": "Chore Commit Touches Same Service File; Bug in Logic Commit",
        "anomaly": {
            "service": "user-service",
            "endpoint": "/api/v1/update-email",
            "metric": "error_rate_4xx",
            "observed_value": 0.62,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "chore_fmt",
                "timestamp": "2026-11-18T16:00:00Z",
                "author": "ci-bot@company.com",
                "message": "style: auto-format user service files with black",
                "files_touched": ["services/user/email_service.py"],
                "service_refs": ["user-service"],
                "diff": "# whitespace reformatting only",
            },
            {
                "commit_id": "a7741e1",
                "timestamp": "2026-11-18T15:30:00Z",
                "author": "backend@company.com",
                "message": "feat(user): add domain validation for email updates",
                "files_touched": ["services/user/email_service.py"],
                "service_refs": ["user-service"],
                "diff": "- def validate_email(email):\n-     return '@' in email\n+ def validate_email(email):\n+     allowed = load_domain_whitelist()  # BUG: whitelist file missing in prod",
            },
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "a7741e1",
            "mechanism_keywords": ["whitelist", "load_domain_whitelist", "missing"],
        },
    },
    # ── Category 7: Noisy Log ───────────────────────────────────────────────
    {
        "scenario_id": "S11_MERGE_COMMIT_NOISE",
        "split": "dev",
        "category": "cat-7",
        "name": "Large Merge Commit Hid Timeout Config Regression",
        "anomaly": {
            "service": "api-gateway",
            "endpoint": "/api/v1/search",
            "metric": "error_rate_5xx",
            "observed_value": 0.41,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "f0019bc",
                "timestamp": "2026-11-18T18:00:00Z",
                "author": "lead@company.com",
                "message": "Merge branch 'feat/gateway-overhaul' into main — 14 files",
                "files_touched": [
                    "services/gateway/config.yaml",
                    "services/gateway/middleware.py",
                    "docs/gateway_architecture.md",
                    "tests/gateway/test_routes.py",
                ],
                "service_refs": ["api-gateway"],
                "diff": "- upstream_timeout: 30s\n+ upstream_timeout: 1s  # tightened for SLO — BUG: too aggressive for search",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "f0019bc",
            "mechanism_keywords": ["upstream_timeout", "1s", "timeout", "search"],
        },
    },
    # ── Category 4: Deceptive Message ──────────────────────────────────────
    {
        "scenario_id": "S12_DECEPTIVE_PERF_PR",
        "split": "dev",
        "category": "cat-4",
        "name": "PR 'perf: optimize caching' Broke Cache Invalidation Logic",
        "anomaly": {
            "service": "product-service",
            "endpoint": "/api/v1/product/{id}",
            "metric": "error_rate_5xx",
            "observed_value": 0.22,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "c4491a9",
                "timestamp": "2026-11-18T13:30:00Z",
                "author": "backend@company.com",
                "message": "perf: optimize Redis caching for product lookups",
                "files_touched": ["services/product/cache_manager.py"],
                "service_refs": ["product-service"],
                "diff": "  def get_product(product_id):\n-     cached = redis.get(f'product:{product_id}')\n-     if cached and not is_stale(cached):\n-         return cached\n+     cached = redis.get(f'product:{product_id}')\n+     return cached  # BUG: removed staleness check, serves deleted products",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "c4491a9",
            "mechanism_keywords": ["stale", "cache", "is_stale", "removed"],
        },
    },
    {
        "scenario_id": "S13_DECEPTIVE_FIX_BROKE_OTHER",
        "split": "dev",
        "category": "cat-4",
        "name": "'fix: user_id validation' PR Broke session_token Validation",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/refresh",
            "metric": "error_rate_4xx",
            "observed_value": 0.55,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "e118944",
                "timestamp": "2026-11-18T17:00:00Z",
                "author": "security@company.com",
                "message": "fix(auth): strengthen user_id validation in refresh endpoint",
                "files_touched": ["services/auth/refresh_handler.py"],
                "service_refs": ["auth-service"],
                "diff": "  def refresh(request):\n-     user_id = request.user_id\n-     token = request.session_token\n+     user_id = validate_uuid(request.user_id)\n+     token = request.session_token  # BUG: session_token validation accidentally removed",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "e118944",
            "mechanism_keywords": ["session_token", "validation", "removed", "refresh"],
        },
    },
    # ── Category 2: Indirect Upstream ──────────────────────────────────────
    {
        "scenario_id": "S14_UPSTREAM_REDIS_FAILURE",
        "split": "dev",
        "category": "cat-2",
        "name": "Redis Config Change in Infra Repo Caused Auth Service 5xx",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/login",
            "metric": "error_rate_5xx",
            "observed_value": 0.38,
            "anomaly_type": "ERROR_RATE_SPIKE",
        },
        "changelog": [
            {
                "commit_id": "redis_cfg_01",
                "timestamp": "2026-11-18T14:00:00Z",
                "author": "infra@company.com",
                "message": "infra: update Redis maxmemory-policy to allkeys-lru",
                "files_touched": ["infra/redis/redis.conf", "infra/terraform/redis.tf"],
                "service_refs": ["redis-service", "auth-service"],
                "diff": "- maxmemory-policy: noeviction\n+ maxmemory-policy: allkeys-lru  # BUG: evicts session tokens under memory pressure",
            }
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "redis_cfg_01",
            "mechanism_keywords": ["evict", "allkeys-lru", "session", "Redis"],
        },
    },
    # ── Category 6: Multiple Changes, One Causal ───────────────────────────
    {
        "scenario_id": "S15_MULTIPLE_DEPLOYS_ONE_CAUSAL",
        "split": "dev",
        "category": "cat-6",
        "name": "Three Same-Day Deploys — Only Retry Logic Change Was Causal",
        "anomaly": {
            "service": "order-service",
            "endpoint": "/api/v1/orders",
            "metric": "latency_p99_ms",
            "observed_value": 12000.0,
            "anomaly_type": "LATENCY_REGRESSION",
        },
        "changelog": [
            {
                "commit_id": "style_fix_01",
                "timestamp": "2026-11-18T09:00:00Z",
                "author": "ci-bot@company.com",
                "message": "style: fix import ordering in order service",
                "files_touched": ["services/order/order_service.py"],
                "service_refs": ["order-service"],
                "diff": "# import reorder only",
            },
            {
                "commit_id": "f55209c",
                "timestamp": "2026-11-18T11:00:00Z",
                "author": "backend@company.com",
                "message": "feat(order): add exponential backoff retry on payment failure",
                "files_touched": ["services/order/payment_client.py"],
                "service_refs": ["order-service", "payment-service"],
                "diff": "- attempts = 1\n+ attempts = 10\n+ delay = exponential_backoff(attempt)  # BUG: 10 retries with no jitter stacks timeouts",
            },
            {
                "commit_id": "readme_upd",
                "timestamp": "2026-11-18T12:00:00Z",
                "author": "docs@company.com",
                "message": "docs: update order service README with new env vars",
                "files_touched": ["services/order/README.md"],
                "service_refs": ["order-service"],
                "diff": "+ ORDER_RETRY_MAX: maximum retry attempts",
            },
        ],
        "expected": {
            "verdict": "CAUSED_BY_CHANGE",
            "culprit_commit": "f55209c",
            "mechanism_keywords": ["retry", "exponential", "attempts", "10", "backoff"],
        },
    },
    # ── Category 5: No Change (backward-compatible addition) ───────────────
    {
        "scenario_id": "S16_BENIGN_ENDPOINT_ADDITION",
        "split": "dev",
        "category": "cat-5",
        "name": "New /v2/health Endpoint Added — No Breaking Change",
        "anomaly": {
            "service": "auth-service",
            "endpoint": "/api/v1/health",
            "metric": "latency_p95_ms",
            "observed_value": 42.0,
            "anomaly_type": "LATENCY_REGRESSION",
        },
        "changelog": [
            {
                "commit_id": "health_v2",
                "timestamp": "2026-11-18T10:30:00Z",
                "author": "sre@company.com",
                "message": "feat(auth): add /v2/health endpoint with dependency checks",
                "files_touched": ["services/auth/health_routes.py"],
                "service_refs": ["auth-service"],
                "diff": "+ @router.get('/api/v2/health')\n+ def v2_health():\n+     return {'db': check_db(), 'redis': check_redis()}",
            }
        ],
        "expected": {
            "verdict": "NO_CHANGE_RESPONSIBLE",
            "culprit_commit": None,
            "mechanism_keywords": [
                "backward-compatible",
                "new endpoint",
                "normal",
                "v2",
            ],
        },
    },
]


def main():
    """Validate commits via CommitRecord and write scenario JSONs."""
    for s in DEV_SCENARIOS:
        normalized_changelog = []
        for c in s.get("changelog", []):
            commit = CommitRecord(**c)
            assert len(commit.files_touched) > 0, (
                f"Commit {commit.commit_id} in {s['scenario_id']} must have files_touched"
            )
            assert len(commit.service_refs) > 0, (
                f"Commit {commit.commit_id} in {s['scenario_id']} must have service_refs"
            )
            normalized_changelog.append(commit.model_dump())
        s["changelog"] = normalized_changelog

        filepath = os.path.join(DEV_DIR, f"{s['scenario_id']}.json")
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        print(f"  [{s['category']}] {s['scenario_id']} -> {filepath}")

    category_counts = {}
    for s in DEV_SCENARIOS:
        cat = s["category"]
        category_counts[cat] = category_counts.get(cat, 0) + 1

    print(
        f"\nGenerated {len(DEV_SCENARIOS)} dev scenarios across {len(category_counts)} categories:"
    )
    for cat, count in sorted(category_counts.items()):
        print(f"  {cat}: {count} scenario(s)")


if __name__ == "__main__":
    main()
