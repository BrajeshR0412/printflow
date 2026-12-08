"""Operator Sign-In and lockout recovery view for PrintFlow."""

from __future__ import annotations

import streamlit as st

from database import (
    attempt_operator_login,
    attempt_operator_recovery,
    get_operator_auth_status,
)
from ui import PALETTE, icon_svg, render_page_header
from views.shared import (
    get_configured_admin_password,
    get_configured_recovery_code,
    logout_admin,
    navigate_to,
)


def render_admin_login_page() -> None:
    """Admin Login: centered operator authentication card with lockout recovery."""
    render_page_header(
        title="Operator Sign In",
        subtitle="Sign in with your configured operator credentials to manage the print queue.",
        eyebrow="Administration",
    )

    configured_pw = get_configured_admin_password()
    _, center_col, _ = st.columns([1, 1.5, 1])

    with center_col:
        if not configured_pw:
            st.warning(
                "No admin password is configured. Credentials are never hardcoded in source code.\n\n"
                "Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and set `ADMIN_PASSWORD`, "
                "or set the `PRINTFLOW_ADMIN_PASSWORD` environment variable."
            )
            return

        if st.session_state.get("admin_authenticated"):
            st.success("Operator session is active.")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("Open Admin Dashboard", type="primary", width="stretch"):
                    navigate_to("Admin Dashboard")
            with c2:
                if st.button("Log Out", width="stretch"):
                    logout_admin()
                    st.rerun()
            return

        if st.session_state.get("recovery_flash"):
            st.success(st.session_state.pop("recovery_flash"))

        auth_status = get_operator_auth_status()
        if auth_status.get("locked"):
            st.error(
                f"Operator sign-in is temporarily locked for {auth_status['remaining_minutes']} minute(s) "
                f"due to 5 failed login attempts (until {auth_status['locked_until']})."
            )
            with st.container(border=True, key="card_admin_recovery"):
                st.markdown(
                    f'<div class="pf-card-title">'
                    f'{icon_svg("shield-check", size=17, color=PALETTE["navy"])}'
                    f"<span>Unlock with Operator Recovery Code</span></div>",
                    unsafe_allow_html=True,
                )
                with st.form("operator_recovery_form", border=False):
                    rec_code_in = st.text_input(
                        "Operator Recovery Code *",
                        type="password",
                        max_chars=128,
                        key="operator_recovery_code_input",
                    )
                    rec_submit = st.form_submit_button(
                        "Verify Recovery Code & Unlock",
                        type="primary",
                        width="stretch",
                    )
                if rec_submit:
                    rec_res = attempt_operator_recovery(
                        rec_code_in, get_configured_recovery_code()
                    )
                    if rec_res.get("recovered"):
                        st.session_state["recovery_flash"] = rec_res.get(
                            "message", "Operator login lockout cleared."
                        )
                        st.rerun()
                    else:
                        st.error(rec_res.get("error", "Invalid operator recovery code."))
            return

        with st.container(border=True, key="card_admin_login"):
            st.markdown(
                f'<div class="pf-card-title">'
                f'{icon_svg("lock", size=17, color=PALETTE["navy"])}'
                f"<span>Operator Credentials</span></div>",
                unsafe_allow_html=True,
            )
            with st.form("admin_login_form", border=False):
                entered_password = st.text_input("Operator Password", type="password", max_chars=128)
                submit_login = st.form_submit_button("Sign In to Dashboard", type="primary", width="stretch")

        if submit_login:
            login_res = attempt_operator_login(entered_password, configured_pw)
            if login_res.get("authenticated"):
                st.session_state["admin_authenticated"] = True
                navigate_to("Admin Dashboard")
            else:
                st.error(login_res.get("error", "Invalid operator password."))
