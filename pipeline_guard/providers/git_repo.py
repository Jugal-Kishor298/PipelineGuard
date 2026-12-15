"""
Git repository ChangelogProvider for PipelineGuard.
Reads real commit history and diffs from a local Git repository via `git` CLI.
"""

from fnmatch import fnmatch
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional
import yaml

from pipeline_guard.models.commit import CommitRecord
from pipeline_guard.providers.base import ChangelogProvider, is_before_since, match_commit_id


DEFAULT_IGNORE_PATHS: List[str] = [
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "*.min.js",
    "*.min.css",
    "*.pyc",
    "__pycache__/*",
]


class GitRepoProvider(ChangelogProvider):
    """ChangelogProvider that inspects a real local Git repository."""

    def __init__(
        self,
        repo_path: str,
        max_commits: int = 30,
        since: Optional[str] = None,
        default_service: Optional[str] = None,
        ignore_paths: Optional[List[str]] = None,
    ):
        self.repo_path = Path(repo_path).resolve()
        if not self.repo_path.exists() or not self.repo_path.is_dir():
            raise FileNotFoundError(f"Repository path does not exist: {self.repo_path}")

        self._verify_git_repo()

        self.max_commits = max_commits
        self.since = since

        repo_cfg = self._load_repo_config()
        self.default_service = (
            default_service
            or repo_cfg.get("default_service")
            or self.repo_path.name
        )
        cfg_ignores = repo_cfg.get("ignore_paths") or []
        self.ignore_paths = list(dict.fromkeys(DEFAULT_IGNORE_PATHS + cfg_ignores + (ignore_paths or [])))
        self.service_mappings = self._normalize_service_mappings(repo_cfg.get("services") or {})

        self._commits_cache: Optional[List[CommitRecord]] = None
        self._diff_cache: Dict[str, str] = {}

    def _run_git(self, args: List[str]) -> subprocess.CompletedProcess:
        cmd = ["git", "-C", str(self.repo_path), *args]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def _verify_git_repo(self) -> None:
        proc = self._run_git(["rev-parse", "--git-dir"])
        if proc.returncode != 0:
            raise ValueError(
                f"Not a valid Git repository at '{self.repo_path}': {proc.stderr.strip()}"
            )

    def _load_repo_config(self) -> Dict[str, Any]:
        cfg_path = self.repo_path / ".pipelineguard.yaml"
        if not cfg_path.exists():
            cfg_path = self.repo_path / ".pipelineguard.yml"
        if not cfg_path.exists():
            return {}
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _normalize_service_mappings(raw: Dict[str, Any]) -> Dict[str, List[str]]:
        normalized: Dict[str, List[str]] = {}
        for svc, spec in raw.items():
            if isinstance(spec, dict):
                paths = spec.get("paths") or []
            elif isinstance(spec, list):
                paths = spec
            elif isinstance(spec, str):
                paths = [spec]
            else:
                paths = []
            normalized[str(svc)] = [str(p).replace("\\", "/") for p in paths]
        return normalized

    def _is_ignored(self, file_path: str) -> bool:
        norm = file_path.replace("\\", "/").lstrip("./")
        name = Path(norm).name
        return any(fnmatch(norm, pat) or fnmatch(name, pat) for pat in self.ignore_paths)

    def _infer_service_refs(self, files_touched: List[str]) -> List[str]:
        refs: List[str] = []
        for fpath in files_touched:
            norm = fpath.replace("\\", "/")
            for svc, prefixes in self.service_mappings.items():
                if any(norm.startswith(p.rstrip("*")) or fnmatch(norm, p) for p in prefixes):
                    if svc not in refs:
                        refs.append(svc)
            parts = norm.split("/")
            if len(parts) >= 2 and parts[0] in ("services", "apps"):
                inferred = parts[1]
                if inferred not in refs:
                    refs.append(inferred)

        if self.default_service and self.default_service not in refs:
            refs.append(self.default_service)
        return refs

    def _filter_patch(self, raw_patch: str) -> str:
        if not raw_patch:
            return ""
        sections = raw_patch.split("diff --git ")
        kept: List[str] = []
        for sec in sections:
            if not sec.strip():
                continue
            header_line = sec.splitlines()[0]
            # Format: "a/path b/path"
            parts = header_line.split(" b/", 1)
            rel_path = parts[1].strip() if len(parts) == 2 else ""
            if rel_path and self._is_ignored(rel_path):
                continue
            kept.append("diff --git " + sec)
        return "\n".join(kept).strip()

    def _load_commits(self) -> List[CommitRecord]:
        if self._commits_cache is not None:
            return self._commits_cache

        head_check = self._run_git(["rev-parse", "--verify", "HEAD"])
        if head_check.returncode != 0:
            self._commits_cache = []
            return self._commits_cache

        args = [
            "log",
            f"-n{self.max_commits}",
            "--abbrev=8",
            "--format=%x1e%h%x1f%aI%x1f%ae%x1f%s%x1f",
            "--name-only",
        ]
        if self.since:
            args.append(f"--since={self.since}")

        proc = self._run_git(args)
        if proc.returncode != 0:
            raise RuntimeError(f"git log failed in '{self.repo_path}': {proc.stderr.strip()}")

        commits: List[CommitRecord] = []
        for record in proc.stdout.split("\x1e"):
            record = record.strip()
            if not record:
                continue
            fields = record.split("\x1f", 4)
            if len(fields) < 4:
                continue
            sha = fields[0].strip()
            timestamp = fields[1].strip()
            author = fields[2].strip()
            message = fields[3].strip()
            files_raw = fields[4] if len(fields) > 4 else ""
            files_touched = [
                line.strip()
                for line in files_raw.splitlines()
                if line.strip() and not self._is_ignored(line.strip())
            ]
            commits.append(
                CommitRecord(
                    commit_id=sha,
                    timestamp=timestamp,
                    author=author,
                    message=message,
                    files_touched=files_touched,
                    diff=self._diff_cache.get(sha, ""),
                    service_refs=self._infer_service_refs(files_touched),
                )
            )

        self._commits_cache = commits
        return self._commits_cache

    def _prefetch_diffs(self) -> None:
        """Populate diff cache for recent commits in a single `git log` invocation."""
        args = [
            "log",
            f"-n{self.max_commits}",
            "--abbrev=8",
            "--format=%x1e%h%x1f",
            "--patch",
            "--no-color",
        ]
        if self.since:
            args.append(f"--since={self.since}")
        proc = self._run_git(args)
        if proc.returncode != 0:
            return
        for record in proc.stdout.split("\x1e"):
            if "\x1f" not in record:
                continue
            sha_raw, patch_raw = record.split("\x1f", 1)
            sha = sha_raw.strip()
            if sha and sha not in self._diff_cache:
                self._diff_cache[sha] = self._filter_patch(patch_raw)

    def _fetch_diff(self, commit_id: str) -> str:
        if commit_id in self._diff_cache:
            return self._diff_cache[commit_id]
        proc = self._run_git(["show", "--format=", "--patch", "--no-color", commit_id])
        if proc.returncode != 0:
            return ""
        filtered = self._filter_patch(proc.stdout)
        self._diff_cache[commit_id] = filtered
        return filtered

    def list_commits(self) -> List[CommitRecord]:
        return list(self._load_commits())

    def search_commits(
        self,
        query: Optional[str] = None,
        service_ref: Optional[str] = None,
        since: Optional[str] = None,
    ) -> List[CommitRecord]:
        commits = self._load_commits()
        uncached = sum(1 for c in commits if c.commit_id not in self._diff_cache)
        if uncached > 1:
            self._prefetch_diffs()

        query_clean = query.strip().lower() if query else None
        svc_clean = service_ref.strip().lower() if service_ref else None

        matched: List[CommitRecord] = []
        for commit in commits:
            if since and is_before_since(commit.timestamp, since):
                continue

            matches_service = commit.matches_service_or_endpoint(svc_clean) if svc_clean else True

            matches_query = True
            if query_clean:
                meta_hit = (
                    query_clean in commit.message.lower()
                    or any(query_clean in f.lower() for f in commit.files_touched)
                    or any(query_clean in r.lower() for r in commit.service_refs)
                )
                if meta_hit:
                    matches_query = True
                else:
                    diff_text = commit.diff or self._diff_cache.get(commit.commit_id) or self._fetch_diff(commit.commit_id)
                    commit.diff = diff_text
                    matches_query = query_clean in diff_text.lower()

            if svc_clean and query_clean:
                is_match = matches_service and matches_query
            elif svc_clean:
                is_match = matches_service
            elif query_clean:
                is_match = matches_query
            else:
                is_match = True

            if is_match:
                if not commit.diff:
                    commit.diff = self._diff_cache.get(commit.commit_id, "")
                matched.append(commit)

        return matched

    def get_commit(self, commit_id: str) -> Optional[CommitRecord]:
        commits = self._load_commits()
        matched = match_commit_id(commits, commit_id)
        if matched:
            diff_text = matched.diff or self._fetch_diff(matched.commit_id)
            return matched.model_copy(update={"diff": diff_text})

        target = (commit_id or "").strip().lower()
        if len(target) < 4:
            return None

        # Fallback: check if git directly knows a full/partial SHA outside max_commits
        proc = self._run_git(
            ["show", "-s", "--abbrev=8", "--format=%h%x1f%aI%x1f%ae%x1f%s", commit_id.strip()]
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parts = proc.stdout.strip().split("\x1f", 3)
        if len(parts) < 4:
            return None
        sha = parts[0].strip()
        files_proc = self._run_git(["diff-tree", "--no-commit-id", "--name-only", "-r", sha])
        files_touched = [
            line.strip()
            for line in files_proc.stdout.splitlines()
            if line.strip() and not self._is_ignored(line.strip())
        ]
        diff_text = self._fetch_diff(sha)
        return CommitRecord(
            commit_id=sha,
            timestamp=parts[1].strip(),
            author=parts[2].strip(),
            message=parts[3].strip(),
            files_touched=files_touched,
            diff=diff_text,
            service_refs=self._infer_service_refs(files_touched),
        )
