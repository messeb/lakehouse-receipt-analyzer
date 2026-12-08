"""Rendering helpers for the Streamlit app."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from receipt_analyzer.models import Decision, ReceiptExtraction, ReceiptStatus

STATUS_STYLE: dict[str, tuple[str, str]] = {
    "in_progress": ("⏳", "gray"),
    "auto_validated": ("✅", "green"),
    "manual_validation_needed": ("🧑‍⚖️", "orange"),
    "manual_validated": ("✅", "green"),
    "auto_rejected": ("⛔", "red"),
    "manual_rejected": ("⛔", "red"),
}


def status_badge(status: str | ReceiptStatus) -> None:
    value = str(getattr(status, "value", status))
    icon, color = STATUS_STYLE.get(value, ("•", "gray"))
    st.badge(value.replace("_", " "), icon=icon, color=color)  # type: ignore[arg-type]


def money(value: float | None, currency: str | None) -> str:
    return "–" if value is None else f"{value:,.2f} {currency or ''}".strip()


def findings_list(findings: list[dict[str, Any]]) -> None:
    icons = {"reject": "⛔", "review": "🔎", "info": "ℹ️"}
    if not findings:
        st.success("All checks passed.")
    for f in findings:
        st.markdown(f"{icons.get(f['severity'], '•')} **{f['code']}**: {f['message']}")


def decision_card(decision: Decision) -> None:
    c1, c2, c3 = st.columns(3)
    with c1:
        st.caption("Decision")
        status_badge(decision.outcome.value)
    c2.metric("Claimed", money(decision.claimed_amount, decision.currency))
    c3.metric("Eligible payout", money(decision.eligible_amount, decision.currency))
    st.caption(f"Policy: **{decision.policy_id or 'none matched'}** · rules {decision.rules_version}")
    findings_list([f.model_dump(mode="json") for f in decision.findings])
    with st.expander("Valid for which purpose? (all policies)"):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "policy": e.policy_name,
                        "result": e.outcome.value,
                        "eligible": e.eligible_amount,
                        "reasons": "; ".join(f.code for f in e.findings if f.severity.value != "info"),
                    }
                    for e in decision.evaluations
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    chosen = next((e for e in decision.evaluations if e.policy_id == decision.policy_id), None)
    if chosen and chosen.items:
        st.markdown("**Items**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "item": i.description,
                        "category": i.category.value,
                        "price": i.total_price,
                        "eligible": "✅" if i.eligible else "❌",
                        "why not": i.reason or "",
                    }
                    for i in chosen.items
                ]
            ),
            hide_index=True,
            width="stretch",
        )


def extraction_summary(ex: ReceiptExtraction | None) -> None:
    if ex is None:
        st.info("No extraction yet.")
        return
    r = ex.retailer
    st.markdown(
        f"**{(r.name if r else None) or 'Unknown merchant'}** · {ex.receipt_type.value} · "
        f"{ex.purchase_date or 'no date'} · confidence {ex.confidence:.2f}"
    )
    if ex.stay_start or ex.stay_end:
        st.caption(f"Stay {ex.stay_start} → {ex.stay_end} ({ex.nights} nights)")
    if ex.items:
        st.dataframe(pd.DataFrame([i.model_dump(mode="json") for i in ex.items]), hide_index=True, width="stretch")
    if ex.notes:
        st.caption(f"Model notes: {ex.notes}")


def show_file(content: bytes, content_type: str) -> None:
    if content_type == "application/pdf":
        from receipt_analyzer.extraction.base import Document

        pages = Document(content, "receipt.pdf", content_type).page_images(max_pages=1)
        st.image(pages[0], width="stretch")
    else:
        st.image(content, width="stretch")


# Charts: one series, so one hue; validated (dataviz checks) against the light surface.
CHART_COLOR = "#0b8a6a"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"


def bar_chart(df: pd.DataFrame, category: str, value: str, *, value_title: str, sort: list[str] | None = None) -> None:
    """Thin horizontal bars from one baseline, 4px rounded data-ends, value at the tip, hover tooltip."""
    import altair as alt

    if df.empty:
        st.caption("No data yet.")
        return
    order: Any = sort if sort is not None else "-x"
    y = alt.Y(
        f"{category}:N",
        sort=order,
        title=None,
        axis=alt.Axis(labelColor=TEXT_PRIMARY, labelLimit=260, ticks=False, domain=False),
    )
    x = alt.X(f"{value}:Q", title=None, axis=None, scale=alt.Scale(domainMin=0, nice=False))
    tooltip = [
        alt.Tooltip(f"{category}:N", title=category.replace("_", " ")),
        alt.Tooltip(f"{value}:Q", title=value_title),
    ]
    base = alt.Chart(df).encode(y=y, x=x, tooltip=tooltip)
    bars = base.mark_bar(size=18, cornerRadiusEnd=4, color=CHART_COLOR)
    labels = base.mark_text(align="left", dx=6, color=TEXT_PRIMARY, fontSize=13).encode(text=f"{value}:Q")
    height = max(28 * len(df) + 10, 80)
    chart = (bars + labels).properties(height=height).configure_view(stroke=None)
    st.altair_chart(chart, width="stretch")
