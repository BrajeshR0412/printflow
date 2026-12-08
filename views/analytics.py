"""Student-safe operational Analytics page view for PrintFlow."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from database import resolve_db_path
from ui import PALETTE, apply_plotly_theme, render_empty_state, render_kpi_card, render_page_header
from views.shared import get_cached_student_analytics


def render_analytics_page() -> None:
    """Student Analytics: operational print volume & job distribution (zero financial data)."""
    render_page_header(
        title="Campus Printing Analytics",
        subtitle="Non-financial insights into daily print demand, mode split, queue completion, and page volume.",
        eyebrow="Operational Insights",
    )

    analytics = get_cached_student_analytics(str(resolve_db_path()))
    kpis = analytics["kpis"]
    total_requests = kpis["total_jobs"]
    if total_requests == 0:
        render_empty_state(
            "No analytics data yet",
            "Submit print jobs to populate volume, mode split, and page metrics.",
            icon_name="bar-chart-3",
        )
        return

    total_pages_printed = kpis["total_pages_printed"]
    completed_count = kpis["completed_jobs"]
    pending_count = kpis["active_jobs"] + kpis["ready_jobs"]
    closed_count = kpis["rejected_jobs"] + kpis["cancelled_jobs"]

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Total Requests", total_requests, "All campus jobs", "layers", "navy")
    with k2:
        render_kpi_card("Total Pages Printed", total_pages_printed, "Ready + Completed", "file-text", "indigo")
    with k3:
        render_kpi_card("Completed Jobs", completed_count, "Successfully collected", "check-circle", "green")
    with k4:
        render_kpi_card("Pending / Active Jobs", pending_count, "In queue or ready", "hourglass", "amber")

    st.markdown("")
    r1_c1, r1_c2 = st.columns(2, gap="medium")

    with r1_c1:
        daily_counts = pd.DataFrame(analytics["daily_counts"])
        fig_daily = px.bar(
            daily_counts,
            x="Date",
            y="Requests",
            text_auto=True,
            color_discrete_sequence=[PALETTE["navy"]],
        )
        fig_daily.update_traces(marker_cornerradius=6, hovertemplate="Date: %{x}<br>Requests: %{y}<extra></extra>")
        apply_plotly_theme(fig_daily, "Daily Printing Volume")
        fig_daily.update_yaxes(title_text="Requests")
        st.plotly_chart(fig_daily, width="stretch", config={"displayModeBar": False})

    with r1_c2:
        mode_counts = pd.DataFrame(analytics["mode_counts"])
        fig_mode = px.pie(
            mode_counts,
            names="Print Mode",
            values="Jobs",
            hole=0.56,
            color="Print Mode",
            color_discrete_map={"Black & White": PALETTE["navy"], "Colour": PALETTE["indigo"]},
        )
        fig_mode.update_traces(textposition="inside", textinfo="percent+label")
        apply_plotly_theme(fig_mode, "Black & White vs Colour")
        st.plotly_chart(fig_mode, width="stretch", config={"displayModeBar": False})

    r2_c1, r2_c2 = st.columns(2, gap="medium")

    with r2_c1:
        status_rows = [
            {"Category": "Completed", "Jobs": completed_count},
            {"Category": "Pending / Active", "Jobs": pending_count},
            {"Category": "Rejected / Cancelled", "Jobs": closed_count},
        ]
        status_counts = pd.DataFrame([row for row in status_rows if row["Jobs"] > 0])
        fig_status = px.bar(
            status_counts,
            x="Category",
            y="Jobs",
            text_auto=True,
            color="Category",
            color_discrete_map={
                "Completed": PALETTE["green"],
                "Pending / Active": PALETTE["amber"],
                "Rejected / Cancelled": PALETTE["red"],
            },
        )
        fig_status.update_traces(marker_cornerradius=6)
        apply_plotly_theme(fig_status, "Completed vs Pending Jobs")
        fig_status.update_layout(showlegend=False)
        st.plotly_chart(fig_status, width="stretch", config={"displayModeBar": False})

    with r2_c2:
        pages_by_dept = pd.DataFrame(analytics["pages_by_dept"])
        if not pages_by_dept.empty:
            fig_pages = px.bar(
                pages_by_dept,
                x="Department",
                y="Pages Printed",
                color="Print Mode",
                barmode="stack",
                text_auto=True,
                color_discrete_map={"Black & White": PALETTE["navy"], "Colour": PALETTE["indigo"]},
            )
            fig_pages.update_traces(marker_cornerradius=5)
            apply_plotly_theme(fig_pages, "Total Pages Printed by Department")
            st.plotly_chart(fig_pages, width="stretch", config={"displayModeBar": False})
        else:
            render_empty_state("No printed pages yet", "Pages appear here once jobs reach Ready for Collection or Completed.")
