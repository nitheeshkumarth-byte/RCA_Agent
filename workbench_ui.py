"""Streamlit reviewer workbench backed by the FastAPI JSON API."""

import os

import httpx2 as httpx
import streamlit as st


API_URL = os.environ.get("RCA_API_URL", "http://127.0.0.1:5080")
STEPS = {
    "received": ("Collect evidence", "Measure storage, database writes, payment availability, and backup age."),
    "collected": ("Correlate and diagnose", "Rank the possible causes against the measured evidence."),
    "diagnosed": ("Propose remediation", "Find matches in the knowledge base and create a versioned archive plan."),
    "planned": ("Check policy and run sandbox", "Test this revision against a fresh isolated PostgreSQL cluster."),
}
FLOW = """digraph outage {
  rankdir=LR; node [shape=box,style=rounded];
  "Customer" -> "Payment application" -> "Payment API" -> "PostgreSQL";
  "PostgreSQL" -> "Storage full" -> "Write fails" -> "Payment unavailable";
}"""


class ApiError(Exception):
    pass


def request(method, path, payload=None, *, binary=False):
    if "api_client" not in st.session_state:
        st.session_state.api_client = httpx.Client(base_url=API_URL, timeout=65, trust_env=False)
    client = st.session_state.api_client
    try:
        headers = {}
        if method == "POST":
            session = client.get("/session")
            session.raise_for_status()
            headers["X-CSRF-Token"] = session.json()["csrf"]
        response = client.request(method, path, json=payload, headers=headers)
        if response.is_error:
            message = response.json()
            raise ApiError(message.get("error", message.get("detail", "Request failed.")))
        return response.content if binary else response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError("The workbench API could not complete this request.") from error


def scenario_guide():
    st.subheader("Payment service outage due to database storage exhaustion")
    st.write("When the PostgreSQL storage volume fills, new payment transactions can no longer be written.")
    st.graphviz_chart(FLOW)
    with st.expander("What can fill the disk?"):
        st.table([{"Cause": name, "Mechanism": mechanism} for name, mechanism in (
            ("Excess backups", "Old backups occupy the database volume."),
            ("Large logs", "Application or database logs grow without rotation."),
            ("Database growth", "Transactions and indexes consume capacity."),
            ("Incorrect retention", "Expired artifacts remain on active storage."),
            ("Insufficient allocation", "The volume is too small for normal demand."),
            ("WAL accumulation", "Write-ahead logs cannot be recycled."),
        )])
    with st.expander("Investigation tools and evidence"):
        st.table([{"Tool or layer": name, "Role": role} for name, role in (
            ("Zabbix", "Disk alert. A normalized alert webhook is available."),
            ("Graylog", "Database error search. The demo measures the PostgreSQL error directly."),
            ("PCP / Grafana", "I/O evidence and historical storage trends. Proposed integrations."),
            ("PostgreSQL + pgvector", "Incident history, runbooks, and similarity-ranked retrieval."),
            ("LangGraph", "Proposed orchestration. FastAPI handles the current workflow."),
            ("LLM", "Optional Ollama evidence summary."),
        )])
    with st.expander("5 Whys and the proposed fix"):
        st.markdown("""1. Payments fail because API writes fail.
2. Writes fail because PostgreSQL cannot extend its relation.
3. PostgreSQL cannot extend it because the storage volume is full.
4. Aged backups occupy most of that volume.
5. The fixture starts with retention disabled. A real investigation needs evidence about the cleanup job.""")
        st.write("Archive eligible backups, verify their checksums, retest database writes, and submit the plan for review. Approval generates an operations handoff.")
    with st.expander("Other incident scenarios"):
        st.write("The workflow can be extended to CPU and memory exhaustion, connection failures, application crashes, configuration errors, failed deployments, and cascading failures. The current demo uses payment storage exhaustion and missing evidence.")


def timeline(item):
    st.subheader("Run timeline")
    for event in reversed(item["timeline"]):
        st.caption(event["timestamp"])
        st.text(event["message"])
        if event.get("feedback"):
            st.text(event["feedback"])


def evidence(item):
    if not item["evidence"]:
        st.info("Evidence will appear after collection.")
        return
    st.table([{"ID": record["id"], "Source": record["source"], "Observation": record["summary"]}
              for record in item["evidence"]])
    for record in item["evidence"]:
        if isinstance(record["value"], list):
            st.subheader(record["source"])
            st.table(record["value"])


def analysis(item):
    rca = item["rca"]
    if not rca:
        st.info("The RCA will appear after diagnosis.")
        return
    st.write(rca["summary"])
    st.caption(" → ".join(rca["dependencies"]))
    st.subheader("Fishbone hypotheses")
    for cause in rca["hypotheses"]:
        with st.expander(f'{cause["branch"]} · {cause["status"]}'):
            st.text(cause["hypothesis"])
            st.caption("Evidence: " + (", ".join(cause["supports"]) or "None recorded"))
            for note in cause["missing"] + cause["contradictions"]:
                st.text(note)
    st.subheader("5 Whys")
    for number, step in enumerate(rca["whys"], 1):
        st.write(f'{number}. {step["answer"]} ({", ".join(step["evidence"])})')
    if assessment := rca.get("assessment"):
        with st.expander("Ollama evidence summary"):
            if assessment.get("unavailable"):
                st.info("The model did not return a valid evidence summary.")
            else:
                st.text(assessment["summary"])
                st.caption(", ".join(assessment["evidence_ids"]))


def plan_details(item):
    plan = item["plan"]
    if not plan:
        st.info("A plan will appear after diagnosis.")
        return
    st.subheader(f'Plan v{plan["version"]}')
    st.write(f'{plan["retention_days"]}-day retention · {plan["target"]}')
    if len(item["plans"]) > 1:
        st.caption(f'Previous retention: {item["plans"][-2]["retention_days"]} days')
    st.write(plan["expected"])
    st.code(plan["hash"], language="text")
    for title, key in (("Actions", "actions"), ("Prerequisites", "prerequisites"),
                       ("Risk", "risks"), ("Rollback guidance", "rollback")):
        with st.expander(title):
            for step in plan[key]:
                st.text(step)
    st.subheader("Retrieved guidance")
    st.caption(item.get("retrieval_mode", ""))
    st.table([{"Source": record["title"], "Validation": record["validation_status"]}
              for record in item["retrieval"]])


def sandbox_results(item):
    if not item["runs"]:
        st.info("Run the sandbox to see measured results.")
    for offset, run in enumerate(reversed(item["runs"])):
        verdict = "Passed" if run["passed"] else "Failed"
        with st.expander(f'Plan v{run["version"]} · {verdict}', expanded=offset == 0):
            if run.get("execution_backend"):
                st.caption(run["execution_backend"])
            if "before" in run:
                before, after = run["before"], run["after"]
                left, right = st.columns(2)
                left.metric("Disk before", f'{before["disk_percent"]}%')
                right.metric("Disk after", f'{after["disk_percent"]}%')
                left.progress(before["disk_percent"] / 100)
                right.progress(after["disk_percent"] / 100)
                st.table([
                    {"Probe": name, "Before": format_value(before[key]), "After": format_value(after[key])}
                    for name, key, format_value in (
                        ("Database write", "db_write", lambda value: "Passed" if value else "Failed"),
                        ("Payment API", "http_status", lambda value: f"HTTP {value}"),
                        ("Payment integrity", "payment_integrity", lambda value: "Intact" if value else "Failed"),
                        ("Backup integrity", "backup_integrity", lambda value: "Intact" if value else "Failed"),
                    )
                ])
                st.table([{"Check": name, "Result": "Pass" if passed else "Fail"}
                          for name, passed in run["checks"].items()])
                st.caption("Archived files: " + (", ".join(run["files"]) or "None"))
            for message in run["logs"]:
                st.text(message)


def apply_action(path, payload):
    try:
        request("POST", path, payload)
    except ApiError as error:
        st.session_state.action_error = str(error)


def submit_review(path, version, plan_hash, run_id, decision, days_key, reason_key):
    apply_action(path, {"decision": decision, "version": version, "plan_hash": plan_hash,
                        "run_id": run_id, "retention_days": st.session_state[days_key],
                        "reason": st.session_state[reason_key]})


def incident_action(item, queue):
    status = item["status"]
    path = f'/incidents/{item["id"]}'
    if status in STEPS:
        action, purpose = STEPS[status]
        st.write(purpose)
        st.button(action, type="primary", on_click=apply_action, args=(f"{path}/advance", {"status": status}))
    elif status == "review":
        plan, run = item["plan"], item["runs"][-1]
        st.write(f'Review plan v{plan["version"]}. See **Sandbox results** for the measured checks.')
        if not run["passed"]:
            st.warning("This revision failed validation. Revise or reject it.")
        choices = queue["retentions"]
        key = f'review-{item["id"]}-{plan["version"]}'
        days_key, reason_key = f"{key}-days", f"{key}-reason"
        with st.form(key):
            st.selectbox("Retention for a revised plan", choices,
                         index=choices.index(14 if plan["retention_days"] == 7 else plan["retention_days"]),
                         format_func=lambda value: f"{value} days", key=days_key)
            st.text_area("Reviewer feedback", max_chars=500, key=reason_key)
            for column, (label, decision) in zip(st.columns(3), (
                ("Approve tested plan", "approve"), ("Save revision", "edit"), ("Reject and escalate", "reject"),
            ), strict=True):
                column.form_submit_button(
                    label, disabled=decision == "approve" and not run["passed"],
                    type="primary" if decision == "approve" else "secondary", on_click=submit_review,
                    args=(f"{path}/review", plan["version"], plan["hash"], run["id"], decision, days_key, reason_key),
                )
    elif status == "approved":
        st.success(f'Plan v{item["plan"]["version"]} approved for operations handoff.')
        archive = request("GET", f"{path}/package", binary=True)
        st.download_button("Download approved package", archive, f'{item["id"]}-approved-handoff.zip',
                           mime="application/zip")
    else:
        st.warning(item["timeline"][-1]["message"])


def remember_incident():
    st.session_state.selected_incident = st.session_state.incident_choice


def main():
    st.set_page_config(page_title="Incident Workbench", layout="wide")
    st.title("Incident Workbench")
    st.caption("Sandbox only · Streamlit · FastAPI · PostgreSQL + pgvector")
    queue = request("GET", "/incidents")
    with st.sidebar:
        st.header("Incidents")
        scenario = st.selectbox("Demo scenario", ["Payment service outage", "Missing evidence"])
        if st.button("Trigger alert", type="primary"):
            mode = "payment_outage" if scenario == "Payment service outage" else "missing_evidence"
            created = request("POST", "/demo", {"scenario": mode})
            st.session_state.selected_incident = created["id"]
            st.session_state.pop("incident_choice", None)
            st.rerun()
        available = {item["id"]: queue["statuses"][item["status"]] for item in queue["incidents"]}
        ids = list(available)
        selected_id = st.session_state.get("selected_incident")
        selected = st.selectbox("Incident queue", ids, index=ids.index(selected_id) if selected_id in available else None,
                                key="incident_choice", on_change=remember_incident)
        if selected:
            st.caption(available[selected])
        st.subheader("Knowledge base")
        if queue["knowledge"]:
            st.caption(f'{len(queue["knowledge"])} approved incident(s) available to retrieval.')
        else:
            st.caption("Approved findings will appear here.")
    if not selected:
        scenario_guide()
        return
    item = request("GET", f"/incidents/{selected}")
    st.header(selected)
    st.caption(f'{item["alert"]["service"]} · {item["alert"]["severity"]} · {queue["statuses"][item["status"]]}')
    if error := st.session_state.pop("action_error", None):
        st.error(error)
    current = item["status"]
    stage_keys = [key for key, _ in queue["stages"]]
    if current in stage_keys:
        st.progress((stage_keys.index(current) + 1) / len(stage_keys), text=" → ".join(
            f"[{label}]" if key == current else label for key, label in queue["stages"]))
    main_panel, events = st.columns([3, 1])
    with main_panel:
        incident_action(item, queue)
        tab_labels = ["Evidence", "Root cause", "Corrective plan", "Sandbox results", "Scenario guide"]
        for tab, display in zip(st.tabs(tab_labels), (evidence, analysis, plan_details, sandbox_results, None), strict=True):
            with tab:
                if display:
                    display(item)
                else:
                    scenario_guide()
    with events:
        timeline(item)


if __name__ == "__main__":
    try:
        main()
    except ApiError as error:
        st.error(str(error))
