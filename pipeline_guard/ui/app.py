"""
PipelineGuard Streamlit Interface.
Provides:
1. Investigate Page: Run single scenario investigations, view live ReAct timeline & evidence.
2. Benchmark Page: Compare Agent vs Baselines across dev and heldout runs, category spreads & lift.
3. Trace Viewer Page: Inspect raw JSONL traces, tool calls, and evidence citations.
"""

import os
import glob
import json
import streamlit as st
import pandas as pd
from pipeline_guard.agent import AgentInvestigator
from pipeline_guard.baseline import BaselineInvestigator, DiffGrepBaseline
from pipeline_guard.eval.metrics import score_trace_records

st.set_page_config(
    page_title="PipelineGuard | Incident Diagnostics",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom Styling
st.markdown(
    """
<style>
    .main-header {
        font-size: 2.2rem;
        font-weight: 700;
        color: #1E293B;
        margin-bottom: 0.2rem;
    }
    .sub-header {
        font-size: 1.05rem;
        color: #64748B;
        margin-bottom: 1.5rem;
    }
    .verdict-card {
        padding: 1.2rem;
        border-radius: 8px;
        margin-bottom: 1rem;
    }
    .verdict-caused {
        background-color: #FEE2E2;
        border-left: 6px solid #EF4444;
        color: #991B1B;
    }
    .verdict-no-change {
        background-color: #E0E7FF;
        border-left: 6px solid #6366F1;
        color: #3730A3;
    }
    .verdict-insufficient {
        background-color: #FEF3C7;
        border-left: 6px solid #F59E0B;
        color: #92400E;
    }
    .metric-box {
        background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 6px;
        padding: 1rem;
        text-align: center;
    }
</style>
""",
    unsafe_allow_html=True,
)


def load_all_runs(runs_base_dir: str = "eval/runs") -> list:
    if not os.path.exists(runs_base_dir):
        return []
    run_folders = sorted(glob.glob(os.path.join(runs_base_dir, "*")), reverse=True)
    valid_runs = []
    for rf in run_folders:
        scores_file = os.path.join(rf, "scores.json")
        traces_file = os.path.join(rf, "traces.jsonl")
        if os.path.exists(traces_file):
            valid_runs.append(
                {
                    "folder_name": os.path.basename(rf),
                    "full_path": rf,
                    "has_scores": os.path.exists(scores_file),
                    "scores_file": scores_file,
                    "traces_file": traces_file,
                }
            )
    return valid_runs


def load_all_scenarios():
    scenarios = {}
    for split in ["dev", "heldout"]:
        dir_path = os.path.join("eval", "scenarios", split)
        if os.path.exists(dir_path):
            files = sorted(glob.glob(os.path.join(dir_path, "*.json")))
            for f in files:
                if "manifest" in os.path.basename(f):
                    continue
                try:
                    with open(f, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                        s_id = data.get("scenario_id", os.path.basename(f))
                        scenarios[f"[{split.upper()}] {s_id}"] = data
                except Exception:
                    pass
    return scenarios


# Sidebar Navigation
st.sidebar.title("🛡️ PipelineGuard")
st.sidebar.caption("Software Deployment Incident Root-Cause Agent")
page = st.sidebar.radio(
    "Navigation",
    ["🔍 Investigate Incident", "📊 Benchmark Dashboard", "📜 Trace Viewer"],
)

st.sidebar.divider()
st.sidebar.markdown("**Engine:** Local Ollama (`qwen2.5:7b`)")
st.sidebar.markdown("**Hardware:** Local GPU/CPU")
st.sidebar.markdown("**Mode:** Optional Benchmark & Trace Explorer")


# =============================================================================
# PAGE 1: INVESTIGATE
# =============================================================================
if page == "🔍 Investigate Incident":
    st.markdown(
        '<div class="main-header">Incident Root-Cause Investigator</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="sub-header">Select a scenario or test deployment anomaly diagnostics with live tool calling.</div>',
        unsafe_allow_html=True,
    )

    scenarios = load_all_scenarios()
    col1, col2 = st.columns([2, 1])

    with col1:
        scenario_choice = st.selectbox(
            "Select Benchmark Scenario", list(scenarios.keys())
        )
        selected_data = scenarios.get(scenario_choice, {})

    with col2:
        investigator_type = st.selectbox(
            "Select Investigator",
            [
                "AgentInvestigator (qwen2.5:7b)",
                "BaselineInvestigator (Rule-Based)",
                "DiffGrepBaseline",
            ],
        )

    with st.expander("Inspect Scenario Anomaly & Changelog Payload", expanded=False):
        c_anom, c_ch = st.columns(2)
        with c_anom:
            st.markdown("**Incident Anomaly:**")
            st.json(selected_data.get("anomaly", {}))
        with c_ch:
            st.markdown("**Changelog Commits:**")
            st.json(selected_data.get("changelog", []))

    if st.button("🚀 Run Root-Cause Investigation", type="primary"):
        with st.spinner("Investigating incident..."):
            anomaly = selected_data.get("anomaly", {})
            changelog = selected_data.get("changelog", [])

            if "Agent" in investigator_type:
                inv = AgentInvestigator(max_tool_calls=4, temperature=0.0)
            elif "Rule" in investigator_type:
                inv = BaselineInvestigator()
            else:
                inv = DiffGrepBaseline()

            report, tool_outputs = inv.investigate(anomaly, changelog)

        # Display Verdict Banner
        verdict = report.verdict
        v_class = (
            "verdict-caused"
            if verdict == "CAUSED_BY_CHANGE"
            else (
                "verdict-no-change"
                if verdict == "NO_CHANGE_RESPONSIBLE"
                else "verdict-insufficient"
            )
        )
        st.markdown(
            f"""
        <div class="verdict-card {v_class}">
            <h2 style="margin:0;">VERDICT: {verdict}</h2>
            <p style="margin: 0.4rem 0 0 0; font-size: 1.1rem;"><strong>Mechanism:</strong> {report.mechanism}</p>
        </div>
        """,
            unsafe_allow_html=True,
        )

        res_c1, res_c2, res_c3 = st.columns(3)
        with res_c1:
            st.metric(
                "Culprit Commit", report.culprit_commit or "None (No Code Change)"
            )
        with res_c2:
            st.metric("Evidence-Calibrated Confidence", f"{report.confidence:.0%}")
        with res_c3:
            st.metric("Tool Calls Made", report.tool_calls)

        if report.remediation:
            st.info(f"💡 **Recommended Remediation:** {report.remediation}")

        # Evidence & Tools Timeline
        st.subheader("Cited Evidence & Investigation Timeline")
        if tool_outputs:
            for idx, to in enumerate(tool_outputs, start=1):
                eid = to.get("evidence_id", f"Step-{idx}")
                tool_name = to.get("tool", eid.split("-")[1] if "-" in eid else "tool")
                with st.expander(
                    f"Step {idx}: `{tool_name}` (Evidence ID: `{eid}`)", expanded=True
                ):
                    st.json(to)
        else:
            st.write("No external tools called (deterministic heuristic evaluation).")


# =============================================================================
# PAGE 2: BENCHMARK DASHBOARD
# =============================================================================
elif page == "📊 Benchmark Dashboard":
    st.markdown(
        '<div class="main-header">Reproducible Benchmark Dashboard</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="sub-header">Pre-registered benchmark metrics derived from disk traces.</div>',
        unsafe_allow_html=True,
    )

    runs = load_all_runs()
    if not runs:
        st.warning("No runs found in eval/runs/.")
    else:
        run_names = [r["folder_name"] for r in runs]
        selected_run_name = st.selectbox("Select Evaluation Run Folder", run_names)
        active_run = next(r for r in runs if r["folder_name"] == selected_run_name)

        if active_run["has_scores"]:
            with open(active_run["scores_file"], "r", encoding="utf-8") as f:
                sdata = json.load(f)

            st.markdown(f"**Run Folder:** `{active_run['full_path']}`")
            m_overall = sdata.get("overall", {})

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Verdict Accuracy", f"{m_overall.get('verdict_accuracy', 0):.1%}")
            m2.metric("Culprit Accuracy", f"{m_overall.get('culprit_accuracy', 0):.1%}")
            m3.metric("False-Cause Rate", f"{m_overall.get('false_cause_rate', 0):.1%}")
            m4.metric(
                "Citation Validity", f"{m_overall.get('citation_validity_rate', 0):.1%}"
            )
            m5.metric("Hallucinations", m_overall.get("hallucinated_commit_count", 0))

            st.subheader("Category Breakdown")
            by_cat = sdata.get("by_category", {})
            if by_cat:
                cat_rows = []
                for cname, cmetrics in by_cat.items():
                    cat_rows.append(
                        {
                            "Category": cname,
                            "Scenarios": cmetrics.get("total_scenarios"),
                            "Verdict Acc": f"{cmetrics.get('verdict_accuracy', 0):.1%}",
                            "Culprit Acc": f"{cmetrics.get('culprit_accuracy', 0):.1%}",
                            "False-Cause Rate": f"{cmetrics.get('false_cause_rate', 0):.1%}",
                        }
                    )
                st.dataframe(pd.DataFrame(cat_rows), use_container_width=True)

        st.divider()
        st.subheader("Held-Out Benchmark Comparison (from `eval/runs/`)")
        heldout_rows = []
        seen_investigators = set()
        for r in runs:
            if not r["has_scores"]:
                continue
            with open(r["scores_file"], "r", encoding="utf-8") as f:
                rs = json.load(f)
            if rs.get("split") != "heldout":
                continue
            inv_name = rs.get("investigator", r["folder_name"])
            if inv_name in seen_investigators:
                continue
            seen_investigators.add(inv_name)
            traces_list = []
            with open(r["traces_file"], "r", encoding="utf-8") as tf:
                for line in tf:
                    if line.strip():
                        traces_list.append(json.loads(line))
            m = score_trace_records(traces_list)
            e2e_ok = sum(
                1
                for t in traces_list
                if t.get("report", {}).get("verdict") == t.get("expected", {}).get("verdict")
                and (
                    t.get("expected", {}).get("verdict") != "CAUSED_BY_CHANGE"
                    or t.get("report", {}).get("culprit_commit") == t.get("expected", {}).get("culprit_commit")
                )
            )
            heldout_rows.append(
                {
                    "Investigator": inv_name,
                    "Verdict Accuracy": f"{m.verdict_accuracy:.1%}",
                    "Culprit Accuracy": f"{m.culprit_accuracy:.1%}",
                    "False-Cause Rate": f"{m.false_cause_rate:.1%}",
                    "Citation Validity": f"{m.citation_validity_rate:.1%}",
                    "Hallucinations": m.hallucinated_commit_count,
                    "End-to-End Correct": f"{e2e_ok} / {m.total_scenarios} ({e2e_ok / max(m.total_scenarios, 1):.1%})",
                }
            )
        if heldout_rows:
            st.dataframe(pd.DataFrame(heldout_rows), use_container_width=True)
        else:
            st.info("No held-out runs found in `eval/runs/`.")


# =============================================================================
# PAGE 3: TRACE VIEWER
# =============================================================================
elif page == "📜 Trace Viewer":
    st.markdown('<div class="main-header">Trace Viewer</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="sub-header">Inspect raw step-by-step traces recorded to disk.</div>',
        unsafe_allow_html=True,
    )

    runs = load_all_runs()
    if not runs:
        st.warning("No runs found in eval/runs/.")
    else:
        run_choice = st.selectbox("Select Run", [r["folder_name"] for r in runs])
        selected_run = next(r for r in runs if r["folder_name"] == run_choice)

        traces = []
        with open(selected_run["traces_file"], "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    traces.append(json.loads(line))

        scenario_ids = [f"{t.get('scenario_id')} ({t.get('category')})" for t in traces]
        s_choice = st.selectbox("Select Scenario Trace", scenario_ids)
        active_trace = traces[scenario_ids.index(s_choice)]

        t_col1, t_col2 = st.columns(2)
        with t_col1:
            st.markdown("**Expected Ground Truth:**")
            st.json(active_trace.get("expected", {}))
        with t_col2:
            st.markdown("**Investigator Output Report:**")
            st.json(active_trace.get("report", {}))

        st.subheader("Step Timeline & Evidence")
        outputs = active_trace.get("tool_outputs", [])
        if outputs:
            for i, out in enumerate(outputs, 1):
                eid = out.get("evidence_id", f"EV-{i}")
                with st.expander(
                    f"Tool Call {i}: `{out.get('tool', 'tool')}` (`{eid}`)",
                    expanded=True,
                ):
                    st.json(out)
        else:
            st.write("No external tool calls recorded in trace.")
