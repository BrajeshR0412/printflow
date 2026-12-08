"""Shared navigation, session state, read-only caching, and operator auth helpers."""

from __future__ import annotations

import html
import os
from typing import Any

import streamlit as st

from database import (
    get_public_dashboard_metrics,
    get_settings,
    get_student_analytics_data,
    register_cache_invalidator,
)
from ui import PALETTE, icon_svg, inject_sidebar_nav_icons, render_page_header

PRIMARY_NAV = [
    ("Overview", "nav_overview", "layout-dashboard"),
    ("New Print Request", "nav_new_request", "plus-circle"),
    ("Track My Job", "nav_track_job", "search"),
    ("Live Queue", "nav_live_queue", "list-ordered"),
    ("Analytics", "nav_analytics", "bar-chart-3"),
]

ADMIN_NAV = [
    ("Admin Login", "nav_admin_login", "lock"),
    ("Admin Dashboard", "nav_admin_dashboard", "shield-check"),
    ("Admin Financial Analytics", "nav_admin_analytics", "wallet"),
]

ADMIN_PROTECTED_PAGES = {"Admin Dashboard", "Admin Financial Analytics"}
ALL_PAGES = [item[0] for item in PRIMARY_NAV] + [item[0] for item in ADMIN_NAV]

DEPARTMENTS = [
    "Computer Science",
    "Information Technology",
    "Electronics",
    "Electrical",
    "Mechanical",
    "Civil",
    "MBA",
    "Science & Humanities",
    "Other",
]


@st.cache_data(ttl=60, show_spinner=False)
def get_cached_settings(db_key: str) -> dict[str, float]:
    """Cache read-only demo pricing and printer speed settings per database path."""
    return get_settings(db_key)


@st.cache_data(ttl=15, show_spinner=False)
def get_cached_public_metrics(db_key: str) -> dict[str, Any]:
    """Cache aggregate public operational metrics per database path."""
    return get_public_dashboard_metrics(db_key)


@st.cache_data(ttl=30, show_spinner=False)
def get_cached_student_analytics(db_key: str) -> dict[str, Any]:
    """Cache SQL-aggregated non-financial student analytics per database path."""
    return get_student_analytics_data(db_key)


def clear_read_caches() -> None:
    """Clear read-only UI data caches after database writes."""
    get_cached_settings.clear()
    get_cached_public_metrics.clear()
    get_cached_student_analytics.clear()


register_cache_invalidator(clear_read_caches)


def clear_verified_ticket_state() -> None:
    """Remove private verified ticket access from session state."""
    st.session_state.pop("verified_ticket_id", None)
    st.session_state.pop("verified_at", None)


def logout_admin() -> None:
    """Clear operator authentication and transient recovery/private session state."""
    st.session_state["admin_authenticated"] = False
    st.session_state.pop("recovery_pin_box", None)
    st.session_state.pop("admin_flash", None)
    clear_verified_ticket_state()


def navigate_to(page_name: str) -> None:
    """Switch the active page, sync URL query param, clear verified ticket state, and rerun."""
    if page_name in ALL_PAGES:
        if page_name != st.session_state.get("current_page"):
            clear_verified_ticket_state()
        st.session_state["current_page"] = page_name
        st.query_params["page"] = page_name
        st.rerun()


def get_configured_admin_password() -> str | None:
    """Read operator password from Streamlit secrets or environment variable (never hardcoded)."""
    try:
        secret_pw = st.secrets.get("ADMIN_PASSWORD")
        if secret_pw:
            return str(secret_pw)
    except Exception:
        pass

    env_pw = os.environ.get("PRINTFLOW_ADMIN_PASSWORD")
    if env_pw:
        return str(env_pw)
    return None


def get_configured_recovery_code() -> str | None:
    """Read operator lockout recovery code from Streamlit secrets or environment variable."""
    try:
        secret_code = st.secrets.get("ADMIN_RECOVERY_CODE")
        if secret_code:
            return str(secret_code)
    except Exception:
        pass

    env_code = os.environ.get("PRINTFLOW_ADMIN_RECOVERY_CODE")
    if env_code:
        return str(env_code)
    return None


def is_admin_authenticated() -> bool:
    """Server-side check verifying active operator session and configured credential."""
    return bool(
        st.session_state.get("admin_authenticated") is True
        and get_configured_admin_password() is not None
    )


def render_access_denied() -> None:
    """Render standard unauthorized access block without loading any financial data."""
    render_page_header(
        title="Restricted Area",
        subtitle="Shopkeeper authentication is required to view financial metrics and operational controls.",
        eyebrow="Access Control",
    )
    st.error("Access Denied – This information is restricted to authorized shop administrators.")
    if st.button("Go to Admin Login", type="primary", key="admin_gate_login_btn"):
        navigate_to("Admin Login")


def render_sidebar(settings: dict[str, float]) -> str:
    """Render collapsible SaaS sidebar with PrintFlow brand, Lucide nav, profile, and system status."""
    if "current_page" not in st.session_state or st.session_state["current_page"] not in ALL_PAGES:
        st.session_state["current_page"] = "Overview"

    current_page = st.session_state["current_page"]
    is_admin = is_admin_authenticated()

    nav_icon_map = {key: icon for _, key, icon in PRIMARY_NAV + ADMIN_NAV}
    active_key = next((key for name, key, _ in PRIMARY_NAV + ADMIN_NAV if name == current_page), "nav_overview")
    inject_sidebar_nav_icons(nav_icon_map, active_key)

    with st.sidebar:
        st.markdown(
            f"""
            <div class="pf-brand">
                <div class="pf-brand-mark">{icon_svg("printer", size=20, color="#FFFFFF")}</div>
                <div>
                    <div class="pf-brand-title">PrintFlow</div>
                    <div class="pf-brand-sub">Smart Campus Printing</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown('<div class="pf-nav-section">Workspace</div>', unsafe_allow_html=True)
        for page_name, btn_key, _ in PRIMARY_NAV:
            btn_type = "primary" if current_page == page_name else "secondary"
            if st.button(page_name, key=btn_key, type=btn_type, width="stretch"):
                navigate_to(page_name)

        st.markdown('<div class="pf-sidebar-footer"></div>', unsafe_allow_html=True)
        st.markdown('<div class="pf-nav-section">Operations</div>', unsafe_allow_html=True)

        if not is_admin:
            if st.button(
                "Admin Login",
                key="nav_admin_login",
                type="primary" if current_page == "Admin Login" else "secondary",
                width="stretch",
            ):
                navigate_to("Admin Login")

        if st.button(
            "Admin Dashboard",
            key="nav_admin_dashboard",
            type="primary" if current_page == "Admin Dashboard" else "secondary",
            width="stretch",
        ):
            navigate_to("Admin Dashboard")

        if is_admin:
            if st.button(
                "Admin Financial Analytics",
                key="nav_admin_analytics",
                type="primary" if current_page == "Admin Financial Analytics" else "secondary",
                width="stretch",
            ):
                navigate_to("Admin Financial Analytics")

        role_title = "Print Shop Operator" if is_admin else "Campus Student"
        role_sub = "Authenticated session" if is_admin else "Self-service portal"
        st.markdown(
            f"""
            <div class="pf-profile-card">
                <div class="pf-avatar">{icon_svg("user", size=16, color=PALETTE["navy"])}</div>
                <div style="min-width:0;">
                    <div style="font-size:0.82rem; font-weight:600; color:{PALETTE['text']}; line-height:1.2;">
                        {html.escape(role_title)}
                    </div>
                    <div style="font-size:0.73rem; color:{PALETTE['muted']};">
                        {html.escape(role_sub)}
                    </div>
                </div>
            </div>
            <div class="pf-status-pill">
                <span><span class="pf-pulse-dot"></span>System Online</span>
                <span style="color:{PALETTE['muted']}; font-weight:500;">{settings['pages_per_minute']:.0f} pg/min</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if is_admin:
            st.markdown("")
            if st.button("Log Out", key="sidebar_logout", width="stretch"):
                logout_admin()
                navigate_to("Overview")

    return st.session_state["current_page"]
