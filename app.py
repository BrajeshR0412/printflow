"""PrintFlow – Smart Campus Printing Queue & Job Booking System (Router & Entrypoint)."""

from __future__ import annotations

import streamlit as st

from database import init_db, resolve_db_path
from ui import load_styles
from views.admin import render_admin_dashboard_page
from views.admin_finance import render_admin_financial_analytics_page
from views.admin_login import render_admin_login_page
from views.analytics import render_analytics_page
from views.new_request import render_new_print_request_page
from views.overview import render_overview_page
from views.queue import render_live_queue_page
from views.shared import (
    ALL_PAGES,
    get_cached_settings,
    get_configured_admin_password,
    get_configured_recovery_code,
    is_admin_authenticated,
    render_sidebar,
)
from views.tracking import render_track_job_page

__all__ = [
    "ALL_PAGES",
    "get_configured_admin_password",
    "get_configured_recovery_code",
    "is_admin_authenticated",
    "main",
    "st",
]


def main() -> None:
    """Application entrypoint: configure page, load CSS, initialize DB, and route views."""
    st.set_page_config(
        page_title="PrintFlow — Smart Campus Printing",
        page_icon="PF",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    load_styles()
    init_db()
    settings = get_cached_settings(str(resolve_db_path()))

    # Apply ?page= URL query parameter only once per session so sidebar navigation is not overridden
    if not st.session_state.get("page_init"):
        requested_page = st.query_params.get("page")
        if isinstance(requested_page, str) and requested_page in ALL_PAGES:
            st.session_state["current_page"] = requested_page
        st.session_state["page_init"] = True

    page = render_sidebar(settings)
    if page == "Overview":
        render_overview_page(settings)
    elif page == "New Print Request":
        render_new_print_request_page(settings)
    elif page == "Track My Job":
        render_track_job_page(settings)
    elif page == "Live Queue":
        render_live_queue_page(settings)
    elif page == "Analytics":
        render_analytics_page()
    elif page == "Admin Login":
        render_admin_login_page()
    elif page == "Admin Dashboard":
        render_admin_dashboard_page(settings)
    elif page == "Admin Financial Analytics":
        render_admin_financial_analytics_page()


if __name__ == "__main__":
    main()
