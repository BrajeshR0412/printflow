"""PIN-protected ticket tracking and student cancellation page view."""

from __future__ import annotations

import html
import time

import pandas as pd
import streamlit as st

from database import (
    cancel_print_job_with_pin,
    get_job_by_ticket,
    get_job_events_for_student,
    get_ticket_lockout_status,
    list_public_active_and_ready_jobs,
    lookup_tickets_by_roll_number_minimal,
    verify_student_ticket_access,
)
from queue_logic import (
    STATUS_READY,
    STATUS_SUBMITTED,
    format_wait_time,
    get_queue_status_for_ticket,
)
from security import CANCELLATION_REASONS, TICKET_VERIFY_EXPIRY_SECONDS
from ui import (
    PALETTE,
    build_progress_timeline_html,
    build_reason_banners_html,
    icon_svg,
    render_audit_timeline,
    render_empty_state,
    render_notice,
    render_page_header,
    render_status_badge,
)
from views.shared import clear_verified_ticket_state


@st.fragment(run_every="30s")
def _render_verified_ticket_fragment(settings: dict[str, float]) -> None:
    """Auto-expiring verified ticket details fragment (checks 5-minute TTL every 30s)."""
    active_verified_tid = st.session_state.get("verified_ticket_id")
    verified_at = st.session_state.get("verified_at")

    if not active_verified_tid or verified_at is None:
        return

    if (time.time() - float(verified_at)) >= TICKET_VERIFY_EXPIRY_SECONDS:
        clear_verified_ticket_state()
        st.session_state["verify_expired_msg"] = True
        st.rerun(scope="app")

    lock_state = get_ticket_lockout_status(active_verified_tid)
    if lock_state.get("locked"):
        clear_verified_ticket_state()
        st.error("Ticket locked for security. Please contact the printing counter.")
        return

    job = get_job_by_ticket(active_verified_tid)
    if job is None:
        clear_verified_ticket_state()
        st.error("Unable to verify ticket. Please check your details or contact the printing counter.")
        return

    events = get_job_events_for_student(active_verified_tid, pin_verified=True)
    all_jobs = list_public_active_and_ready_jobs()
    q_info = get_queue_status_for_ticket(
        all_jobs,
        job["ticket_id"],
        pages_per_minute=settings["pages_per_minute"],
        handling_minutes=settings["handling_minutes"],
    )

    if q_info["in_queue"]:
        queue_pos_text = f"#{q_info['queue_position']} ({q_info['jobs_ahead']} ahead)"
        wait_text = f"{format_wait_time(q_info['estimated_wait_minutes'])} (approx.)"
    elif job["status"] == STATUS_READY:
        queue_pos_text = "At Pickup Counter"
        wait_text = "Ready for collection"
    else:
        queue_pos_text = "Completed / Closed"
        wait_text = "—"

    total_pages = int(job["pages"]) * int(job["copies"])
    reason_banner_html = build_reason_banners_html(job, include_override=False)
    timeline_html = build_progress_timeline_html(job["status"])

    hdr_l, hdr_r = st.columns([3.2, 0.9], vertical_alignment="center")
    with hdr_l:
        st.caption("Private details automatically hide after 5 minutes or when you leave this page.")
    with hdr_r:
        if st.button("Hide Details", width="stretch", key="track_hide_details_btn"):
            clear_verified_ticket_state()
            st.rerun(scope="app")

    st.markdown(
        f"""
        <div class="pf-card">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.6rem;">
                <div>
                    <span class="pf-ticket-mono" style="font-size:1.08rem;">{html.escape(job['ticket_id'])}</span>
                    <span style="color:{PALETTE['text']}; font-weight:600; margin-left:0.65rem;">
                        {html.escape(job['document_name'])}
                    </span>
                </div>
                <div>{render_status_badge(job['status'])}</div>
            </div>
            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap:0.75rem; margin-top:0.85rem; font-size:0.86rem;">
                <div><span style="color:{PALETTE['muted']};">Estimated Cost (Demo)</span><br><strong>₹{float(job['estimated_cost']):.2f}</strong></div>
                <div><span style="color:{PALETTE['muted']};">Queue Position</span><br><strong>{html.escape(queue_pos_text)}</strong></div>
                <div><span style="color:{PALETTE['muted']};">Est. Waiting Time</span><br><strong>{html.escape(wait_text)}</strong></div>
                <div><span style="color:{PALETTE['muted']};">Specifications</span><br><strong>{total_pages} pages ({html.escape(job['print_mode'])}, {html.escape(job['paper_size'])}, {html.escape(job['print_sides'])})</strong></div>
                <div><span style="color:{PALETTE['muted']};">Submitted At</span><br><strong>{html.escape(job['created_at'])}</strong></div>
            </div>
            {reason_banner_html}
            {timeline_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f'<div style="font-size:1rem; font-weight:600; color:{PALETTE["text"]}; margin:0.75rem 0 0.35rem 0;">'
        "Status History"
        "</div>",
        unsafe_allow_html=True,
    )
    render_audit_timeline(events, include_actor=False)

    if job["status"] == STATUS_SUBMITTED:
        st.markdown("")
        with st.expander(f"Cancel Print Request ({job['ticket_id']})", expanded=False):
            st.caption(
                "Cancellation is permitted only while your job is in 'Submitted' status. "
                "Both your 6-digit Pickup PIN and a cancellation reason are required."
            )
            with st.form(f"cancel_form_{job['ticket_id']}", border=False):
                cancel_pin = st.text_input(
                    "Confirm 6-Digit Pickup PIN *",
                    type="password",
                    max_chars=6,
                    placeholder="Enter 6-digit PIN",
                )
                cancel_reason = st.selectbox("Cancellation Reason *", CANCELLATION_REASONS)
                cancel_note = st.text_input(
                    "Additional Explanation (optional, required if 'Other')",
                    max_chars=250,
                    placeholder="Briefly explain why you are cancelling...",
                )
                cancel_submit = st.form_submit_button("Confirm Cancellation", type="primary")

            if cancel_submit:
                try:
                    cancel_print_job_with_pin(
                        ticket_id=job["ticket_id"],
                        pin=cancel_pin,
                        reason=cancel_reason,
                        note=cancel_note,
                    )
                    st.session_state["track_flash"] = (
                        f"Ticket {job['ticket_id']} has been cancelled. Reason recorded: {cancel_reason}."
                    )
                    st.rerun(scope="app")
                except (ValueError, PermissionError) as exc:
                    st.error(str(exc))


def render_track_job_page(settings: dict[str, float]) -> None:
    """Track My Job: PIN-protected ticket tracking, minimal roll lookup, cancellation, and history."""
    render_page_header(
        title="Track My Job",
        subtitle="Verify with your Ticket ID and 6-digit Pickup PIN to view private details, history, or cancel.",
        eyebrow="Secure Order Tracking",
    )

    if st.session_state.get("track_flash"):
        st.success(st.session_state.pop("track_flash"))
    if st.session_state.pop("verify_expired_msg", False):
        st.info("Your ticket verification expired after 5 minutes for privacy. Please re-enter your Pickup PIN.")

    with st.container(border=True, key="card_lookup"):
        st.markdown(
            f'<div class="pf-card-title">'
            f'{icon_svg("search", size=17, color=PALETTE["navy"])}'
            f"<span>Lookup Print Request</span></div>",
            unsafe_allow_html=True,
        )
        search_mode = st.radio(
            "Lookup Method",
            ["Ticket ID + Pickup PIN", "Roll Number (Status Only)"],
            horizontal=True,
            key="track_lookup_mode",
        )

        default_ticket = st.session_state.get("track_prefill_ticket", "")
        if search_mode == "Ticket ID + Pickup PIN":
            c_tid, c_pin, c_btn1, c_btn2 = st.columns([1.4, 1.1, 0.75, 0.75], vertical_alignment="bottom")
            with c_tid:
                ticket_input = st.text_input(
                    "Ticket ID",
                    value=default_ticket,
                    max_chars=30,
                    placeholder="e.g., PF-20261208-001",
                    key="track_ticket_input",
                )
            with c_pin:
                pin_input = st.text_input(
                    "6-Digit Pickup PIN",
                    type="password",
                    max_chars=6,
                    placeholder="Enter 6-digit PIN",
                    key="track_pin_input",
                )
            with c_btn1:
                verify_clicked = st.button("Verify & Track", type="primary", width="stretch", key="track_search_btn")
            with c_btn2:
                refresh_clicked = st.button("Refresh", width="stretch", key="track_refresh_btn")
        else:
            col_r, col_b = st.columns([3.0, 1.0], vertical_alignment="bottom")
            with col_r:
                roll_query = st.text_input(
                    "Roll Number",
                    max_chars=20,
                    placeholder="Enter Roll Number (e.g., CS2024052)",
                    key="track_roll_input",
                )
            with col_b:
                roll_clicked = st.button("Check Status", type="primary", width="stretch", key="track_roll_btn")

    if search_mode == "Ticket ID + Pickup PIN":
        clean_tid = ticket_input.strip().upper()
        if verify_clicked:
            auth_res = verify_student_ticket_access(clean_tid, pin_input)
            if auth_res.get("verified"):
                st.session_state["verified_ticket_id"] = clean_tid
                st.session_state["verified_at"] = time.time()
            else:
                clear_verified_ticket_state()
                st.error(
                    auth_res.get(
                        "error",
                        "Unable to verify ticket. Please check your details or contact the printing counter.",
                    )
                )
                return
        elif refresh_clicked:
            pass

        active_verified_tid = st.session_state.get("verified_ticket_id")
        verified_at = st.session_state.get("verified_at")

        if active_verified_tid and verified_at is not None:
            if (time.time() - float(verified_at)) >= TICKET_VERIFY_EXPIRY_SECONDS:
                clear_verified_ticket_state()
                st.info("Your ticket verification expired after 5 minutes for privacy. Please re-enter your Pickup PIN.")
                return

        if not active_verified_tid or (clean_tid and clean_tid != active_verified_tid):
            render_empty_state(
                "Enter Ticket ID and 6-Digit Pickup PIN",
                "Private document details, estimated cost, and status history unlock only after PIN verification.",
                icon_name="lock",
            )
            return

        _render_verified_ticket_fragment(settings)

    else:
        if roll_clicked:
            st.session_state["active_roll_query"] = roll_query.strip().upper()

        active_roll = st.session_state.get("active_roll_query", "")
        if not active_roll:
            render_empty_state(
                "Roll Number Status Lookup",
                "For your privacy, Roll Number lookup displays only Ticket IDs and current statuses. "
                "Use Ticket ID + 6-digit Pickup PIN to view document details, cost, or cancel.",
                icon_name="shield-check",
            )
            return

        minimal_rows = lookup_tickets_by_roll_number_minimal(active_roll)
        if not minimal_rows:
            render_empty_state(
                "No tickets found",
                f"No print requests found for Roll Number {active_roll}.",
                icon_name="inbox",
            )
            return

        render_notice(
            f"Showing {len(minimal_rows)} ticket(s) for Roll Number {active_roll}. "
            "Document names, costs, and history are hidden until verified with your Ticket ID and 6-digit Pickup PIN.",
            icon_name="lock",
        )
        minimal_df = pd.DataFrame(
            [{"Ticket ID": r["ticket_id"], "Current Status": r["status"]} for r in minimal_rows]
        )
        st.dataframe(minimal_df, width="stretch", hide_index=True)
