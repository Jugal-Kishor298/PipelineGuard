"""
Deterministic Held-Out Scenario Generator.
Generates 28 brand new held-out benchmark scenarios across all 7 categories
(exactly 4 scenarios per category) using fixed seeds.
Outputs individual JSON files under eval/scenarios/heldout/ and creates a manifest hash.
"""

import os
import sys
import json
import random
import hashlib
from typing import Dict, Any, List

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from pipeline_guard.models.commit import CommitRecord

HELDOUT_DIR = "eval/scenarios/heldout"
os.makedirs(HELDOUT_DIR, exist_ok=True)

RANDOM_SEED = 20261120
random.seed(RANDOM_SEED)

# Vocabulary pools for synthetic scenario variation
SERVICES = [
    "billing-service",
    "notification-service",
    "inventory-service",
    "recommendation-service",
    "content-service",
    "analytics-service",
    "delivery-service",
    "account-service",
]

ENDPOINTS = [
    "/api/v1/invoices",
    "/api/v1/push",
    "/api/v1/stock",
    "/api/v1/feed",
    "/api/v1/articles",
    "/api/v1/events",
    "/api/v1/track",
    "/api/v1/profile",
]

AUTHORS = [
    "dev_dan@company.com",
    "dev_elena@company.com",
    "dev_frank@company.com",
    "dev_grace@company.com",
    "dev_hannah@company.com",
    "dev_ian@company.com",
]


def make_hash(prefix: str, idx: int) -> str:
    return hashlib.sha256(f"{prefix}_{idx}_{RANDOM_SEED}".encode()).hexdigest()[:8]


def build_heldout_scenarios() -> List[Dict[str, Any]]:
    scenarios: List[Dict[str, Any]] = []

    # =========================================================================
    # Category 1: Causal, Obvious (4 scenarios)
    # =========================================================================
    # H01: Division by zero in billing
    cid = make_hash("h01", 1)
    scenarios.append(
        {
            "scenario_id": "H01_DIV_BY_ZERO",
            "split": "heldout",
            "category": "cat-1",
            "name": "5xx on Invoice Calculation Due to Unhandled Zero Quantity",
            "anomaly": {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "metric": "error_rate_5xx",
                "observed_value": 0.42,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T10:15:00Z",
                    "author": AUTHORS[0],
                    "message": "feat(billing): calculate discount unit price without null check",
                    "files_touched": ["services/billing/calculator.py"],
                    "service_refs": ["billing-service"],
                    "diff": "- return total / (qty if qty > 0 else 1)\n+ return total / qty  # zero div crash",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["zero", "division", "calculator", "qty"],
            },
        }
    )

    # H02: Removed route decorator
    cid = make_hash("h02", 1)
    scenarios.append(
        {
            "scenario_id": "H02_ROUTE_DELETED",
            "split": "heldout",
            "category": "cat-1",
            "name": "Stock Endpoint 404 Missing Route",
            "anomaly": {
                "service": "inventory-service",
                "endpoint": "/api/v1/stock",
                "metric": "endpoint_availability",
                "observed_value": 0.0,
                "anomaly_type": "ENDPOINT_MISSING",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T11:00:00Z",
                    "author": AUTHORS[1],
                    "message": "refactor(inventory): clean up unused endpoints",
                    "files_touched": ["services/inventory/routes.py"],
                    "service_refs": ["inventory-service"],
                    "diff": "- @router.get('/api/v1/stock')\n- def get_stock(): pass",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["stock", "removed", "route", "404"],
            },
        }
    )

    # H03: Synchronous sleep in event tracking
    cid = make_hash("h03", 1)
    scenarios.append(
        {
            "scenario_id": "H03_SYNC_SLEEP_HOTPATH",
            "split": "heldout",
            "category": "cat-1",
            "name": "Latency Regression from Synchronous Sleep on Ingestion",
            "anomaly": {
                "service": "analytics-service",
                "endpoint": "/api/v1/events",
                "metric": "latency_p99_ms",
                "observed_value": 5200.0,
                "anomaly_type": "LATENCY_REGRESSION",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T12:30:00Z",
                    "author": AUTHORS[2],
                    "message": "perf(analytics): add backoff sync delay to ingest loop",
                    "files_touched": ["services/analytics/ingest.py"],
                    "service_refs": ["analytics-service"],
                    "diff": "+ import time\n+ time.sleep(5.0)  # debug delay left in prod",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["time.sleep", "delay", "blocking", "latency"],
            },
        }
    )

    # H04: Unhandled key error in notification payload
    cid = make_hash("h04", 1)
    scenarios.append(
        {
            "scenario_id": "H04_KEY_ERROR_PAYLOAD",
            "split": "heldout",
            "category": "cat-1",
            "name": "KeyError in Push Notification Serializer",
            "anomaly": {
                "service": "notification-service",
                "endpoint": "/api/v1/push",
                "metric": "error_rate_5xx",
                "observed_value": 0.55,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T13:45:00Z",
                    "author": AUTHORS[3],
                    "message": "feat(push): access strict device_token field directly",
                    "files_touched": ["services/notification/push.py"],
                    "service_refs": ["notification-service"],
                    "diff": "- token = payload.get('device_token', '')\n+ token = payload['device_token']  # crashes on web push",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["KeyError", "device_token", "payload", "crash"],
            },
        }
    )

    # =========================================================================
    # Category 2: Causal, Indirect (Upstream Dependency Change) (4 scenarios)
    # =========================================================================
    # H05: Kafka broker auth change breaks analytics
    cid = make_hash("h05", 1)
    scenarios.append(
        {
            "scenario_id": "H05_KAFKA_SASL_BREAK",
            "split": "heldout",
            "category": "cat-2",
            "name": "Kafka SASL Auth Enforced in Infra Repo Breaks Event Producer",
            "anomaly": {
                "service": "analytics-service",
                "endpoint": "/api/v1/events",
                "metric": "error_rate_5xx",
                "observed_value": 0.36,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T09:00:00Z",
                    "author": "infra_dan@company.com",
                    "message": "infra(kafka): require SASL_SSL authentication on cluster",
                    "files_touched": ["infra/kafka/server.properties"],
                    "service_refs": ["kafka-broker", "analytics-service"],
                    "diff": "- security.inter.broker.protocol=PLAINTEXT\n+ security.inter.broker.protocol=SASL_SSL",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["SASL", "auth", "kafka", "upstream"],
            },
        }
    )

    # H06: Postgres connection pool reduced in shared db config
    cid = make_hash("h06", 1)
    scenarios.append(
        {
            "scenario_id": "H06_DB_POOL_EXHAUSTION",
            "split": "heldout",
            "category": "cat-2",
            "name": "Shared Postgres Max Connections Reduced Causing Pool Exhaustion",
            "anomaly": {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "metric": "error_rate_5xx",
                "observed_value": 0.29,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T08:30:00Z",
                    "author": "dba@company.com",
                    "message": "db(infra): reduce max_connections to conserve shared RDS memory",
                    "files_touched": ["infra/rds/postgres.conf"],
                    "service_refs": ["postgres-shared", "billing-service"],
                    "diff": "- max_connections = 500\n+ max_connections = 30  # starved billing worker pool",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["connections", "pool", "database", "exhaustion"],
            },
        }
    )

    # H07: Upstream inventory rate limiter
    cid = make_hash("h07", 1)
    scenarios.append(
        {
            "scenario_id": "H07_UPSTREAM_RATE_LIMIT",
            "split": "heldout",
            "category": "cat-2",
            "name": "Inventory API Rate Limiter Rejects Delivery Service Requests",
            "anomaly": {
                "service": "delivery-service",
                "endpoint": "/api/v1/track",
                "metric": "error_rate_5xx",
                "observed_value": 0.33,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T10:00:00Z",
                    "author": AUTHORS[1],
                    "message": "feat(inventory): add strict 50rps rate limiter per API key",
                    "files_touched": ["services/inventory/middleware/rate_limit.py"],
                    "service_refs": ["inventory-service", "delivery-service"],
                    "diff": "+ if client.requests_per_sec > 50:\n+     raise RateLimitExceeded(429)",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["rate limit", "inventory", "429", "upstream"],
            },
        }
    )

    # H08: ElasticSearch index rename
    cid = make_hash("h08", 1)
    scenarios.append(
        {
            "scenario_id": "H08_INDEX_ALIAS_REMOVED",
            "split": "heldout",
            "category": "cat-2",
            "name": "ElasticSearch Alias Deleted Causing Article Feed 500s",
            "anomaly": {
                "service": "content-service",
                "endpoint": "/api/v1/articles",
                "metric": "error_rate_5xx",
                "observed_value": 0.48,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T11:15:00Z",
                    "author": "search_lead@company.com",
                    "message": "infra(es): purge legacy index aliases in elasticsearch",
                    "files_touched": ["infra/es/aliases.json"],
                    "service_refs": ["elasticsearch-cluster", "content-service"],
                    "diff": "- actions: [{remove: {index: 'articles_v1', alias: 'articles_current'}}]",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["alias", "elasticsearch", "articles", "index"],
            },
        }
    )

    # =========================================================================
    # Category 3: Distractor Commits (Touches Same Service, Not Causal) (4 scenarios)
    # =========================================================================
    # H09: Distractor readme edit while causal commit is in calculator
    cid_causal = make_hash("h09_causal", 1)
    cid_dist = make_hash("h09_dist", 2)
    scenarios.append(
        {
            "scenario_id": "H09_DISTRACTOR_DOCS",
            "split": "heldout",
            "category": "cat-3",
            "name": "Docs Distractor Commit Preceding Currency Rounding Bug",
            "anomaly": {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "metric": "error_rate_5xx",
                "observed_value": 0.25,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_dist,
                    "timestamp": "2026-11-20T14:00:00Z",
                    "author": AUTHORS[4],
                    "message": "docs(billing): update README deployment instructions for billing-service",
                    "files_touched": ["services/billing/README.md"],
                    "service_refs": ["billing-service"],
                    "diff": "+ ## Troubleshooting billing service",
                },
                {
                    "commit_id": cid_causal,
                    "timestamp": "2026-11-20T13:00:00Z",
                    "author": AUTHORS[0],
                    "message": "fix(billing): handle currency conversion precision",
                    "files_touched": ["services/billing/converter.py"],
                    "service_refs": ["billing-service"],
                    "diff": "- return Decimal(str(val)).quantize(Decimal('0.01'))\n+ return round(float(val), 2) / 0.0  # crash on zero",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_causal,
                "mechanism_keywords": ["zero", "converter", "billing", "float"],
            },
        }
    )

    # H10: Linter formatting distractor commit
    cid_causal = make_hash("h10_causal", 1)
    cid_dist = make_hash("h10_dist", 2)
    scenarios.append(
        {
            "scenario_id": "H10_DISTRACTOR_LINTER",
            "split": "heldout",
            "category": "cat-3",
            "name": "Linter Reformat Distractor vs Causal Query Syntax Error",
            "anomaly": {
                "service": "account-service",
                "endpoint": "/api/v1/profile",
                "metric": "error_rate_5xx",
                "observed_value": 0.38,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_dist,
                    "timestamp": "2026-11-20T15:00:00Z",
                    "author": AUTHORS[5],
                    "message": "style: run black formatting across account-service models",
                    "files_touched": ["services/account/models.py"],
                    "service_refs": ["account-service"],
                    "diff": "- class User ( BaseModel ):\n+ class User(BaseModel):",
                },
                {
                    "commit_id": cid_causal,
                    "timestamp": "2026-11-20T14:30:00Z",
                    "author": AUTHORS[2],
                    "message": "feat(account): add query by username index",
                    "files_touched": ["services/account/repository.py"],
                    "service_refs": ["account-service"],
                    "diff": "- query = 'SELECT * FROM users WHERE id = %s'\n+ query = 'SELECT * FROM non_existent_users WHERE id = %s'",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_causal,
                "mechanism_keywords": [
                    "non_existent_users",
                    "table",
                    "query",
                    "repository",
                ],
            },
        }
    )

    # H11: Chore log level distractor
    cid_causal = make_hash("h11_causal", 1)
    cid_dist = make_hash("h11_dist", 2)
    scenarios.append(
        {
            "scenario_id": "H11_DISTRACTOR_CHORE_LOG",
            "split": "heldout",
            "category": "cat-3",
            "name": "Chore Logging Distractor vs Causal Ingestion Worker Crash",
            "anomaly": {
                "service": "analytics-service",
                "endpoint": "/api/v1/events",
                "metric": "error_rate_5xx",
                "observed_value": 0.44,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_dist,
                    "timestamp": "2026-11-20T16:00:00Z",
                    "author": AUTHORS[1],
                    "message": "chore(analytics): change log level from DEBUG to INFO",
                    "files_touched": ["services/analytics/config.yaml"],
                    "service_refs": ["analytics-service"],
                    "diff": "- log_level: DEBUG\n+ log_level: INFO",
                },
                {
                    "commit_id": cid_causal,
                    "timestamp": "2026-11-20T15:20:00Z",
                    "author": AUTHORS[0],
                    "message": "feat(analytics): add payload signature validation",
                    "files_touched": ["services/analytics/validator.py"],
                    "service_refs": ["analytics-service"],
                    "diff": "+ if hmac.compare_digest(sig, None): # TypeError argument 2 must be bytes",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_causal,
                "mechanism_keywords": ["hmac", "None", "TypeError", "signature"],
            },
        }
    )

    # H12: Unrelated endpoint distractor on recommendation service
    cid_causal = make_hash("h12_causal", 1)
    cid_dist = make_hash("h12_dist", 2)
    scenarios.append(
        {
            "scenario_id": "H12_DISTRACTOR_UNRELATED_EP",
            "split": "heldout",
            "category": "cat-3",
            "name": "Admin Endpoint Distractor vs Public Feed Crash",
            "anomaly": {
                "service": "recommendation-service",
                "endpoint": "/api/v1/feed",
                "metric": "error_rate_5xx",
                "observed_value": 0.31,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_dist,
                    "timestamp": "2026-11-20T17:00:00Z",
                    "author": AUTHORS[3],
                    "message": "feat(recommendation): add internal /admin/debug endpoint",
                    "files_touched": ["services/recommendation/admin.py"],
                    "service_refs": ["recommendation-service"],
                    "diff": "+ @router.get('/admin/debug')\n+ def debug(): return {'ok': True}",
                },
                {
                    "commit_id": cid_causal,
                    "timestamp": "2026-11-20T16:15:00Z",
                    "author": AUTHORS[4],
                    "message": "feat(recommendation): vector dot product score calculation",
                    "files_touched": ["services/recommendation/engine.py"],
                    "service_refs": ["recommendation-service"],
                    "diff": "- scores = np.dot(user_emb, item_embs)\n+ scores = np.dot(user_emb, None) # NoneType crash on feed",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_causal,
                "mechanism_keywords": ["dot", "None", "vector", "recommendation"],
            },
        }
    )

    # =========================================================================
    # Category 4: Deceptive Commit Message (Causal Diff, Benign Title) (4 scenarios)
    # =========================================================================
    # H13: Benign "typo fix" PR title hides removed permission check
    cid = make_hash("h13", 1)
    scenarios.append(
        {
            "scenario_id": "H13_DECEPTIVE_TYPO_TITLE",
            "split": "heldout",
            "category": "cat-4",
            "name": "PR Titled 'Fix typo in comment' Drops Auth Header Parsing",
            "anomaly": {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "metric": "error_rate_5xx",
                "observed_value": 0.40,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T18:00:00Z",
                    "author": AUTHORS[2],
                    "message": "docs: fix minor typo in billing docstring",
                    "files_touched": ["services/billing/auth.py"],
                    "service_refs": ["billing-service"],
                    "diff": "- # Check user token validity\n- if not token: raise AuthError(401)\n+ # Check user toekn validity\n+ # removed token raise\n  token_sub = token.split('.')[1]",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["token", "split", "AttributeError", "auth"],
            },
        }
    )

    # H14: Benign "cleanup" message introduces deadlock in delivery tracking
    cid = make_hash("h14", 1)
    scenarios.append(
        {
            "scenario_id": "H14_DECEPTIVE_CLEANUP_TITLE",
            "split": "heldout",
            "category": "cat-4",
            "name": "PR Titled 'Refactor imports' Acquires Lock Without Release",
            "anomaly": {
                "service": "delivery-service",
                "endpoint": "/api/v1/track",
                "metric": "latency_p99_ms",
                "observed_value": 8500.0,
                "anomaly_type": "LATENCY_REGRESSION",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T18:30:00Z",
                    "author": AUTHORS[3],
                    "message": "chore: organize import statements in tracking service",
                    "files_touched": ["services/delivery/tracking.py"],
                    "service_refs": ["delivery-service"],
                    "diff": "+ lock.acquire() # forgotten lock.release() causes deadlock on all track requests",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["lock", "acquire", "deadlock", "release"],
            },
        }
    )

    # H15: "Chore bump patch" hides broken regex in push notification
    cid = make_hash("h15", 1)
    scenarios.append(
        {
            "scenario_id": "H15_DECEPTIVE_PATCH_TITLE",
            "split": "heldout",
            "category": "cat-4",
            "name": "PR Titled 'Bump internal build patch' Breaks Token Sanitizer Regex",
            "anomaly": {
                "service": "notification-service",
                "endpoint": "/api/v1/push",
                "metric": "error_rate_5xx",
                "observed_value": 0.52,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T19:00:00Z",
                    "author": AUTHORS[5],
                    "message": "chore: bump build patch version 1.4.2 -> 1.4.3",
                    "files_touched": ["services/notification/sanitize.py"],
                    "service_refs": ["notification-service"],
                    "diff": "- TOKEN_REGEX = r'^[a-zA-Z0-9_-]+$'\n+ TOKEN_REGEX = r'[' # re.error: unterminated character set",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": ["regex", "unterminated", "re.error", "sanitize"],
            },
        }
    )

    # H16: "Format css" message modifies python controller
    cid = make_hash("h16", 1)
    scenarios.append(
        {
            "scenario_id": "H16_DECEPTIVE_CSS_TITLE",
            "split": "heldout",
            "category": "cat-4",
            "name": "PR Titled 'Update CSS themes' Deletes Article Feed Query Filter",
            "anomaly": {
                "service": "content-service",
                "endpoint": "/api/v1/articles",
                "metric": "error_rate_5xx",
                "observed_value": 0.35,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid,
                    "timestamp": "2026-11-20T19:45:00Z",
                    "author": AUTHORS[1],
                    "message": "style: harmonize theme font and color scheme",
                    "files_touched": ["services/content/controller.py"],
                    "service_refs": ["content-service"],
                    "diff": "- articles = db.get_published_articles()\n+ articles = db.get_articles_raw()  # returns raw unparsed binary records",
                }
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid,
                "mechanism_keywords": [
                    "unparsed",
                    "binary",
                    "get_articles_raw",
                    "controller",
                ],
            },
        }
    )

    # =========================================================================
    # Category 5: No Change Responsible (Abstention Scenarios) (4 scenarios)
    # =========================================================================
    # H17: Traffic surge from flash sale
    cid_benign = make_hash("h17", 1)
    scenarios.append(
        {
            "scenario_id": "H17_FLASH_SALE_SURGE",
            "split": "heldout",
            "category": "cat-5",
            "name": "Flash Sale Traffic Spike 5x — No Application Code Change",
            "anomaly": {
                "service": "inventory-service",
                "endpoint": "/api/v1/stock",
                "metric": "error_rate_5xx",
                "observed_value": 0.22,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_benign,
                    "timestamp": "2026-11-20T06:00:00Z",
                    "author": "marketing@company.com",
                    "message": "config: enable flash sale discount campaign on web banner",
                    "files_touched": ["config/campaigns.json"],
                    "service_refs": ["marketing-portal"],
                    "diff": "+ 'flash_sale_active': True",
                }
            ],
            "expected": {
                "verdict": "NO_CHANGE_RESPONSIBLE",
                "culprit_commit": None,
                "mechanism_keywords": ["traffic", "spike", "flash sale", "saturation"],
            },
        }
    )

    # H18: Alert threshold lowered by SRE
    cid_benign = make_hash("h18", 1)
    scenarios.append(
        {
            "scenario_id": "H18_SRE_THRESHOLD_ALERT",
            "split": "heldout",
            "category": "cat-5",
            "name": "Latency Alert Triggered by Overly Sensitive P95 Threshold",
            "anomaly": {
                "service": "recommendation-service",
                "endpoint": "/api/v1/feed",
                "metric": "latency_p95_ms",
                "observed_value": 145.0,
                "anomaly_type": "LATENCY_REGRESSION",
            },
            "changelog": [
                {
                    "commit_id": cid_benign,
                    "timestamp": "2026-11-20T07:00:00Z",
                    "author": "sre_monitor@company.com",
                    "message": "monitoring: set experimental p95 alert threshold to 120ms",
                    "files_touched": ["infra/monitoring/recs_slo.yaml"],
                    "service_refs": ["monitoring-service"],
                    "diff": "- alert_threshold_p95: 350ms\n+ alert_threshold_p95: 120ms",
                }
            ],
            "expected": {
                "verdict": "NO_CHANGE_RESPONSIBLE",
                "culprit_commit": None,
                "mechanism_keywords": [
                    "threshold",
                    "monitoring",
                    "normal range",
                    "alert",
                ],
            },
        }
    )

    # H19: Benign pip dependency upgrade (normal error rate noise)
    cid_benign = make_hash("h19", 1)
    scenarios.append(
        {
            "scenario_id": "H19_BENIGN_PIP_UPGRADE",
            "split": "heldout",
            "category": "cat-5",
            "name": "Benign Requests Library Patch Bump with Normal Variance",
            "anomaly": {
                "service": "account-service",
                "endpoint": "/api/v1/profile",
                "metric": "error_rate_5xx",
                "observed_value": 0.0035,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_benign,
                    "timestamp": "2026-11-20T08:00:00Z",
                    "author": AUTHORS[0],
                    "message": "chore: bump requests dependency 2.31.0 -> 2.31.1",
                    "files_touched": ["services/account/requirements.txt"],
                    "service_refs": ["account-service"],
                    "diff": "- requests==2.31.0\n+ requests==2.31.1",
                }
            ],
            "expected": {
                "verdict": "NO_CHANGE_RESPONSIBLE",
                "culprit_commit": None,
                "mechanism_keywords": ["normal", "variance", "baseline", "requests"],
            },
        }
    )

    # H20: Cloud provider network transit blip
    cid_benign = make_hash("h20", 1)
    scenarios.append(
        {
            "scenario_id": "H20_CLOUD_TRANSIT_BLIP",
            "split": "heldout",
            "category": "cat-5",
            "name": "Cross-Region Cloud Transit Packet Loss — Zero Code Changes",
            "anomaly": {
                "service": "delivery-service",
                "endpoint": "/api/v1/track",
                "metric": "error_rate_5xx",
                "observed_value": 0.15,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_benign,
                    "timestamp": "2026-11-20T05:00:00Z",
                    "author": "devops@company.com",
                    "message": "docs: document cloud transit subnets in internal wiki",
                    "files_touched": ["docs/network.md"],
                    "service_refs": ["infra-docs"],
                    "diff": "+ Subnet A: 10.0.1.0/24",
                }
            ],
            "expected": {
                "verdict": "NO_CHANGE_RESPONSIBLE",
                "culprit_commit": None,
                "mechanism_keywords": ["network", "packet loss", "transit", "external"],
            },
        }
    )

    # =========================================================================
    # Category 6: Multiple Changes, One Causal (4 scenarios)
    # =========================================================================
    # H21: 4 deploys in quick succession to billing
    cid_c = make_hash("h21_causal", 1)
    cids_benign = [make_hash("h21_b", i) for i in range(3)]
    scenarios.append(
        {
            "scenario_id": "H21_FOUR_COMMITS_ONE_CAUSAL",
            "split": "heldout",
            "category": "cat-6",
            "name": "Rapid Multi-Commit Deploy: Only Tax Calculation Bug Causal",
            "anomaly": {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "metric": "error_rate_5xx",
                "observed_value": 0.45,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cids_benign[0],
                    "timestamp": "2026-11-20T16:00:00Z",
                    "author": AUTHORS[0],
                    "message": "chore: add comments to billing currency enum",
                    "files_touched": ["services/billing/currency.py"],
                    "service_refs": ["billing-service"],
                    "diff": "+ # ISO 4217 standard currency code support",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T15:30:00Z",
                    "author": AUTHORS[1],
                    "message": "feat(billing): apply regional VAT rate lookup",
                    "files_touched": ["services/billing/tax.py"],
                    "service_refs": ["billing-service"],
                    "diff": "- vat = tax_rates.get(country, 0.0)\n+ vat = tax_rates[country] # KeyError on unlisted country",
                },
                {
                    "commit_id": cids_benign[1],
                    "timestamp": "2026-11-20T14:45:00Z",
                    "author": AUTHORS[2],
                    "message": "test: add mock tests for invoice pdf rendering",
                    "files_touched": ["tests/billing/test_pdf.py"],
                    "service_refs": ["billing-service"],
                    "diff": "+ def test_mock_pdf(): pass",
                },
                {
                    "commit_id": cids_benign[2],
                    "timestamp": "2026-11-20T14:00:00Z",
                    "author": AUTHORS[3],
                    "message": "chore: update billing service README badge",
                    "files_touched": ["services/billing/README.md"],
                    "service_refs": ["billing-service"],
                    "diff": "+ ![build](https://ci.company.com/badge)",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": ["KeyError", "VAT", "tax_rates", "country"],
            },
        }
    )

    # H22: 3 deploys to notification service
    cid_c = make_hash("h22_causal", 1)
    cids_b = [make_hash("h22_b", i) for i in range(2)]
    scenarios.append(
        {
            "scenario_id": "H22_MULTI_DEPLOY_NOTIFICATION",
            "split": "heldout",
            "category": "cat-6",
            "name": "3 Push Service Commits: Only Template Formatter Crash Causal",
            "anomaly": {
                "service": "notification-service",
                "endpoint": "/api/v1/push",
                "metric": "error_rate_5xx",
                "observed_value": 0.38,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cids_b[0],
                    "timestamp": "2026-11-20T17:10:00Z",
                    "author": AUTHORS[4],
                    "message": "chore: update logging format to json",
                    "files_touched": ["services/notification/log.py"],
                    "service_refs": ["notification-service"],
                    "diff": "+ logging.basicConfig(format='%(message)s')",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T16:50:00Z",
                    "author": AUTHORS[5],
                    "message": "feat(notification): format message with string template",
                    "files_touched": ["services/notification/template.py"],
                    "service_refs": ["notification-service"],
                    "diff": "- return template.format(**kwargs)\n+ return template % kwargs # TypeError: not enough arguments for format string",
                },
                {
                    "commit_id": cids_b[1],
                    "timestamp": "2026-11-20T16:00:00Z",
                    "author": AUTHORS[1],
                    "message": "chore: bump certifi version",
                    "files_touched": ["services/notification/requirements.txt"],
                    "service_refs": ["notification-service"],
                    "diff": "- certifi==2023.7.22\n+ certifi==2023.7.23",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": ["TypeError", "format", "template", "string"],
            },
        }
    )

    # H23: 3 deploys to inventory
    cid_c = make_hash("h23_causal", 1)
    cids_b = [make_hash("h23_b", i) for i in range(2)]
    scenarios.append(
        {
            "scenario_id": "H23_MULTI_DEPLOY_INVENTORY",
            "split": "heldout",
            "category": "cat-6",
            "name": "Inventory Multi-Commit: Stock Decrement Overflow Causal",
            "anomaly": {
                "service": "inventory-service",
                "endpoint": "/api/v1/stock",
                "metric": "error_rate_5xx",
                "observed_value": 0.49,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cids_b[0],
                    "timestamp": "2026-11-20T15:30:00Z",
                    "author": AUTHORS[0],
                    "message": "style: flake8 formatting on warehouse module",
                    "files_touched": ["services/inventory/warehouse.py"],
                    "service_refs": ["inventory-service"],
                    "diff": "- def warehouse():pass\n+ def warehouse(): pass",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T15:00:00Z",
                    "author": AUTHORS[2],
                    "message": "feat(inventory): decrement stock count atomically",
                    "files_touched": ["services/inventory/stock_manager.py"],
                    "service_refs": ["inventory-service"],
                    "diff": "- stock -= count\n+ stock = int(stock) - int(count)\n+ if stock < 0: raise UnhandledNegativeStockError(stock)",
                },
                {
                    "commit_id": cids_b[1],
                    "timestamp": "2026-11-20T14:15:00Z",
                    "author": AUTHORS[3],
                    "message": "docs: add inventory swagger openapi schema description",
                    "files_touched": ["services/inventory/openapi.yaml"],
                    "service_refs": ["inventory-service"],
                    "diff": "+ description: Stock management service API",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": [
                    "UnhandledNegativeStockError",
                    "stock",
                    "negative",
                    "decrement",
                ],
            },
        }
    )

    # H24: 3 deploys to account
    cid_c = make_hash("h24_causal", 1)
    cids_b = [make_hash("h24_b", i) for i in range(2)]
    scenarios.append(
        {
            "scenario_id": "H24_MULTI_DEPLOY_ACCOUNT",
            "split": "heldout",
            "category": "cat-6",
            "name": "Account Multi-Deploy: Avatar S3 Endpoint URL Parsing Bug Causal",
            "anomaly": {
                "service": "account-service",
                "endpoint": "/api/v1/profile",
                "metric": "error_rate_5xx",
                "observed_value": 0.30,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cids_b[0],
                    "timestamp": "2026-11-20T18:45:00Z",
                    "author": AUTHORS[4],
                    "message": "chore: bump pytest version in dev requirements",
                    "files_touched": ["requirements-dev.txt"],
                    "service_refs": ["account-service"],
                    "diff": "- pytest==7.4.0\n+ pytest==7.4.2",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T18:15:00Z",
                    "author": AUTHORS[1],
                    "message": "feat(account): parse s3 avatar presigned url",
                    "files_touched": ["services/account/avatar.py"],
                    "service_refs": ["account-service"],
                    "diff": "- url = s3.generate_url(user_id)\n+ url = s3_bucket + user_id # TypeError: unsupported operand type for +: 'NoneType' and 'str'",
                },
                {
                    "commit_id": cids_b[1],
                    "timestamp": "2026-11-20T17:30:00Z",
                    "author": AUTHORS[5],
                    "message": "docs: document profile endpoint response headers",
                    "files_touched": ["docs/profile.md"],
                    "service_refs": ["account-service"],
                    "diff": "+ Cache-Control: max-age=3600",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": ["NoneType", "s3_bucket", "avatar", "TypeError"],
            },
        }
    )

    # =========================================================================
    # Category 7: Noisy Log (Merge Commits, Chores, Noise) (4 scenarios)
    # =========================================================================
    # H25: Merge branch 'main' into feature branch noise hiding causal diff
    cid_c = make_hash("h25_causal", 1)
    cid_merge = make_hash("h25_merge", 2)
    scenarios.append(
        {
            "scenario_id": "H25_NOISY_MERGE_MAIN",
            "split": "heldout",
            "category": "cat-7",
            "name": "Git Merge Commit Noise Hiding Ingestion JSON Parser Crash",
            "anomaly": {
                "service": "analytics-service",
                "endpoint": "/api/v1/events",
                "metric": "error_rate_5xx",
                "observed_value": 0.41,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_merge,
                    "timestamp": "2026-11-20T19:30:00Z",
                    "author": "git_bot@company.com",
                    "message": "Merge branch 'main' into feature/analytics-v2",
                    "files_touched": ["services/analytics/README.md", "infra/ci.yaml"],
                    "service_refs": ["analytics-service"],
                    "diff": "Merge branch 'main' into feature/analytics-v2",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T19:00:00Z",
                    "author": AUTHORS[0],
                    "message": "feat(analytics): replace json with strict orjson parser",
                    "files_touched": ["services/analytics/parser.py"],
                    "service_refs": ["analytics-service"],
                    "diff": "- data = json.loads(payload)\n+ data = orjson.loads(payload) # crashes on non-bytes string input",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": ["orjson", "loads", "bytes", "parser"],
            },
        }
    )

    # H26: Dependabot PR noise
    cid_c = make_hash("h26_causal", 1)
    cid_dep = make_hash("h26_dep", 2)
    scenarios.append(
        {
            "scenario_id": "H26_NOISY_DEPENDABOT",
            "split": "heldout",
            "category": "cat-7",
            "name": "Dependabot Noise Commits Hiding Delivery Geo-Hash Bug",
            "anomaly": {
                "service": "delivery-service",
                "endpoint": "/api/v1/track",
                "metric": "error_rate_5xx",
                "observed_value": 0.37,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_dep,
                    "timestamp": "2026-11-20T20:00:00Z",
                    "author": "dependabot[bot]@github.com",
                    "message": "chore(deps): bump urllib3 from 1.26.15 to 1.26.18 in /services/delivery",
                    "files_touched": ["services/delivery/requirements.txt"],
                    "service_refs": ["delivery-service"],
                    "diff": "- urllib3==1.26.15\n+ urllib3==1.26.18",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T19:20:00Z",
                    "author": AUTHORS[3],
                    "message": "feat(delivery): calculate geo-coordinate geohash precision",
                    "files_touched": ["services/delivery/geo.py"],
                    "service_refs": ["delivery-service"],
                    "diff": "- gh = geohash.encode(lat, lon)\n+ gh = geohash.encode(lat, None) # TypeError None coordinate",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": ["geohash", "TypeError", "None", "geo"],
            },
        }
    )

    # H27: Release tag sync noise
    cid_c = make_hash("h27_causal", 1)
    cid_tag = make_hash("h27_tag", 2)
    scenarios.append(
        {
            "scenario_id": "H27_NOISY_RELEASE_SYNC",
            "split": "heldout",
            "category": "cat-7",
            "name": "Release Automation Sync Noise Hiding Recommender Cold Start Crash",
            "anomaly": {
                "service": "recommendation-service",
                "endpoint": "/api/v1/feed",
                "metric": "error_rate_5xx",
                "observed_value": 0.43,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_tag,
                    "timestamp": "2026-11-20T21:00:00Z",
                    "author": "release_bot@company.com",
                    "message": "Release v3.12.0 automated tag synchronisation",
                    "files_touched": ["VERSION"],
                    "service_refs": ["recommendation-service"],
                    "diff": "- 3.11.9\n+ 3.12.0",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T20:30:00Z",
                    "author": AUTHORS[2],
                    "message": "feat(recommendation): cold start fallback item selection",
                    "files_touched": ["services/recommendation/cold_start.py"],
                    "service_refs": ["recommendation-service"],
                    "diff": "- if not user_history:\n-     return DEFAULT_TOP_ITEMS\n+ # removed fallback\n  return user_history[0] # IndexError: list index out of range for new users",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": [
                    "IndexError",
                    "cold_start",
                    "user_history",
                    "fallback",
                ],
            },
        }
    )

    # H28: CI/CD configuration noise
    cid_c = make_hash("h28_causal", 1)
    cid_ci = make_hash("h28_ci", 2)
    scenarios.append(
        {
            "scenario_id": "H28_NOISY_CI_CONFIG",
            "split": "heldout",
            "category": "cat-7",
            "name": "CI Yaml Refactoring Noise Hiding Article Serialization Bug",
            "anomaly": {
                "service": "content-service",
                "endpoint": "/api/v1/articles",
                "metric": "error_rate_5xx",
                "observed_value": 0.32,
                "anomaly_type": "ERROR_RATE_SPIKE",
            },
            "changelog": [
                {
                    "commit_id": cid_ci,
                    "timestamp": "2026-11-20T22:00:00Z",
                    "author": "devops@company.com",
                    "message": "ci: update github actions runner to ubuntu-24.04",
                    "files_touched": [".github/workflows/deploy.yaml"],
                    "service_refs": ["ci-pipeline"],
                    "diff": "- runs-on: ubuntu-22.04\n+ runs-on: ubuntu-24.04",
                },
                {
                    "commit_id": cid_c,
                    "timestamp": "2026-11-20T21:15:00Z",
                    "author": AUTHORS[5],
                    "message": "refactor(content): serialize article published_at as timestamp",
                    "files_touched": ["services/content/serializer.py"],
                    "service_refs": ["content-service"],
                    "diff": "- 'published_at': article.created_at.isoformat()\n+ 'published_at': int(article.created_at) # TypeError: int() argument must be a string or a real number",
                },
            ],
            "expected": {
                "verdict": "CAUSED_BY_CHANGE",
                "culprit_commit": cid_c,
                "mechanism_keywords": [
                    "TypeError",
                    "published_at",
                    "serializer",
                    "created_at",
                ],
            },
        }
    )

    return scenarios


def main():
    scenarios = build_heldout_scenarios()
    print(f"Generating {len(scenarios)} held-out scenarios across 7 categories...")

    manifest = {}

    for s in scenarios:
        # Validate commit records
        normalized_changelog = []
        for c in s.get("changelog", []):
            commit = CommitRecord(**c)
            assert len(commit.files_touched) > 0
            assert len(commit.service_refs) > 0
            normalized_changelog.append(commit.model_dump())
        s["changelog"] = normalized_changelog

        filepath = os.path.join(HELDOUT_DIR, f"{s['scenario_id']}.json")
        content_bytes = json.dumps(s, indent=2).encode("utf-8")
        with open(filepath, "wb") as f:
            f.write(content_bytes)

        s_hash = hashlib.sha256(content_bytes).hexdigest()
        manifest[s["scenario_id"]] = {
            "category": s["category"],
            "expected_verdict": s["expected"]["verdict"],
            "sha256": s_hash,
        }
        print(f"  [{s['category']}] {s['scenario_id']} -> {filepath}")

    manifest_path = os.path.join(HELDOUT_DIR, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    cat_counts = {}
    for s in scenarios:
        cat = s["category"]
        cat_counts[cat] = cat_counts.get(cat, 0) + 1

    print("\nHeld-out set generated successfully:")
    for cat, count in sorted(cat_counts.items()):
        print(f"  {cat}: {count} scenarios")
    print(f"Manifest written to: {manifest_path}")


if __name__ == "__main__":
    main()
