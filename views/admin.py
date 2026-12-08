"""Admin Operations Console page view for PrintFlow."""

from __future__ import annotations

import html
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from database import (
    complete_job_lost_pin_override,
    complete_job_with_pin,
    get_admin_financial_jobs,
    get_admin_financial_summary,
    get_job_by_ticket,
    get_job_events_for_admin,
    get_ticket_lockout_status,
    issue_legacy_recovery_pin,
    resolve_db_path,
    unlock_ticket_pin,
    update_job_status,
    update_settings,
)
from pricing import PRINT_MODES
from queue_logic import (
    ALL_STATUSES,
    STATUS_ACCEPTED,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_REJECTED,
    VALID_ADMIN_TRANSITIONS,
)
from ui import (
    PALETTE,
    build_reason_banners_html,
    icon_svg,
    render_audit_timeline,
    render_empty_state,
    render_kpi_card,
    render_page_header,
    render_status_badge,
)
from views.admin_finance import render_admin_financial_section
from views.shared import (
    get_cached_public_metrics,
    is_admin_authenticated,
    logout_admin,
    navigate_to,
    render_access_denied,
)


def render_admin_dashboard_page(settings: dict[str, float]) -> None:
    """Admin Dashboard: protected operations console + financial analytics tabs."""
    if not is_admin_authenticated():
        render_access_denied()
        return

    head_col, r_col, out_col = st.columns([3.1, 0.85, 0.85], vertical_alignment="center")
    with head_col:
        render_page_header(
            title="Operations & Financial Console",
            subtitle="Manage incoming print jobs, enforce workflow transitions, and monitor shop revenue.",
            eyebrow="Admin Dashboard",
        )
    with r_col:
        if st.button("Refresh", width="stretch", key="admin_refresh_btn"):
            st.rerun()
    with out_col:
        if st.button("Log Out", width="stretch", key="admin_logout_btn"):
            logout_admin()
            navigate_to("Overview")

    if st.session_state.get("admin_flash"):
        st.success(st.session_state.pop("admin_flash"))

    recovery_pin_box = st.session_state.get("recovery_pin_box")
    if recovery_pin_box:
        st.markdown(
            f"""
            <div class="pf-pin-reveal">
                <div style="display:flex; align-items:center; gap:0.5rem; margin-bottom:0.25rem;">
                    <span style="color:{PALETTE['navy']};">{icon_svg("lock", size=18)}</span>
                    <strong style="font-size:0.95rem; color:{PALETTE['text']};">
                        Operator Recovery PIN for {html.escape(str(recovery_pin_box['ticket_id']))}
                    </strong>
                </div>
                <div class="pf-pin-digits">{html.escape(str(recovery_pin_box['pin']))}</div>
                <div style="font-size:0.83rem; color:{PALETTE['muted']};">
                    Share this 6-digit Pickup PIN with the verified student once. It is stored only as a cryptographic hash.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button("Done, hide it", key="ack_recovery_pin_btn", type="primary"):
            st.session_state.pop("recovery_pin_box", None)
            st.rerun()

    op_metrics = get_cached_public_metrics(str(resolve_db_path()))
    fin_summary = get_admin_financial_summary(is_admin_authenticated=True)

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    with m1:
        render_kpi_card("Total Jobs", op_metrics["total_jobs"], "", "layers", "navy")
    with m2:
        render_kpi_card("Pending Jobs", op_metrics["pending_jobs"], "Submitted & Accepted", "hourglass", "indigo")
    with m3:
        render_kpi_card("Currently Printing", op_metrics["printing_jobs"], "", "printer", "amber")
    with m4:
        render_kpi_card("Ready for Collection", op_metrics["ready_jobs"], "", "package-check", "green")
    with m5:
        render_kpi_card("Completed Jobs", op_metrics["completed_jobs"], "", "check-circle", "green")
    with m6:
        render_kpi_card("Total Revenue", f"₹{fin_summary['total_revenue']:.2f}", f"Today: ₹{fin_summary['today_revenue']:.2f}", "wallet", "navy")

    st.markdown("")
    tab_ops, tab_fin = st.tabs(["Queue & Job Operations", "Financial Analytics & Collection Reports"])

    with tab_ops:
        with st.container(border=True, key="card_admin_filters"):
            st.markdown(
                f'<div class="pf-card-title">'
                f'{icon_svg("search", size=17, color=PALETTE["navy"])}'
                f"<span>Filter & Search Requests</span></div>",
                unsafe_allow_html=True,
            )
            f1, f2, f3, f4 = st.columns([1.4, 1, 1, 1])
            with f1:
                search_query = st.text_input(
                    "Search Ticket ID or Roll No.",
                    placeholder="e.g., PF-2026 or CS2024",
                    key="admin_search",
                )
            with f2:
                status_filter = st.selectbox("Status", ["All", *ALL_STATUSES], key="admin_status_filter")
            with f3:
                mode_filter = st.selectbox("Print Type", ["All", *PRINT_MODES], key="admin_mode_filter")
            with f4:
                date_filter = st.selectbox(
                    "Date Range",
                    ["All Dates", "Today", "Last 7 Days", "Specific Date"],
                    key="admin_date_filter",
                )

            specific_date_str: str | None = None
            if date_filter == "Specific Date":
                picked_date = st.date_input("Select Date", value=datetime.now().date(), key="admin_specific_date")
                specific_date_str = picked_date.strftime("%Y-%m-%d")

        filtered_jobs = get_admin_financial_jobs(
            is_admin_authenticated=True,
            status_filter=status_filter,
            print_mode_filter=mode_filter,
            search_query=search_query,
        )

        today_str = datetime.now().strftime("%Y-%m-%d")
        week_ago_str = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        if date_filter == "Today":
            filtered_jobs = [j for j in filtered_jobs if str(j["created_at"]).startswith(today_str)]
        elif date_filter == "Last 7 Days":
            filtered_jobs = [j for j in filtered_jobs if str(j["created_at"])[:10] >= week_ago_str]
        elif date_filter == "Specific Date" and specific_date_str:
            filtered_jobs = [j for j in filtered_jobs if str(j["created_at"]).startswith(specific_date_str)]

        st.markdown(
            f'<div style="display:flex; align-items:center; justify-content:space-between; margin:0.4rem 0 0.5rem 0;">'
            f'<span style="font-size:1rem; font-weight:600; color:{PALETTE["text"]};">Print Requests ({len(filtered_jobs)})</span>'
            f"</div>",
            unsafe_allow_html=True,
        )

        if not filtered_jobs:
            render_empty_state(
                "No matching print requests",
                "Try clearing one of the status, print-type, or date filters above.",
                icon_name="inbox",
            )
        else:
            admin_df = pd.DataFrame(
                [
                    {
                        "Ticket ID": j["ticket_id"],
                        "Student": f"{j['student_name']} ({j['roll_number']})",
                        "Document": j["document_name"],
                        "Pages": f"{j['pages']} × {j['copies']} ({int(j['pages']) * int(j['copies'])})",
                        "Print Type": j["print_mode"],
                        "Cost": f"₹{float(j['estimated_cost']):.2f}",
                        "Status": j["status"],
                        "Submitted": j["created_at"],
                    }
                    for j in filtered_jobs
                ]
            )
            st.dataframe(admin_df, width="stretch", hide_index=True)

            st.markdown(
                f'<div style="font-size:1rem; font-weight:600; color:{PALETTE["text"]}; margin:0.9rem 0 0.45rem 0;">'
                "Job Workflow Actions"
                "</div>",
                unsafe_allow_html=True,
            )
            ticket_options = [
                f"{j['ticket_id']} — {j['student_name']} ({j['status']})" for j in filtered_jobs
            ]
            selected_label = st.selectbox("Select Ticket to Manage", ticket_options, key="admin_selected_job")
            selected_ticket_id = selected_label.split(" — ")[0]
            selected_job = get_job_by_ticket(selected_ticket_id)

            if selected_job is not None:
                curr_status = selected_job["status"]
                allowed_next = VALID_ADMIN_TRANSITIONS.get(curr_status, ())
                info_c, act_c = st.columns([1.45, 1], gap="medium")

                with info_c:
                    extra_notes = build_reason_banners_html(selected_job, include_override=True)
                    pin_state_label = (
                        "Hashed 6-digit PIN active"
                        if selected_job.get("has_pickup_pin")
                        else "Legacy Ticket (No Pickup PIN)"
                    )

                    st.markdown(
                        f"""
                        <div class="pf-card">
                            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                                <span class="pf-ticket-mono" style="font-size:1.05rem;">{html.escape(selected_job['ticket_id'])}</span>
                                {render_status_badge(curr_status)}
                            </div>
                            <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.55rem; margin-top:0.8rem; font-size:0.85rem;">
                                <div><span style="color:{PALETTE['muted']};">Student</span><br><strong>{html.escape(selected_job['student_name'])} ({html.escape(selected_job['roll_number'])})</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Department</span><br><strong>{html.escape(selected_job['department'])}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Document</span><br><strong>{html.escape(selected_job['document_name'])}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Demo Cost</span><br><strong>₹{float(selected_job['estimated_cost']):.2f}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Specs</span><br><strong>{selected_job['pages']} pg × {selected_job['copies']} · {html.escape(selected_job['print_mode'])}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Paper & Sides</span><br><strong>{html.escape(selected_job['paper_size'])} · {html.escape(selected_job['print_sides'])}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Pickup Security</span><br><strong>{html.escape(pin_state_label)}</strong></div>
                                <div><span style="color:{PALETTE['muted']};">Completed At</span><br><strong>{html.escape(str(selected_job.get('completed_at') or '—'))}</strong></div>
                            </div>
                            {extra_notes}
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                with act_c:
                    with st.container(border=True, key="card_admin_actions"):
                        st.markdown(
                            f'<div class="pf-card-title">'
                            f'{icon_svg("shield-check", size=17, color=PALETTE["navy"])}'
                            f"<span>Valid Next Actions</span></div>",
                            unsafe_allow_html=True,
                        )
                        admin_lock_status = get_ticket_lockout_status(selected_ticket_id)
                        if admin_lock_status.get("locked"):
                            st.warning(
                                f"Ticket PIN is locked for {admin_lock_status['remaining_minutes']} minute(s) "
                                f"(until {admin_lock_status['locked_until']})."
                            )
                            if st.button(
                                "Unlock ticket",
                                key=f"unlock_pin_{selected_ticket_id}",
                                type="secondary",
                                width="stretch",
                            ):
                                try:
                                    unlock_ticket_pin(
                                        selected_ticket_id,
                                        is_admin_authenticated=True,
                                        operator_name="Shop Operator",
                                    )
                                    st.session_state["admin_flash"] = (
                                        f"Unlocked Pickup PIN verification for {selected_ticket_id}."
                                    )
                                    st.rerun()
                                except (ValueError, PermissionError) as exc:
                                    st.error(str(exc))

                        if not allowed_next:
                            st.info(f"Job is {curr_status}. Finalized records cannot be reopened.")
                        elif curr_status == STATUS_READY:
                            if admin_lock_status.get("locked"):
                                st.error(
                                    f"Pickup PIN verification locked for {admin_lock_status['remaining_minutes']} minute(s) "
                                    f"due to 5 failed attempts (until {admin_lock_status['locked_until']}). "
                                    "Click 'Unlock ticket' above or use 'Lost PIN – ID Checked' after checking physical Student ID."
                                )
                            elif not selected_job.get("has_pickup_pin"):
                                st.warning(
                                    "This legacy ticket has no Pickup PIN. Issue a recovery PIN below or use "
                                    "'Lost PIN – ID Checked' after verifying the student's physical ID."
                                )
                            else:
                                with st.form(f"op_pin_complete_{selected_ticket_id}", border=False):
                                    st.caption("Enter the student's 6-digit Pickup PIN to complete collection.")
                                    op_pin_in = st.text_input(
                                        "Student 6-Digit Pickup PIN *",
                                        type="password",
                                        max_chars=6,
                                        placeholder="6-digit PIN",
                                        key=f"op_pin_val_{selected_ticket_id}",
                                    )
                                    op_pin_submit = st.form_submit_button(
                                        "Verify PIN & Complete Job",
                                        type="primary",
                                        width="stretch",
                                    )
                                if op_pin_submit:
                                    try:
                                        complete_job_with_pin(
                                            ticket_id=selected_ticket_id,
                                            pin=op_pin_in,
                                            is_admin_authenticated=True,
                                            operator_name="Shop Operator",
                                        )
                                        st.session_state["admin_flash"] = (
                                            f"Ticket {selected_ticket_id} verified with Pickup PIN and marked Completed."
                                        )
                                        st.rerun()
                                    except (ValueError, PermissionError) as exc:
                                        st.error(str(exc))

                            with st.popover("Lost PIN – ID Checked", width="stretch"):
                                st.warning(
                                    "WARNING: Exceptional override. Verify the student's physical college ID card "
                                    "before completing this job without a Pickup PIN. This action is permanently audited."
                                )
                                id_checked = st.checkbox(
                                    "I confirm I checked the student's physical ID card",
                                    key=f"override_chk_{selected_ticket_id}",
                                )
                                override_reason_in = st.text_input(
                                    "Override Reason *",
                                    max_chars=250,
                                    placeholder="e.g., Student forgot PIN; verified college ID #CS2024052",
                                    key=f"override_reason_{selected_ticket_id}",
                                )
                                if st.button(
                                    "Confirm Lost-PIN Override & Complete",
                                    key=f"confirm_override_{selected_ticket_id}",
                                    type="primary",
                                    width="stretch",
                                ):
                                    try:
                                        complete_job_lost_pin_override(
                                            ticket_id=selected_ticket_id,
                                            override_reason=override_reason_in,
                                            id_checked_confirmed=id_checked,
                                            is_admin_authenticated=True,
                                            operator_name="Shop Operator",
                                        )
                                        st.session_state["admin_flash"] = (
                                            f"Ticket {selected_ticket_id} completed via Lost PIN – ID Checked override."
                                        )
                                        st.rerun()
                                    except (ValueError, PermissionError) as exc:
                                        st.error(str(exc))
                        else:
                            action_labels = {
                                STATUS_ACCEPTED: "Accept",
                                STATUS_PRINTING: "Start Printing",
                                STATUS_READY: "Mark Ready",
                                STATUS_REJECTED: "Reject",
                            }
                            for next_status in allowed_next:
                                label = action_labels.get(next_status, next_status)
                                if next_status == STATUS_REJECTED:
                                    with st.popover(label, width="stretch"):
                                        st.caption(
                                            f"Rejecting {selected_ticket_id} cannot be undone. Enter a clear reason."
                                        )
                                        rejection_reason_in = st.text_input(
                                            "Reason for rejection *",
                                            max_chars=250,
                                            placeholder="e.g., Corrupted PDF or unsupported page layout",
                                            key=f"reject_reason_{selected_ticket_id}",
                                        )
                                        if st.button(
                                            f"Confirm {label}",
                                            key=f"confirm_{selected_ticket_id}_{next_status}",
                                            type="primary",
                                            width="stretch",
                                        ):
                                            try:
                                                update_job_status(
                                                    selected_ticket_id,
                                                    next_status,
                                                    actor="admin",
                                                    reason=rejection_reason_in,
                                                )
                                                st.session_state["admin_flash"] = (
                                                    f"Rejected {selected_ticket_id}. Reason recorded."
                                                )
                                                st.rerun()
                                            except ValueError as exc:
                                                st.error(str(exc))
                                else:
                                    if st.button(
                                        label,
                                        key=f"adm_{selected_ticket_id}_{next_status}",
                                        type="primary",
                                        width="stretch",
                                    ):
                                        try:
                                            update_job_status(selected_ticket_id, next_status, actor="admin")
                                            st.session_state["admin_flash"] = (
                                                f"Updated {selected_ticket_id} to {next_status}."
                                            )
                                            st.rerun()
                                        except ValueError as exc:
                                            st.error(str(exc))

                        if not selected_job.get("has_pickup_pin") and curr_status not in (
                            STATUS_COMPLETED,
                            STATUS_REJECTED,
                            STATUS_CANCELLED,
                        ):
                            with st.popover("Issue Legacy Recovery PIN", width="stretch"):
                                st.caption("For pre-upgrade tickets missing a Pickup PIN. Check student ID first.")
                                legacy_id_chk = st.checkbox(
                                    "Student physical ID verified",
                                    key=f"legacy_chk_{selected_ticket_id}",
                                )
                                if st.button(
                                    "Generate Recovery PIN",
                                    key=f"legacy_btn_{selected_ticket_id}",
                                    type="primary",
                                    width="stretch",
                                ):
                                    try:
                                        issued = issue_legacy_recovery_pin(
                                            ticket_id=selected_ticket_id,
                                            id_checked_confirmed=legacy_id_chk,
                                            is_admin_authenticated=True,
                                            operator_name="Shop Operator",
                                        )
                                        st.session_state["recovery_pin_box"] = {
                                            "ticket_id": selected_ticket_id,
                                            "pin": issued["one_time_pickup_pin"],
                                        }
                                        st.rerun()
                                    except (ValueError, PermissionError) as exc:
                                        st.error(str(exc))

                with st.expander(f"Operator Audit History — {selected_ticket_id}", expanded=True):
                    admin_events = get_job_events_for_admin(
                        selected_ticket_id, is_admin_authenticated=True
                    )
                    render_audit_timeline(admin_events, include_actor=True)

        with st.expander("Configure Demo Pricing & Printer Speed", expanded=False):
            with st.form("admin_settings_form"):
                sc1, sc2 = st.columns(2)
                with sc1:
                    bw_rate_in = st.number_input(
                        "Black & White Demo Rate (₹/page)",
                        min_value=0.5,
                        max_value=500.0,
                        value=float(settings["bw_rate"]),
                        step=0.5,
                    )
                    ppm_in = st.number_input(
                        "Demo Printer Speed (pages/minute)",
                        min_value=1.0,
                        max_value=500.0,
                        value=float(settings["pages_per_minute"]),
                        step=1.0,
                    )
                with sc2:
                    colour_rate_in = st.number_input(
                        "Colour Demo Rate (₹/page)",
                        min_value=0.5,
                        max_value=500.0,
                        value=float(settings["colour_rate"]),
                        step=0.5,
                    )
                    handling_in = st.number_input(
                        "Handling Allowance (minutes/job)",
                        min_value=0.0,
                        max_value=60.0,
                        value=float(settings["handling_minutes"]),
                        step=0.5,
                    )
                save_settings = st.form_submit_button("Save Settings", type="primary")

            if save_settings:
                try:
                    update_settings(
                        bw_rate=bw_rate_in,
                        colour_rate=colour_rate_in,
                        pages_per_minute=ppm_in,
                        handling_minutes=handling_in,
                    )
                    st.success("Demo pricing and printer speed settings updated.")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))

    with tab_fin:
        render_admin_financial_section()
