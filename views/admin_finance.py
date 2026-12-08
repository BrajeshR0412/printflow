"""Protected shopkeeper financial analytics and CSV collection reports view."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import plotly.express as px
import streamlit as st

from database import get_admin_financial_jobs, get_admin_financial_summary
from queue_logic import STATUS_COMPLETED
from ui import PALETTE, apply_plotly_theme, render_empty_state, render_kpi_card, render_page_header
from views.shared import is_admin_authenticated, logout_admin, navigate_to, render_access_denied


def render_admin_financial_section() -> None:
    """Private shopkeeper financial analytics, revenue charts, and collection reports."""
    if not is_admin_authenticated():
        render_access_denied()
        return

    fin_summary = get_admin_financial_summary(is_admin_authenticated=True)
    completed_jobs = get_admin_financial_jobs(
        is_admin_authenticated=True,
        status_filter=STATUS_COMPLETED,
    )

    f1, f2, f3, f4 = st.columns(4)
    with f1:
        render_kpi_card(
            "Total Revenue",
            f"₹{fin_summary['total_revenue']:.2f}",
            f"{fin_summary['completed_jobs_count']} completed jobs (demo)",
            "wallet",
            "navy",
        )
    with f2:
        render_kpi_card(
            "Today's Revenue",
            f"₹{fin_summary['today_revenue']:.2f}",
            "Completed today (demo)",
            "clock",
            "green",
        )
    with f3:
        render_kpi_card(
            "Monthly Revenue",
            f"₹{fin_summary['monthly_revenue']:.2f}",
            datetime.now().strftime("%B %Y"),
            "bar-chart-3",
            "indigo",
        )
    with f4:
        render_kpi_card(
            "Avg. Job Earnings",
            f"₹{fin_summary['avg_order_value']:.2f}",
            f"B&W ₹{fin_summary['bw_revenue']:.0f} · Colour ₹{fin_summary['colour_revenue']:.0f}",
            "check-circle",
            "amber",
        )

    if not completed_jobs:
        render_empty_state(
            "No completed job revenue yet",
            "Mark jobs as Completed in the operations tab to generate financial trends and collection reports.",
            icon_name="wallet",
        )
        return

    df_comp = pd.DataFrame(completed_jobs)
    completion_source = df_comp["completed_at"].fillna(df_comp["updated_at"])
    df_comp["completed_dt"] = pd.to_datetime(completion_source)
    df_comp["date"] = df_comp["completed_dt"].dt.strftime("%Y-%m-%d")
    df_comp["month"] = df_comp["completed_dt"].dt.strftime("%Y-%m")
    df_comp["estimated_cost"] = df_comp["estimated_cost"].astype(float)
    df_comp["total_pages"] = df_comp["pages"].astype(int) * df_comp["copies"].astype(int)

    st.markdown("")
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        daily_rev = (
            df_comp.groupby("date", as_index=False)["estimated_cost"]
            .sum()
            .rename(columns={"date": "Date", "estimated_cost": "Revenue (₹)"})
            .sort_values("Date")
        )
        fig_daily_rev = px.area(
            daily_rev,
            x="Date",
            y="Revenue (₹)",
            markers=True,
            color_discrete_sequence=[PALETTE["green"]],
        )
        fig_daily_rev.update_traces(line=dict(width=2.5))
        apply_plotly_theme(fig_daily_rev, "Daily Revenue & Trends (Demo Rates)")
        st.plotly_chart(fig_daily_rev, width="stretch", config={"displayModeBar": False})

    with c2:
        monthly_rev = (
            df_comp.groupby("month", as_index=False)["estimated_cost"]
            .sum()
            .rename(columns={"month": "Month", "estimated_cost": "Revenue (₹)"})
            .sort_values("Month")
        )
        fig_monthly_rev = px.bar(
            monthly_rev,
            x="Month",
            y="Revenue (₹)",
            text_auto=".2f",
            color_discrete_sequence=[PALETTE["navy"]],
        )
        fig_monthly_rev.update_traces(marker_cornerradius=6)
        apply_plotly_theme(fig_monthly_rev, "Monthly Revenue Summary")
        st.plotly_chart(fig_monthly_rev, width="stretch", config={"displayModeBar": False})

    c3, c4 = st.columns(2, gap="medium")
    with c3:
        mode_rev = (
            df_comp.groupby("print_mode", as_index=False)["estimated_cost"]
            .sum()
            .rename(columns={"print_mode": "Print Mode", "estimated_cost": "Revenue (₹)"})
        )
        fig_mode_rev = px.pie(
            mode_rev,
            names="Print Mode",
            values="Revenue (₹)",
            hole=0.56,
            color="Print Mode",
            color_discrete_map={"Black & White": PALETTE["navy"], "Colour": PALETTE["indigo"]},
        )
        fig_mode_rev.update_traces(textposition="inside", textinfo="percent+label")
        apply_plotly_theme(fig_mode_rev, "Printing Mode Revenue (Black & White vs Colour)")
        st.plotly_chart(fig_mode_rev, width="stretch", config={"displayModeBar": False})

    with c4:
        dept_rev = (
            df_comp.groupby("department", as_index=False)["estimated_cost"]
            .sum()
            .rename(columns={"department": "Department", "estimated_cost": "Earnings (₹)"})
            .sort_values("Earnings (₹)", ascending=False)
        )
        fig_dept_rev = px.bar(
            dept_rev,
            x="Department",
            y="Earnings (₹)",
            text_auto=".2f",
            color_discrete_sequence=[PALETTE["indigo"]],
        )
        fig_dept_rev.update_traces(marker_cornerradius=6)
        apply_plotly_theme(fig_dept_rev, "Completed Job Earnings by Department")
        st.plotly_chart(fig_dept_rev, width="stretch", config={"displayModeBar": False})

    st.markdown(
        f'<div style="display:flex; align-items:center; justify-content:space-between; margin:0.75rem 0 0.4rem 0;">'
        f'<span style="font-size:1rem; font-weight:600; color:{PALETTE["text"]};">Collection Reports (Completed Jobs)</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    report_df = pd.DataFrame(
        [
            {
                "Ticket ID": j["ticket_id"],
                "Student": f"{j['student_name']} ({j['roll_number']})",
                "Department": j["department"],
                "Document": j["document_name"],
                "Print Mode": j["print_mode"],
                "Total Pages": int(j["pages"]) * int(j["copies"]),
                "Earnings (₹)": round(float(j["estimated_cost"]), 2),
                "Completion Method": j.get("completion_method") or "PIN",
                "Completed At": j.get("completed_at") or j["updated_at"],
            }
            for j in completed_jobs
        ]
    )
    st.dataframe(report_df, width="stretch", hide_index=True)

    csv_bytes = report_df.to_csv(index=False).encode("utf-8")
    st.download_button(
        "Download Collection Report (CSV)",
        data=csv_bytes,
        file_name=f"printflow_collection_report_{datetime.now().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        key="admin_download_collection_csv",
    )


def render_admin_financial_analytics_page() -> None:
    """Dedicated protected Admin Financial Analytics & Collection Reports page."""
    if not is_admin_authenticated():
        render_access_denied()
        return

    head_col, out_col = st.columns([4, 0.9], vertical_alignment="center")
    with head_col:
        render_page_header(
            title="Admin Financial Analytics",
            subtitle="Private shopkeeper revenue summaries, daily/monthly trends, and collection reports.",
            eyebrow="Restricted Financial Data",
        )
    with out_col:
        if st.button("Log Out", width="stretch", key="fin_logout_btn"):
            logout_admin()
            navigate_to("Overview")

    render_admin_financial_section()
