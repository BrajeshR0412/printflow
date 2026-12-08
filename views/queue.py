"""Live Queue monitor page view for PrintFlow."""

from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from database import list_public_active_and_ready_jobs
from queue_logic import (
    STATUS_PRINTING,
    STATUS_READY,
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
    render_notice,
    render_page_header,
    render_status_badge,
)


def render_live_queue_page(settings: dict[str, float]) -> None:
    """Live Queue: logistics-inspired active queue monitor with strict privacy masking."""
    head_col, btn_col = st.columns([3.4, 0.9], vertical_alignment="center")
    with head_col:
        render_page_header(
            title="Live Queue",
            subtitle="Real-time FIFO printing pipeline with approximate waiting estimates.",
            eyebrow="Queue Monitor",
        )
    with btn_col:
        if st.button("Refresh Queue", type="primary", width="stretch", key="queue_refresh_btn"):
            st.rerun()

    render_notice(
        f"Privacy protection active: full student names, roll numbers, and document titles are never shown on the public queue. "
        f"Estimated times are approximate using a configurable demo speed of {settings['pages_per_minute']:.0f} pages/min "
        f"plus {settings['handling_minutes']:.1f} min handling per job.",
        icon_name="info",
    )

    all_jobs = list_public_active_and_ready_jobs()
    active_queue = build_active_queue(
        all_jobs,
        pages_per_minute=settings["pages_per_minute"],
        handling_minutes=settings["handling_minutes"],
    )
    printing_jobs = [entry for entry in active_queue if entry["status"] == STATUS_PRINTING]
    waiting_jobs = [entry for entry in active_queue if entry["status"] != STATUS_PRINTING]
    ready_jobs = [j for j in all_jobs if j["status"] == STATUS_READY]

    total_pages_queued = sum(entry["total_pages"] for entry in active_queue)
    total_wait = estimate_wait_from_active_queue(active_queue)

    k1, k2, k3 = st.columns(3)
    with k1:
        render_kpi_card("Active Queue", len(active_queue), f"{len(printing_jobs)} printing · {len(waiting_jobs)} waiting", "list-ordered", "navy")
    with k2:
        render_kpi_card("Queued Pages", total_pages_queued, f"Speed: {settings['pages_per_minute']:.0f} pg/min (demo)", "file-text", "indigo")
    with k3:
        render_kpi_card("Est. Queue Clear Time", format_wait_time(total_wait), "Approximate for new jobs", "clock", "amber")

    st.markdown(
        f'<div style="display:flex; align-items:center; gap:0.5rem; margin:1.1rem 0 0.55rem 0;">'
        f'{icon_svg("printer", size=17, color=PALETTE["amber"])}'
        f'<span style="font-size:1.02rem; font-weight:600; color:{PALETTE["text"]};">Currently Printing</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    if printing_jobs:
        for entry in printing_jobs:
            st.markdown(
                f"""
                <div class="pf-printing-highlight">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                        <div style="display:flex; align-items:center; gap:0.75rem;">
                            <span class="pf-pos-chip" style="background:#FEF7E0; color:#8A6000;">#{entry['queue_position']}</span>
                            <span class="pf-ticket-mono" style="font-size:1rem;">{html.escape(entry['ticket_id'])}</span>
                            <span style="font-size:0.84rem; color:{PALETTE['muted']};">
                                {html.escape(entry['department'])} · {html.escape(mask_roll_number(entry['roll_number']))}
                            </span>
                        </div>
                        {render_status_badge(entry['status'])}
                    </div>
                    <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap:0.6rem; margin-top:0.7rem; font-size:0.84rem;">
                        <div><span style="color:{PALETTE['muted']};">Page Count</span><br><strong>{entry['pages']} pages</strong></div>
                        <div><span style="color:{PALETTE['muted']};">Copies</span><br><strong>{entry['copies']}</strong></div>
                        <div><span style="color:{PALETTE['muted']};">Mode & Paper</span><br><strong>{html.escape(entry['print_mode'])} · {html.escape(entry['paper_size'])}</strong></div>
                        <div><span style="color:{PALETTE['muted']};">Est. Processing Time</span><br><strong>~{entry['job_processing_minutes']:.1f} min</strong></div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
    else:
        render_empty_state("Printer is currently idle", "No job is in Printing status right now.", icon_name="printer")

    st.markdown(
        f'<div style="display:flex; align-items:center; gap:0.5rem; margin:1.1rem 0 0.55rem 0;">'
        f'{icon_svg("hourglass", size=17, color=PALETTE["navy"])}'
        f'<span style="font-size:1.02rem; font-weight:600; color:{PALETTE["text"]};">Waiting Queue</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    if waiting_jobs:
        for entry in waiting_jobs:
            st.markdown(
                f"""
                <div class="pf-queue-row-card">
                    <div><span class="pf-pos-chip">#{entry['queue_position']}</span></div>
                    <div>
                        <div class="pf-ticket-mono">{html.escape(entry['ticket_id'])}</div>
                        <div style="font-size:0.76rem; color:{PALETTE['muted']};">
                            {html.escape(entry['department'])} · {html.escape(mask_roll_number(entry['roll_number']))}
                        </div>
                    </div>
                    <div style="font-size:0.84rem;">
                        <strong>{entry['pages']} pg × {entry['copies']}</strong>
                        <div style="font-size:0.75rem; color:{PALETTE['muted']};">{html.escape(entry['print_mode'])}</div>
                    </div>
                    <div style="font-size:0.84rem;">
                        <strong>~{entry['job_processing_minutes']:.1f} min</strong>
                        <div style="font-size:0.75rem; color:{PALETTE['muted']};">Print time</div>
                    </div>
                    <div style="font-size:0.84rem;">
                        <strong>{html.escape(format_wait_time(entry['estimated_wait_minutes']))}</strong>
                        <div style="font-size:0.75rem; color:{PALETTE['muted']};">Approx. wait</div>
                    </div>
                    <div style="text-align:right;">{render_status_badge(entry['status'])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
    else:
        render_empty_state("Waiting queue is clear", "New requests submitted now will be next in line.", icon_name="check-circle")

    st.markdown(
        f'<div style="display:flex; align-items:center; gap:0.5rem; margin:1.15rem 0 0.55rem 0;">'
        f'{icon_svg("package-check", size=17, color=PALETTE["green"])}'
        f'<span style="font-size:1.02rem; font-weight:600; color:{PALETTE["text"]};">Ready for Collection Counter</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    if ready_jobs:
        ready_df = pd.DataFrame(
            [
                {
                    "Ticket ID": j["ticket_id"],
                    "Department": j["department"],
                    "Student": mask_roll_number(j["roll_number"]),
                    "Pages": j["pages"],
                    "Copies": j["copies"],
                    "Ready Since": j["updated_at"],
                }
                for j in ready_jobs
            ]
        )
        st.dataframe(ready_df, width="stretch", hide_index=True)
    else:
        st.caption("No completed prints waiting for pickup right now.")
