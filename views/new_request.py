"""New Print Request booking page view for PrintFlow."""

from __future__ import annotations

import html
import sqlite3

import streamlit as st

from database import create_print_job, list_public_active_and_ready_jobs
from pdf_utils import MAX_UPLOAD_MB, count_pdf_pages
from pricing import MAX_PAGES_PER_JOB, PAPER_SIZES, PRINT_MODES, PRINT_SIDES, calculate_print_cost
from queue_logic import (
    build_active_queue,
    estimate_wait_from_active_queue,
    format_wait_time,
    get_queue_status_for_ticket,
)
from ui import PALETTE, icon_svg, render_page_header, render_status_badge
from views.shared import DEPARTMENTS, navigate_to

NEW_REQUEST_INPUT_KEYS = (
    "req_student_name",
    "req_roll_number",
    "req_department",
    "req_custom_department",
    "req_document_name",
    "req_pages",
    "req_copies",
    "req_print_mode",
    "req_paper_size",
    "req_print_sides",
    "req_upload_sig",
    "req_upload_info",
)


def render_new_print_request_page(settings: dict[str, float]) -> None:
    """New Print Request: two-column SaaS booking form with top PIN reveal and duplicate-submit guard."""
    render_page_header(
        title="New Print Request",
        subtitle="Configure your document settings and review the demo cost summary before confirming.",
        eyebrow="Job Booking",
    )

    if st.session_state.pop("pin_toast", False):
        st.toast("Ticket created - save your PIN")

    # Render Pickup PIN reveal at the TOP of the page above the form until acknowledged
    pin_reveal = st.session_state.get("pin_reveal")
    if pin_reveal:
        st.success(f"Print request submitted successfully! Ticket ID: {pin_reveal['ticket_id']}")
        st.markdown(
            f"""
            <div class="pf-pin-reveal">
                <div style="display:flex; align-items:center; gap:0.5rem; margin-bottom:0.25rem;">
                    <span style="color:{PALETTE['navy']};">{icon_svg("lock", size=18)}</span>
                    <strong style="font-size:0.96rem; color:{PALETTE['text']};">
                        One-Time 6-Digit Pickup PIN (Save This Now)
                    </strong>
                </div>
                <div class="pf-pin-digits">{html.escape(str(pin_reveal['pin']))}</div>
                <div style="font-size:0.83rem; color:{PALETTE['muted']}; margin-top:0.35rem;">
                    <strong>Shown only once:</strong> PrintFlow stores only a secure cryptographic hash of your PIN.
                    You will need this 6-digit PIN along with your Ticket ID to view private job details, cancel your request, or collect your prints.
                </div>
            </div>
            <div class="pf-card" style="border-color:#A7F3D0; background:#FAFFFC;">
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                    <div style="display:flex; align-items:center; gap:0.55rem;">
                        <span style="color:{PALETTE['green']};">{icon_svg("check-circle", size=20)}</span>
                        <span style="font-size:1.05rem; font-weight:700; color:{PALETTE['text']};">
                            Ticket Confirmed: <span class="pf-ticket-mono">{html.escape(str(pin_reveal['ticket_id']))}</span>
                        </span>
                    </div>
                    {render_status_badge(str(pin_reveal['status']))}
                </div>
                <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(170px, 1fr)); gap:0.75rem; margin-top:0.85rem; font-size:0.86rem;">
                    <div><span style="color:{PALETTE['muted']};">Document</span><br><strong>{html.escape(str(pin_reveal['document_name']))}</strong></div>
                    <div><span style="color:{PALETTE['muted']};">Queue Position</span><br><strong>#{pin_reveal['queue_position']} ({pin_reveal['jobs_ahead']} ahead)</strong></div>
                    <div><span style="color:{PALETTE['muted']};">Est. Wait Time</span><br><strong>{html.escape(str(pin_reveal['wait_text']))} (approx.)</strong></div>
                    <div><span style="color:{PALETTE['muted']};">Final Estimated Cost (Demo)</span><br><strong>₹{float(pin_reveal['estimated_cost']):.2f}</strong></div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        ack_c1, ack_c2 = st.columns([1.2, 1])
        with ack_c1:
            if st.button("I have saved my PIN", type="primary", width="stretch", key="ack_pin_saved_btn"):
                st.session_state.pop("pin_reveal", None)
                st.rerun()
        with ack_c2:
            if st.button("Track This Ticket", width="stretch", key="new_req_track_btn"):
                navigate_to("Track My Job")
        st.markdown("")
    elif st.session_state.get("last_created_ticket"):
        if st.button("Track This Ticket", key="new_req_track_btn"):
            navigate_to("Track My Job")

    is_submitted = bool(st.session_state.get("request_submitted"))

    left_col, right_col = st.columns([1.35, 1], gap="large")

    with left_col:
        with st.container(border=True, key="card_student_info"):
            st.markdown(
                f'<div class="pf-card-title">'
                f'{icon_svg("user", size=17, color=PALETTE["navy"])}'
                f"<span>Student Information</span></div>",
                unsafe_allow_html=True,
            )
            student_name = st.text_input(
                "Student Name *",
                max_chars=80,
                placeholder="e.g., Aarav Sharma",
                key="req_student_name",
            )
            s_c1, s_c2 = st.columns(2)
            with s_c1:
                roll_number = st.text_input(
                    "Roll Number *",
                    max_chars=20,
                    placeholder="e.g., CS2024001",
                    help="3–20 characters using letters, numbers, '-' or '_'.",
                    key="req_roll_number",
                )
            with s_c2:
                department = st.selectbox("Department *", DEPARTMENTS, key="req_department")
            if department == "Other":
                final_department = st.text_input(
                    "Specify Department *",
                    max_chars=50,
                    placeholder="e.g., Biotechnology",
                    key="req_custom_department",
                )
            else:
                final_department = department

        with st.container(border=True, key="card_print_config"):
            st.markdown(
                f'<div class="pf-card-title">'
                f'{icon_svg("printer", size=17, color=PALETTE["navy"])}'
                f"<span>Printing Configuration</span></div>",
                unsafe_allow_html=True,
            )
            st.session_state.setdefault("req_pages", 10)
            upload_ver = int(st.session_state.get("req_upload_ver", 0))
            with st.expander("Upload document to auto-fill name and pages (optional)", expanded=False):
                uploaded_file = st.file_uploader(
                    f"Upload PDF (max {MAX_UPLOAD_MB} MB)",
                    type=["pdf"],
                    key=f"req_pdf_uploader_{upload_ver}",
                    disabled=is_submitted,
                )
                if uploaded_file is not None:
                    file_sig = f"{uploaded_file.name}:{uploaded_file.size}"
                    if st.session_state.get("req_upload_sig") != file_sig:
                        try:
                            found_pages = count_pdf_pages(uploaded_file.getvalue())
                            st.session_state["req_pages"] = min(found_pages, MAX_PAGES_PER_JOB)
                            st.session_state["req_document_name"] = uploaded_file.name[:120]
                            st.session_state["req_upload_sig"] = file_sig
                            if found_pages > MAX_PAGES_PER_JOB:
                                st.session_state["req_upload_info"] = (
                                    "warning",
                                    f"Detected {found_pages} pages; capped at {MAX_PAGES_PER_JOB}. "
                                    "Please split large documents into separate print requests.",
                                )
                            else:
                                st.session_state["req_upload_info"] = (
                                    "success",
                                    f"Detected {found_pages} page(s) from '{uploaded_file.name[:80]}'.",
                                )
                        except ValueError as exc:
                            st.session_state["req_upload_sig"] = file_sig
                            st.session_state["req_upload_info"] = ("error", str(exc))

                    upload_info = st.session_state.get("req_upload_info")
                    if upload_info:
                        info_kind, info_msg = upload_info
                        if info_kind == "success":
                            st.success(info_msg)
                        elif info_kind == "warning":
                            st.warning(info_msg)
                        elif info_kind == "error":
                            st.error(info_msg)
                else:
                    st.session_state.pop("req_upload_sig", None)
                    st.session_state.pop("req_upload_info", None)

            document_name = st.text_input(
                "Document Name *",
                max_chars=120,
                placeholder="e.g., DBMS_Lab_Report_Final.pdf",
                key="req_document_name",
            )
            n_c1, n_c2 = st.columns(2)
            with n_c1:
                pages = int(
                    st.number_input(
                        "Number of Pages *",
                        min_value=1,
                        max_value=MAX_PAGES_PER_JOB,
                        step=1,
                        key="req_pages",
                    )
                )
            with n_c2:
                copies = int(
                    st.number_input(
                        "Number of Copies *",
                        min_value=1,
                        max_value=500,
                        value=1,
                        step=1,
                        key="req_copies",
                    )
                )

            p_c1, p_c2, p_c3 = st.columns(3)
            with p_c1:
                print_mode = st.selectbox("Print Type *", PRINT_MODES, key="req_print_mode")
            with p_c2:
                paper_size = st.selectbox("Paper Size *", PAPER_SIZES, key="req_paper_size")
            with p_c3:
                print_sides = st.selectbox("Printing Side *", PRINT_SIDES, key="req_print_sides")

    pricing_preview = calculate_print_cost(
        pages=pages,
        copies=copies,
        print_mode=print_mode,
        paper_size=paper_size,
        print_sides=print_sides,
        bw_rate=settings["bw_rate"],
        colour_rate=settings["colour_rate"],
    )
    active_jobs_preview = list_public_active_and_ready_jobs()
    approx_wait = estimate_wait_from_active_queue(
        build_active_queue(
            active_jobs_preview,
            pages_per_minute=settings["pages_per_minute"],
            handling_minutes=settings["handling_minutes"],
        )
    )

    with right_col:
        size_note = "1× base" if paper_size == "A4" else "2× base"
        discount_display = (
            f"-₹{pricing_preview['discount_amount']:.2f} (10%)"
            if pricing_preview["discount_amount"] > 0
            else "₹0.00"
        )
        st.markdown(
            f"""
            <div class="pf-summary-card">
                <div class="pf-card-title" style="margin-bottom:0.6rem;">
                    {icon_svg("wallet", size=17, color=PALETTE["navy"])}
                    <span>Order Summary</span>
                    <span style="margin-left:auto; font-size:0.72rem; font-weight:600; color:{PALETTE['indigo']};
                          background:#EEF2FF; padding:0.18rem 0.55rem; border-radius:999px;">Demo Rates</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Number of Pages</span>
                    <span class="pf-summary-val">{pages}</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Number of Copies</span>
                    <span class="pf-summary-val">{copies}</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Total Pages</span>
                    <span class="pf-summary-val">{pricing_preview['total_pages']} pages</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Print Type</span>
                    <span class="pf-summary-val">{html.escape(print_mode)} (₹{pricing_preview['rate_per_page']:.2f}/pg)</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Paper Size</span>
                    <span class="pf-summary-val">{html.escape(paper_size)} ({size_note})</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Printing Side</span>
                    <span class="pf-summary-val">{html.escape(print_sides)}</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Base Cost</span>
                    <span class="pf-summary-val">₹{pricing_preview['base_cost']:.2f}</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Double-Sided Discount</span>
                    <span class="pf-summary-val" style="color:{PALETTE['green']};">{discount_display}</span>
                </div>
                <div class="pf-summary-row">
                    <span class="pf-summary-key">Estimated Waiting Time</span>
                    <span class="pf-summary-val">{html.escape(format_wait_time(approx_wait))} (approx.)</span>
                </div>
                <div class="pf-total-banner">
                    <div>
                        <div style="font-size:0.78rem; font-weight:600; color:{PALETTE['muted']}; text-transform:uppercase;">
                            Final Estimated Cost
                        </div>
                        <div style="font-size:0.75rem; color:{PALETTE['muted']};">Demo calculation only</div>
                    </div>
                    <div class="pf-total-amount">₹{pricing_preview['estimated_cost']:.2f}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        confirm_clicked = st.button(
            "Confirm Print Request",
            type="primary",
            width="stretch",
            key="confirm_print_btn",
            disabled=is_submitted,
        )
        if is_submitted:
            if st.button("New Request", width="stretch", key="new_request_reset_btn"):
                st.session_state["request_submitted"] = False
                for input_key in NEW_REQUEST_INPUT_KEYS:
                    st.session_state.pop(input_key, None)
                st.session_state["req_upload_ver"] = int(st.session_state.get("req_upload_ver", 0)) + 1
                st.rerun()
        st.caption(
            "Submitting generates a unique Ticket ID and a one-time 6-digit Pickup PIN for secure tracking and collection."
        )

    if confirm_clicked and not is_submitted:
        try:
            with st.spinner("Creating your queue ticket and secure Pickup PIN..."):
                created = create_print_job(
                    student_name=student_name,
                    roll_number=roll_number,
                    department=final_department,
                    document_name=document_name,
                    pages=pages,
                    copies=copies,
                    print_mode=print_mode,
                    paper_size=paper_size,
                    print_sides=print_sides,
                )
            st.session_state["request_submitted"] = True
            st.session_state["pin_toast"] = True
            st.session_state["last_created_ticket"] = created["ticket_id"]
            st.session_state["track_prefill_ticket"] = created["ticket_id"]

            updated_jobs = list_public_active_and_ready_jobs()
            q_info = get_queue_status_for_ticket(
                updated_jobs,
                created["ticket_id"],
                pages_per_minute=settings["pages_per_minute"],
                handling_minutes=settings["handling_minutes"],
            )
            st.session_state["pin_reveal"] = {
                "ticket_id": created["ticket_id"],
                "pin": created.get("one_time_pickup_pin", ""),
                "document_name": created["document_name"],
                "status": created["status"],
                "queue_position": q_info["queue_position"],
                "jobs_ahead": q_info["jobs_ahead"],
                "wait_text": format_wait_time(q_info["estimated_wait_minutes"]),
                "estimated_cost": float(created["estimated_cost"]),
            }
            st.rerun()
        except ValueError as exc:
            st.error(f"Validation Error: {exc}")
        except sqlite3.Error:
            st.error("A database error occurred while saving your request. Please try again.")
