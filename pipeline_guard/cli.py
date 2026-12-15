"""
CLI entry point for PipelineGuard.

Subcommands:
    pipelineguard investigate  Diagnose an incident from a Git repo + JSONL request logs
    pipelineguard eval         Run reproducibility checks or benchmark/ablation suites
    pipelineguard ui           Launch optional Streamlit benchmark/trace explorer
"""

import argparse
import getpass
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from pipeline_guard import investigate_repo, load_config, load_env_files


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipelineguard",
        description="PipelineGuard: bounded agentic incident root-cause diagnostics.",
    )
    subparsers = parser.add_subparsers(dest="command")

    # ── investigate ──────────────────────────────────────────────────────────
    inv = subparsers.add_parser(
        "investigate",
        help="Investigate an incident on a Git repository using JSONL logs or pytest tracebacks.",
    )
    inv.add_argument("--repo", default=".", help="Path to target Git repository (default: .)")
    inv.add_argument("--logs", default=None, help="Path to JSONL request log file")
    inv.add_argument("--traceback", default=None, help="Path to pytest/Python traceback file, or '-' for stdin")
    inv.add_argument("--service", default=None, help="Target service name (optional)")
    inv.add_argument("--endpoint", default=None, help="Override/filter anomalous endpoint or test node")
    inv.add_argument("--symptom", default=None, help="Override/filter symptom (e.g. 5xx, 4xx, latency, traffic, or exception name)")
    inv.add_argument("--since", default=None, help="Git log --since filter (e.g. '2 hours ago', '2026-12-01')")
    inv.add_argument("--max-commits", type=int, default=30, help="Max recent commits to inspect (default: 30)")
    inv.add_argument("--window-minutes", type=int, default=10, help="Incident window duration in minutes (default: 10)")
    inv.add_argument("--baseline-minutes", type=int, default=None, help="Optional baseline window cap in minutes")
    inv.add_argument("--provider", choices=["ollama", "groq"], default=None, help="LLM provider (ollama or groq)")
    inv.add_argument("--model", default=None, help="Model name override")
    inv.add_argument("--ollama-url", default=None, help="Ollama server URL (default: http://localhost:11434)")
    inv.add_argument("--max-tool-calls", type=int, default=None, help="Max ReAct tool calls (default: config.yaml or 6)")
    inv.add_argument("--temperature", type=float, default=None, help="LLM temperature (default: config.yaml or 0.0)")
    inv.add_argument("--seed", type=int, default=None, help="LLM seed (default: config.yaml or 42)")
    inv.add_argument("--json", action="store_true", dest="json_output", help="Emit machine-readable JSON only")

    # ── eval ─────────────────────────────────────────────────────────────────
    ev = subparsers.add_parser(
        "eval",
        help="Run held-out reproducibility checks or benchmark/ablation suites.",
    )
    ev.add_argument("--reproduce", action="store_true", help="Run deterministic held-out reproduction harness")
    ev.add_argument("--split", choices=["dev", "heldout"], default="heldout", help="Scenario split (default: heldout)")
    ev.add_argument("--mode", choices=["baselines", "agent", "ablations"], default="baselines", help="Evaluation mode")
    ev.add_argument("--ablation", choices=["1", "2", "3", "all"], default="all", help="Ablation number when mode=ablations")
    ev.add_argument("--model", default="qwen2.5:7b", help="Ollama model name (default: qwen2.5:7b)")
    ev.add_argument("--max-tool-calls", type=int, default=4, help="Max tool calls per scenario (default: 4)")

    # ── ui ───────────────────────────────────────────────────────────────────
    subparsers.add_parser(
        "ui",
        help="Launch optional Streamlit Benchmark & Trace Viewer UI.",
    )

    # ── config ───────────────────────────────────────────────────────────────
    cfg_cmd = subparsers.add_parser(
        "config",
        help="Configure or inspect API keys and default LLM settings.",
    )
    cfg_cmd.add_argument(
        "--set-groq-key",
        action="store_true",
        help="Prompt for GROQ_API_KEY and store it in ~/.pipelineguard/.env",
    )
    cfg_cmd.add_argument(
        "--show",
        action="store_true",
        help="Display resolved config and whether GROQ_API_KEY is configured",
    )

    return parser


def _render_report(console: Console, anomaly: Dict[str, Any], report: Any) -> None:
    verdict = report.verdict
    style = "red" if verdict == "CAUSED_BY_CHANGE" else ("cyan" if verdict == "NO_CHANGE_RESPONSIBLE" else "yellow")

    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column("Field", style="bold")
    table.add_column("Value")
    table.add_row("Anomaly", f"{anomaly.get('service')} {anomaly.get('endpoint')} ({anomaly.get('anomaly_type')}: {anomaly.get('metric')}={anomaly.get('observed_value')})")
    table.add_row("Verdict", f"[bold {style}]{verdict}[/bold {style}]")
    table.add_row("Culprit Commit", str(report.culprit_commit or "None"))
    table.add_row("Confidence", f"{report.confidence:.0%}")
    table.add_row("Tool Calls", str(report.tool_calls))
    table.add_row("Model", f"{report.model}")
    table.add_row("Mechanism", report.mechanism)
    if report.remediation:
        table.add_row("Remediation", report.remediation)
    if report.evidence_ids:
        table.add_row("Evidence IDs", ", ".join(report.evidence_ids))

    console.print()
    console.print(Panel(table, title="[bold]PipelineGuard Root-Cause Report[/bold]", border_style=style))


def _cmd_investigate(args: argparse.Namespace) -> int:
    cfg = load_config()
    llm_cfg = cfg.get("llm", {})
    provider = args.provider or llm_cfg.get("provider", "ollama")
    ollama_url = args.ollama_url or llm_cfg.get("ollama_url", "http://localhost:11434")

    model = args.model
    if not model and provider == llm_cfg.get("provider", "ollama"):
        model = llm_cfg.get("model")

    max_tool_calls = args.max_tool_calls if args.max_tool_calls is not None else int(llm_cfg.get("max_tool_calls", 6))
    temperature = args.temperature if args.temperature is not None else float(llm_cfg.get("temperature", 0.0))
    seed = args.seed if args.seed is not None else int(llm_cfg.get("seed", 42))

    console = Console(stderr=args.json_output)

    def on_step(event: str, payload: Dict[str, Any]) -> None:
        if args.json_output:
            return
        if event == "start":
            anom = payload["anomaly"]
            console.print(
                f"[bold]Investigating:[/bold] {anom.get('service')} [cyan]{anom.get('endpoint')}[/cyan] "
                f"({anom.get('anomaly_type')}: {anom.get('metric')}={anom.get('observed_value')}) "
                f"using [magenta]{payload.get('model')}[/magenta]"
            )
        elif event == "tool_call":
            args_str = json.dumps(payload.get("arguments", {}))
            console.print(f"  [dim]Step {payload['step']}:[/dim] [yellow]{payload['tool']}[/yellow]({args_str})")
        elif event == "tool_result":
            eid = payload.get("evidence_id") or "no-eid"
            err = payload.get("error")
            if err:
                console.print(f"    [red]-> error:[/red] {err}")
            else:
                console.print(f"    [green]-> evidence:[/green] {eid}")

    try:
        if bool(args.logs) == bool(args.traceback):
            raise ValueError("Pass either --logs <requests.jsonl> or --traceback <pytest.log|-> (not both or neither).")

        tb_text: Optional[str] = None
        tb_path: Optional[str] = None
        if args.traceback == "-":
            tb_text = sys.stdin.read()
        elif args.traceback:
            tb_path = args.traceback

        result = investigate_repo(
            log_path=args.logs,
            repo_path=args.repo,
            service=args.service,
            endpoint=args.endpoint,
            symptom=args.symptom,
            since=args.since,
            max_commits=args.max_commits,
            incident_window_minutes=args.window_minutes,
            baseline_window_minutes=args.baseline_minutes,
            provider=provider,
            model=model,
            ollama_url=ollama_url,
            max_tool_calls=max_tool_calls,
            temperature=temperature,
            seed=seed,
            on_step=on_step,
            traceback_path=tb_path,
            traceback_text=tb_text,
        )
    except Exception as exc:
        if args.json_output:
            print(json.dumps({"error": str(exc)}, indent=2))
        else:
            console.print(f"[bold red]Error:[/bold red] {exc}")
        return 1

    if args.json_output:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        _render_report(console, result.anomaly, result.report)

    return 0


def _find_eval_dir() -> Optional[Path]:
    cwd_eval = Path.cwd() / "eval"
    if cwd_eval.exists():
        return cwd_eval
    pkg_eval = Path(__file__).resolve().parent.parent / "eval"
    if pkg_eval.exists():
        return pkg_eval
    return None


def _cmd_eval(args: argparse.Namespace) -> int:
    eval_dir = _find_eval_dir()
    if not eval_dir:
        print("Error: `eval/` directory not found. Run `pipelineguard eval` from the PipelineGuard repository.", file=sys.stderr)
        return 1

    repo_root = eval_dir.parent
    if args.reproduce:
        proc = subprocess.run([sys.executable, str(eval_dir / "reproduce.py")], cwd=str(repo_root))
        return proc.returncode

    cmd = [
        sys.executable,
        str(eval_dir / "run.py"),
        "--split", args.split,
        "--mode", args.mode,
        "--ablation", args.ablation,
        "--model", args.model,
        "--max-tool-calls", str(args.max_tool_calls),
    ]
    proc = subprocess.run(cmd, cwd=str(repo_root))
    return proc.returncode


def _cmd_ui() -> int:
    if importlib.util.find_spec("streamlit") is None:
        print(
            "Streamlit is not installed. Install UI extras with:\n"
            '  pip install "pipelineguard[ui]"',
            file=sys.stderr,
        )
        return 1

    app_path = Path(__file__).resolve().parent / "ui" / "app.py"
    if not app_path.exists():
        print(f"UI entrypoint not found at {app_path}", file=sys.stderr)
        return 1

    proc = subprocess.run([sys.executable, "-m", "streamlit", "run", str(app_path)])
    return proc.returncode


def _cmd_config(args: argparse.Namespace) -> int:
    user_env_path = Path.home() / ".pipelineguard" / ".env"
    if args.set_groq_key:
        key = getpass.getpass("Enter GROQ_API_KEY: ").strip()
        if not key:
            print("Error: GROQ_API_KEY cannot be empty.", file=sys.stderr)
            return 1
        user_env_path.parent.mkdir(parents=True, exist_ok=True)
        existing_lines: List[str] = []
        if user_env_path.exists():
            existing_lines = [
                ln for ln in user_env_path.read_text(encoding="utf-8").splitlines()
                if not ln.strip().startswith("GROQ_API_KEY=")
            ]
        existing_lines.append(f"GROQ_API_KEY={key}")
        user_env_path.write_text("\n".join(existing_lines).rstrip() + "\n", encoding="utf-8")
        try:
            os.chmod(user_env_path, 0o600)
        except OSError:
            pass
        masked = f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "***"
        print(f"Saved GROQ_API_KEY ({masked}) to {user_env_path}")
        return 0

    load_env_files()
    cfg = load_config()
    llm_cfg = cfg.get("llm", {})
    key_present = bool(os.environ.get("GROQ_API_KEY"))
    print(f"Default provider: {llm_cfg.get('provider', 'ollama')}")
    print(f"Default model:    {llm_cfg.get('model', 'qwen2.5:7b')}")
    print(f"GROQ_API_KEY:     {'configured' if key_present else 'not set'}")
    print(f"User env path:    {user_env_path}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "investigate":
        return _cmd_investigate(args)
    if args.command == "eval":
        return _cmd_eval(args)
    if args.command == "ui":
        return _cmd_ui()
    if args.command == "config":
        return _cmd_config(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
