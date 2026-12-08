"""
Unit tests for CommitRecord and changelog commit validation.
Ensures all commits have files_touched and service_refs, preventing keyword-only matching bugs.
"""

import glob
import json
import pytest
from pipeline_guard.models.commit import CommitRecord


def test_commit_record_fields_validation():
    """Verify CommitRecord validates standard fields."""
    valid_commit = CommitRecord(
        commit_id="c123",
        timestamp="2026-11-18T14:15:00Z",
        author="alice@company.com",
        message="feat: add logic for orders",
        files_touched=["services/order/orders.py"],
        diff="- col1\n+ col2",
        service_refs=["order-service"],
    )
    assert valid_commit.commit_id == "c123"
    assert valid_commit.files_touched == ["services/order/orders.py"]
    assert valid_commit.service_refs == ["order-service"]
    assert valid_commit.matches_service_or_endpoint("order-service")
    assert valid_commit.matches_service_or_endpoint("order")
    assert valid_commit.matches_service_or_endpoint("order-service", "col1")
    assert not valid_commit.matches_service_or_endpoint("payment-service")


def test_all_dev_scenarios_have_valid_commit_records():
    """Verify all 16 dev scenarios contain commits with files_touched and service_refs."""
    scenario_files = glob.glob("eval/scenarios/dev/*.json")
    assert len(scenario_files) == 16, (
        f"Expected 16 dev scenarios, found {len(scenario_files)}"
    )

    total_commits = 0
    for s_path in scenario_files:
        with open(s_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        changelog = data.get("changelog", [])
        assert len(changelog) > 0, (
            f"Scenario {s_path} must have at least one changelog commit"
        )

        for raw_commit in changelog:
            total_commits += 1
            commit = CommitRecord(**raw_commit)
            assert commit.commit_id, f"Commit missing commit_id in {s_path}"
            assert commit.timestamp, (
                f"Commit {commit.commit_id} missing timestamp in {s_path}"
            )
            assert len(commit.files_touched) > 0, (
                f"Commit {commit.commit_id} has empty files_touched in {s_path}"
            )
            assert len(commit.service_refs) > 0, (
                f"Commit {commit.commit_id} has empty service_refs in {s_path}"
            )

    assert total_commits >= 16, (
        f"Expected at least 16 total commits across dev set, got {total_commits}"
    )
