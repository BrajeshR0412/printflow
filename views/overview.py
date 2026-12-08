"""Home Overview page view for PrintFlow."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from database import (
    list_public_active_and_ready_jobs,
    list_recent_public_jobs,
    resolve_db_path,
)
from queue_logic import (
    STATUS_PRINTING,
    build_active_queue,
    estimate_wait_from_active_queue,
    format_wait_time,
    mask_roll_number,
)
from ui import (
    PALETTE,
    icon_svg,
    render_empty_state,
    render_kpi_card,
    render_page_header,
    render_status_badge,
)
from views.shared import get_cached_public_metrics, navigate_to


def render_overview_page(settings: dict[str, float]) -> None:
    """Home Dashboard: executive student overview, live queue pulse, and recent jobs."""
    head_col, cta_col = st.columns([3.2, 1.15], vertical_alignment="center")
    with head_col:
        render_page_header(
            title="Good morning, Student!",
            subtitle="Manage your printing requests effortlessly.",
            eyebrow="Campus Printing Portal",
        )
    with cta_col:
        if st.button("+ Create Print Request", type="primary", width="stretch", key="home_cta_new"):
            navigate_to("New Print Request")

    metrics = get_cached_public_metrics(str(resolve_db_path()))
    active_and_ready_jobs = list_public_active_and_ready_jobs()
    recent_jobs = list_recent_public_jobs(limit=8)
    active_queue = build_active_queue(
        active_and_ready_jobs,
        pages_per_minute=settings["pages_per_minute"],
        handling_minutes=settings["handling_minutes"],
    )
    approx_wait = estimate_wait_from_active_queue(active_queue)
    waiting_in_queue = metrics["submitted_jobs"] + metrics["accepted_jobs"]

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        render_kpi_card(
            "Total Print Jobs",
            metrics["total_jobs"],
            "All recorded campus tickets",
            icon_name="layers",
            tone="navy",
        )
    with c2:
        render_kpi_card(
            "Active Requests",
            metrics["active_jobs"],
            f"{metrics['printing_jobs']} printing · {metrics['ready_jobs']} ready",
            icon_name="activity",
            tone="indigo",
        )
    with c3:
        render_kpi_card(
            "Waiting in Queue",
            waiting_in_queue,
            f"Est. wait {format_wait_time(approx_wait)} (approx.)",
            icon_name="hourglass",
            tone="amber",
        )
    with c4:
        render_kpi_card(
            "Completed Jobs",
            metrics["completed_jobs"],
            f"{metrics['total_pages_printed']} total pages printed",
            icon_name="check-circle",
            tone="green",
        )

    st.markdown("")
    left_col, right_col = st.columns([1.25, 1], gap="medium")

    printing_now = [entry for entry in active_queue if entry["status"] == STATUS_PRINTING]
    with left_col:
        with st.container(border=True, key="card_currently_printing"):
            st.markdown(
                f'<div class="pf-card-title">'
                f'{icon_svg("printer", size=17, color=PALETTE["navy"])}'
                f"<span>Currently Printing</span></div>",
                unsafe_allow_html=True,
            )
            if printing_now:
                for entry in printing_now:
                    proc_mins = entry["job_processing_minutes"]
                    st.markdown(
                        f"""
                        <div class="pf-printing-highlight" style="margin-bottom:0.55rem;">
                            <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
                                <span class="pf-ticket-mono">{html.escape(entry['ticket_id'])}</span>
                                {render_status_badge(entry['status'])}
                            </div>
                            <div style="margin-top:0.45rem; font-size:0.84rem; color:{PALETTE['muted']};">
                                {html.escape(entry['department'])} · Student {html.escape(mask_roll_number(entry['roll_number']))} ·
                                <strong>{entry['total_pages']} pages</strong> ({entry['pages']} × {entry['copies']}) · ~{proc_mins:.1f} min
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
            else:
                st.markdown(
                    f'<div style="font-size:0.87rem; color:{PALETTE["muted"]}; padding:0.4rem 0;">'
                    "No job is physically printing at this moment. Next accepted request will start shortly."
                    "</div>",
                    unsafe_allow_html=True,
                )

    with right_col:
        st.markdown(
            f"""
            <div class="pf-card">
                <div class="pf-card-title">
                    {icon_svg("clock", size=17, color=PALETTE["indigo"])}
                    <span>Live Queue Summary</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Jobs ahead in queue</span>
                    <span class="pf-summary-val">{len(active_queue)} active</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Estimated waiting time</span>
                    <span class="pf-summary-val">{html.escape(format_wait_time(approx_wait))} (approx.)</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Demo printer speed</span>
                    <span class="pf-summary-val">{settings['pages_per_minute']:.0f} pages/min + {settings['handling_minutes']:.1f}m</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Demo pricing</span>
                    <span class="pf-summary-val">₹{settings['bw_rate']:.0f} B&W · ₹{settings['colour_rate']:.0f} Colour</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        q_btn_col1, q_btn_col2 = st.columns(2)
        with q_btn_col1:
            if st.button("Open Live Queue", width="stretch", key="home_open_queue"):
                navigate_to("Live Queue")
        with q_btn_col2:
            if st.button("Track My Job", width="stretch", key="home_open_track"):
                navigate_to("Track My Job")

    st.markdown(
        f'<div style="display:flex; align-items:center; gap:0.5rem; margin:0.75rem 0 0.35rem 0;">'
        f'{icon_svg("file-text", size=17, color=PALETTE["navy"])}'
        f'<span style="font-size:1.05rem; font-weight:600; color:{PALETTE["text"]};">Recent Printing Activity</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    st.caption(
        "Student names, full roll numbers, and document titles are masked on public views. "
        "Search your Ticket ID or Roll Number on Track My Job for full details."
    )

    recent_jobs = recent_jobs[:8]
    if not recent_jobs:
        render_empty_state(
            "No print jobs recorded yet",
            "Create your first print request to receive a queue token and live wait estimate.",
        )
        return

    recent_df = pd.DataFrame(
        [
            {
                "Ticket ID": j["ticket_id"],
                "Department": j["department"],
                "Student": mask_roll_number(j["roll_number"]),
                "Print Type": j["print_mode"],
                "Paper": f"{j['paper_size']} · {j['print_sides']}",
                "Total Pages": int(j["pages"]) * int(j["copies"]),
                "Status": j["status"],
                "Submitted At": j["created_at"],
            }
            for j in recent_jobs
        ]
    )
    st.dataframe(recent_df, width="stretch", hide_index=True)
