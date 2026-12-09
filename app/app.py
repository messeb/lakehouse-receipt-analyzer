"""Receipt Analyzer – Streamlit app.

Local:      make app            (DuckDB in ./data, offline fixture extractor by default)
Databricks: deployed as a Databricks App (see app.yaml, databricks.yml)
"""

from __future__ import annotations

import sys
from pathlib import Path

try:  # installed package (uv sync) or vendored copy (Databricks App)
    import receipt_analyzer  # noqa: F401
except ImportError:  # running from a source checkout without installing
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd
import streamlit as st

import ui
from receipt_analyzer.models import ProcessingMode, ReceiptStatus
from receipt_analyzer.runtime import default_service
from receipt_analyzer.settings import get_settings

st.set_page_config(page_title="Receipt Analyzer", page_icon="🧾", layout="wide")


@st.cache_resource
def service():  # type: ignore[no-untyped-def]
    return default_service()


svc = service()
settings = get_settings()

# ---------------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("🧾 Receipt Analyzer")
    # Databricks Apps put the signed-in user into X-Forwarded-Email; locally you type a name.
    forwarded = st.context.headers.get("X-Forwarded-Email") or ""
    user = st.text_input(
        "Your name",
        value=st.session_state.get("user", forwarded),
        placeholder="e.g. jana.schmidt",
        disabled=bool(forwarded),
    )
    st.session_state["user"] = user
    st.divider()
    st.caption("Runtime")
    st.code(
        f"backend   {settings.backend.value}\nextractor {svc.extractor.name}\nmodel     {settings.llm_model}",
        language=None,
    )
    st.caption("Statuses")
    for status in ReceiptStatus:
        ui.status_badge(status)

submit_tab, mine_tab, review_tab, ops_tab = st.tabs(["📤 Submit", "📋 Receipts", "🧑‍⚖️ Review queue", "📊 Operations"])

# ---------------------------------------------------------------------------------- submit
with submit_tab:
    left, right = st.columns([1, 1.6], gap="large")
    with left:
        uploaded = st.file_uploader("Receipt (image or PDF)", type=["png", "jpg", "jpeg", "webp", "pdf"])
        policy_options = {"auto": "🔍 Auto-detect the purpose"} | {p.id: f"{p.name}" for p in svc.policies.policies}
        policy_key = st.selectbox(
            "Valid for which purpose?", options=list(policy_options), format_func=lambda k: policy_options[k]
        )
        if policy_key == "auto" and (fallback := svc.policies.default_policy):
            st.caption(f"Picks the best matching purpose; if none accepts the receipt: {fallback.name}.")
        if policy_key != "auto":
            p = svc.policies.get(policy_key)
            st.caption(
                f"{p.description}  \n{', '.join(t.value for t in p.receipt_types)} · "
                f"{p.valid_from or '…'} → {p.valid_to or '…'}"
            )
        mode = st.radio(
            "Response",
            options=[ProcessingMode.SYNC, ProcessingMode.ASYNC],
            format_func=lambda m: (
                "Direct response (wait for the result)"
                if m is ProcessingMode.SYNC
                else "Asynchronous (get a receipt id, result follows)"
            ),
        )
        go = st.button("Submit receipt", type="primary", disabled=uploaded is None, width="stretch")
        if uploaded is not None:
            ui.show_file(uploaded.getvalue(), uploaded.type or "")

    with right:
        if go and uploaded is not None:
            with st.spinner("Uploading and classifying…" if mode is ProcessingMode.SYNC else "Uploading…"):
                try:
                    result = svc.submit(
                        uploaded.getvalue(),
                        uploaded.name,
                        uploaded.type,
                        submitted_by=user or None,
                        policy_id=None if policy_key == "auto" else policy_key,
                        mode=mode,
                        source="streamlit",
                    )
                except ValueError as exc:
                    st.error(str(exc))
                    st.stop()
            st.session_state["last_receipt"] = result.receipt_id
            st.session_state["last_decision"] = result.decision

        receipt_id = st.session_state.get("last_receipt")
        if receipt_id:
            st.subheader("Result")
            st.caption(f"Receipt id `{receipt_id}`")
            decision = st.session_state.get("last_decision")
            if decision is not None:
                ui.decision_card(decision)
            else:

                @st.fragment(run_every="2s")
                def poll() -> None:
                    view = svc.get(receipt_id)
                    if view is None:
                        return
                    ui.status_badge(view.status)
                    if view.status is ReceiptStatus.IN_PROGRESS:
                        st.info("The model is running. This updates automatically.")
                        return
                    st.success("Processing finished.")
                    if view.decision:
                        st.metric(
                            "Eligible payout", ui.money(view.decision["eligible_amount"], view.decision["currency"])
                        )
                        ui.findings_list(view.decision["findings"])

                poll()

# ---------------------------------------------------------------------------------- receipts
with mine_tab:
    f1, f2 = st.columns([1, 1])
    status_filter = f1.selectbox("Status", ["all", *[s.value for s in ReceiptStatus]])
    only_mine = f2.toggle("Only mine", value=bool(user))
    rows = svc.repo.list_receipts(
        status=None if status_filter == "all" else ReceiptStatus(status_filter),
        submitted_by=user if only_mine and user else None,
    )
    if not rows:
        st.info("No receipts yet.")
    else:
        df = pd.DataFrame(rows)[
            [
                "uploaded_at",
                "file_name",
                "status",
                "policy_id",
                "claimed_amount",
                "eligible_amount",
                "currency",
                "submitted_by",
                "receipt_id",
            ]
        ]
        event = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row")
        selected = event.selection.rows if event and event.selection else []
        if selected:
            view = svc.get(df.iloc[selected[0]]["receipt_id"])
            if view:
                a, b = st.columns([1, 1.6], gap="large")
                with a:
                    ui.show_file(svc.file_bytes(view.receipt_id), view.content_type)
                with b:
                    ui.status_badge(view.status)
                    if view.decision:
                        st.metric(
                            "Eligible payout", ui.money(view.decision["eligible_amount"], view.decision["currency"])
                        )
                        ui.findings_list(view.decision["findings"])
                    ui.extraction_summary(view.extraction)
                    st.markdown("**History**")
                    st.dataframe(
                        pd.DataFrame(view.events)[["created_at", "from_status", "to_status", "actor", "comment"]],
                        hide_index=True,
                        width="stretch",
                    )
                    if view.action_runs:
                        st.markdown("**Actions**")
                        st.dataframe(
                            pd.DataFrame(view.action_runs)[
                                ["action_name", "status", "attempts", "last_http_status", "last_error", "updated_at"]
                            ],
                            hide_index=True,
                            width="stretch",
                        )
                    if view.status is ReceiptStatus.AUTO_REJECTED and st.button("Appeal (request manual check)"):
                        svc.appeal(view.receipt_id, actor=user or "anonymous", comment="appeal from app")
                        st.rerun()

# ---------------------------------------------------------------------------------- review
with review_tab:
    queue = svc.repo.list_receipts(status=ReceiptStatus.MANUAL_VALIDATION_NEEDED, limit=100)
    st.caption(f"{len(queue)} receipt(s) waiting for manual validation")
    for row in queue:
        with st.expander(
            f"{row['file_name']} · {row['policy_id']} · {ui.money(row['claimed_amount'], row['currency'])}"
        ):
            view = svc.get(row["receipt_id"])
            if view is None:
                continue
            a, b = st.columns([1, 1.6], gap="large")
            with a:
                ui.show_file(svc.file_bytes(view.receipt_id), view.content_type)
            with b:
                ui.findings_list(row["findings"])
                ui.extraction_summary(view.extraction)
                with st.form(f"review-{view.receipt_id}"):
                    amount = st.number_input(
                        "Eligible amount", min_value=0.0, value=float(row["eligible_amount"] or 0.0), step=0.01
                    )
                    comment = st.text_input("Comment")
                    c1, c2, c3 = st.columns(3)
                    approve = c1.form_submit_button("✅ Validate", type="primary")
                    reject = c2.form_submit_button("⛔ Reject")
                    rerun = c3.form_submit_button("🔁 Re-run model")
                if approve or reject:
                    if not user:
                        st.error("Enter your name in the sidebar first.")
                    else:
                        try:
                            svc.review(
                                view.receipt_id,
                                reviewer=user,
                                approve=bool(approve),
                                eligible_amount=amount if approve else None,
                                comment=comment or None,
                            )
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))
                if rerun:
                    svc.reprocess(view.receipt_id, actor=user or "anonymous")
                    st.rerun()

# ---------------------------------------------------------------------------------- operations
with ops_tab:
    counts = svc.repo.status_counts()
    receipts = svc.repo.list_receipts(limit=100_000)
    total = sum(counts.values())
    automated = counts.get("auto_validated", 0) + counts.get("auto_rejected", 0)
    payable = sum(
        r["eligible_amount"] or 0.0 for r in receipts if r["status"] in ("auto_validated", "manual_validated")
    )
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Receipts", total, border=True)
    k2.metric(
        "Automation rate",
        f"{automated / total:.0%}" if total else "–",
        border=True,
        help="Decided without a human (auto validated or auto rejected)",
    )
    k3.metric(
        "Payable",
        ui.money(payable, svc.policies.defaults.currency),
        border=True,
        help="Eligible amount of auto validated and manual validated receipts",
    )
    k4.metric("Waiting for review", counts.get("manual_validation_needed", 0), border=True)

    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("**Receipts by status**")
        by_status = pd.DataFrame(
            [{"status": s.value.replace("_", " "), "receipts": counts.get(s.value, 0)} for s in ReceiptStatus]
        )
        ui.bar_chart(by_status, "status", "receipts", value_title="receipts", sort=list(by_status["status"]))
    with right:
        st.markdown("**Why receipts need a human or get rejected**")
        codes: dict[str, int] = {}
        for r in receipts:
            for code in {f["code"] for f in r["findings"] if f.get("severity") in ("review", "reject")}:
                codes[code] = codes.get(code, 0) + 1
        ui.bar_chart(
            pd.DataFrame([{"finding": c, "receipts": n} for c, n in codes.items()]),
            "finding",
            "receipts",
            value_title="receipts",
        )

    st.markdown("**Status-driven actions** (payout, notifications)")
    runs = svc.repo.engine.query(
        "SELECT action_name AS action, status, count(*) AS runs FROM ops_action_runs GROUP BY action_name, status"
    )
    if runs:
        st.dataframe(pd.DataFrame(runs).sort_values(["action", "status"]), hide_index=True, width="stretch")
    else:
        st.caption("No action runs yet. Run the dispatcher below or wait for the cron.")

    st.markdown("**Control**")
    c1, c2, c3 = st.columns(3)
    if c1.button("▶ Process async backlog", width="stretch"):
        st.write(svc.process_pending())
    if c2.button("▶ Run action dispatcher", width="stretch"):
        from receipt_analyzer.actions import ActionDispatcher, load_actions

        report = ActionDispatcher(svc.repo, load_actions(settings.actions_file)).run_once()
        st.write(dict(report.counts) or "nothing to dispatch")
    if c3.button("▶ Rebuild silver/gold", width="stretch"):
        from receipt_analyzer.pipeline import build_layers

        st.dataframe(pd.DataFrame([r.__dict__ for r in build_layers(svc.repo.engine)]), hide_index=True)
    if svc.repo.engine.table_exists("gold_daily_kpis"):
        with st.expander("Daily KPIs (gold_daily_kpis, as of the last pipeline run)"):
            st.dataframe(
                pd.DataFrame(svc.repo.engine.query("SELECT * FROM gold_daily_kpis ORDER BY upload_date DESC")),
                hide_index=True,
            )
