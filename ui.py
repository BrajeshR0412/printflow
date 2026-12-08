"""Reusable SaaS UI components, Lucide SVG icons, and Plotly theme helpers for PrintFlow."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import streamlit as st

from queue_logic import (
    PROGRESS_FLOW,
    STATUS_ACCEPTED,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
)

PALETTE = {
    "navy": "#243B8A",
    "indigo": "#4563D9",
    "bg": "#F7F8FC",
    "card": "#FFFFFF",
    "green": "#15803D",
    "amber": "#8A6000",
    "red": "#B91C1C",
    "text": "#17233B",
    "muted": "#526075",
    "border": "#E8ECF4",
}

STATUS_BADGE_MAP: dict[str, tuple[str, str, str]] = {
    STATUS_SUBMITTED: ("#243B8A", "#EEF2FF", "#4563D9"),
    STATUS_ACCEPTED: ("#3350C4", "#F0F4FF", "#4563D9"),
    STATUS_PRINTING: ("#8A6000", "#FEF7E0", "#B77900"),
    STATUS_READY: ("#15803D", "#E9FBF2", "#16A36A"),
    STATUS_COMPLETED: ("#166534", "#DCFCE7", "#16A36A"),
    STATUS_REJECTED: ("#B91C1C", "#FDECEC", "#DC5050"),
    STATUS_CANCELLED: ("#475569", "#F1F5F9", "#526075"),
}

_LUCIDE_PATHS: dict[str, str] = {
    "printer": (
        '<polyline points="6 9 6 2 18 2 18 9"/>'
        '<path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/>'
        '<rect x="6" y="14" width="12" height="8"/>'
    ),
    "layout-dashboard": (
        '<rect x="3" y="3" width="7" height="9" rx="1"/>'
        '<rect x="14" y="3" width="7" height="5" rx="1"/>'
        '<rect x="14" y="12" width="7" height="9" rx="1"/>'
        '<rect x="3" y="16" width="7" height="5" rx="1"/>'
    ),
    "plus-circle": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="M8 12h8"/>'
        '<path d="M12 8v8"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="8"/>'
        '<path d="m21 21-4.3-4.3"/>'
    ),
    "list-ordered": (
        '<line x1="10" x2="21" y1="6" y2="6"/>'
        '<line x1="10" x2="21" y1="12" y2="12"/>'
        '<line x1="10" x2="21" y1="18" y2="18"/>'
        '<path d="M4 6h1v4"/>'
        '<path d="M4 10h2"/>'
        '<path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>'
    ),
    "bar-chart-3": (
        '<path d="M3 3v18h18"/>'
        '<path d="M18 17V9"/>'
        '<path d="M13 17V5"/>'
        '<path d="M8 17v-3"/>'
    ),
    "shield-check": (
        '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>'
        '<path d="m9 12 2 2 4-4"/>'
    ),
    "lock": (
        '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/>'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
    ),
    "layers": (
        '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
        '<path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/>'
        '<path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>'
    ),
    "activity": '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
    "clock": (
        '<circle cx="12" cy="12" r="10"/>'
        '<polyline points="12 6 12 12 16 14"/>'
    ),
    "check-circle": (
        '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/>'
        '<polyline points="22 4 12 14.01 9 11.01"/>'
    ),
    "hourglass": (
        '<path d="M5 22h14"/>'
        '<path d="M5 2h14"/>'
        '<path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/>'
        '<path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/>'
    ),
    "file-text": (
        '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
        '<path d="M10 9H8"/>'
        '<path d="M16 13H8"/>'
        '<path d="M16 17H8"/>'
    ),
    "package-check": (
        '<path d="m16 16 2 2 4-4"/>'
        '<path d="M21 10V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l2-1.14"/>'
        '<path d="m7.5 4.27 9 5.15"/>'
        '<polyline points="3.29 7 12 12 20.71 7"/>'
        '<line x1="12" x2="12" y1="22" y2="12"/>'
    ),
    "wallet": (
        '<path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1"/>'
        '<path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/>'
    ),
    "user": (
        '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/>'
        '<circle cx="12" cy="7" r="4"/>'
    ),
    "info": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="M12 16v-4"/>'
        '<path d="M12 8h.01"/>'
    ),
    "inbox": (
        '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/>'
        '<path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>'
    ),
    "check": '<polyline points="20 6 9 17 4 12"/>',
}


def icon_svg(name: str, size: int = 18, color: str = "currentColor") -> str:
    """Return an inline Lucide-style SVG icon string."""
    paths = _LUCIDE_PATHS.get(name, _LUCIDE_PATHS["info"])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.85" '
        f'stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;">'
        f"{paths}</svg>"
    )


def load_styles() -> None:
    """Load centralized SaaS design-system stylesheet from styles.css."""
    css_path = Path(__file__).resolve().parent / "styles.css"
    css_text = css_path.read_text(encoding="utf-8")
    st.markdown(f"<style>{css_text}</style>", unsafe_allow_html=True)


def inject_sidebar_nav_icons(nav_icon_map: dict[str, str], active_key: str) -> None:
    """Attach crisp inline Lucide SVG icons to keyed sidebar navigation buttons."""
    from urllib.parse import quote

    rules: list[str] = []
    for btn_key, icon_name in nav_icon_map.items():
        color = PALETTE["navy"] if btn_key == active_key else PALETTE["muted"]
        svg = icon_svg(icon_name, size=16, color=color)
        encoded = quote(svg, safe="")
        rules.append(
            f'.st-key-{btn_key} button::before {{'
            f'content: ""; display: inline-block; width: 16px; height: 16px; '
            f'margin-right: 0.55rem; flex-shrink: 0; '
            f'background-image: url("data:image/svg+xml,{encoded}"); '
            f'background-size: 16px 16px; background-repeat: no-repeat; background-position: center;'
            f'}}'
        )
    st.markdown(f"<style>{''.join(rules)}</style>", unsafe_allow_html=True)


def render_page_header(title: str, subtitle: str, eyebrow: str | None = None) -> None:
    """Render a crisp SaaS page header."""
    eyebrow_html = (
        f'<div class="pf-eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else ""
    )
    st.markdown(
        f"""
        <div class="pf-header">
            {eyebrow_html}
            <h1 class="pf-title">{html.escape(title)}</h1>
            <p class="pf-subtitle">{html.escape(subtitle)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_card(
    label: str,
    value: str | int,
    subtitle: str = "",
    icon_name: str = "layers",
    tone: str = "navy",
) -> None:
    """Render a Linear/Stripe-inspired statistic card with a Lucide icon."""
    safe_label = html.escape(str(label))
    safe_value = html.escape(str(value))
    safe_sub = html.escape(str(subtitle))
    sub_html = f'<div class="pf-kpi-sub">{safe_sub}</div>' if subtitle else ""
    st.markdown(
        f"""
        <div class="pf-kpi">
            <div class="pf-kpi-top">
                <span class="pf-kpi-label">{safe_label}</span>
                <span class="pf-kpi-icon pf-tone-{html.escape(tone)}">{icon_svg(icon_name, size=17)}</span>
            </div>
            <div class="pf-kpi-value">{safe_value}</div>
            {sub_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_status_badge(status: str) -> str:
    """Return a styled pill badge HTML snippet with consistent status colours."""
    fg, bg, dot = STATUS_BADGE_MAP.get(status, ("#475569", "#F1F5F9", "#718096"))
    safe_status = html.escape(status)
    return (
        f'<span class="pf-badge" style="color:{fg}; background:{bg};">'
        f'<span class="pf-badge-dot" style="background:{dot};"></span>'
        f"{safe_status}</span>"
    )


def build_reason_banners_html(job: dict[str, Any], include_override: bool = False) -> str:
    """Build escaped HTML banners for cancellation, rejection, or lost-PIN override reasons."""
    banner_html = ""
    if job.get("cancellation_reason"):
        note_txt = f" — {job['cancellation_note']}" if job.get("cancellation_note") else ""
        banner_html += (
            '<div style="margin-top:0.65rem; padding:0.55rem 0.8rem; border-radius:8px; background:#FEF2F2; '
            'color:#991B1B; font-size:0.84rem;"><strong>Cancellation Reason:</strong> '
            f'{html.escape(str(job["cancellation_reason"]))}{html.escape(note_txt)}</div>'
        )
    if job.get("rejection_reason"):
        banner_html += (
            '<div style="margin-top:0.65rem; padding:0.55rem 0.8rem; border-radius:8px; background:#FEF2F2; '
            'color:#991B1B; font-size:0.84rem;"><strong>Rejection Reason:</strong> '
            f'{html.escape(str(job["rejection_reason"]))}</div>'
        )
    if include_override and job.get("override_reason"):
        banner_html += (
            '<div style="margin-top:0.65rem; padding:0.5rem 0.75rem; border-radius:8px; '
            'background:#FEF7E0; color:#8A6000; font-size:0.83rem;">'
            f'<strong>Lost PIN Override Reason:</strong> {html.escape(str(job["override_reason"]))}</div>'
        )
    return banner_html


def render_notice(message: str, icon_name: str = "info") -> None:
    """Render a subtle bordered notice banner."""
    st.markdown(
        f"""
        <div class="pf-notice">
            <span style="color:{PALETTE['indigo']}; margin-top:1px;">{icon_svg(icon_name, size=17)}</span>
            <div>{html.escape(message)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_empty_state(title: str, description: str, icon_name: str = "inbox") -> None:
    """Render an attractive minimal empty state card."""
    st.markdown(
        f"""
        <div class="pf-empty">
            <div class="pf-empty-icon">{icon_svg(icon_name, size=20)}</div>
            <div style="font-weight:600; color:{PALETTE['text']}; font-size:0.95rem; margin-bottom:0.25rem;">
                {html.escape(title)}
            </div>
            <div style="font-size:0.85rem; color:{PALETTE['muted']};">
                {html.escape(description)}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def build_progress_timeline_html(status: str) -> str:
    """Return HTML markup for the 5-stage visual order-tracking progress timeline."""
    if status in (STATUS_REJECTED, STATUS_CANCELLED):
        fg, bg, _ = STATUS_BADGE_MAP[status]
        return (
            f'<div style="margin-top:0.85rem; padding:0.7rem 0.95rem; border-radius:9px; '
            f'background:{bg}; color:{fg}; font-size:0.85rem; font-weight:600;">'
            f"Order {html.escape(status)} — This request is no longer active in the printing pipeline."
            f"</div>"
        )

    current_idx = PROGRESS_FLOW.index(status) if status in PROGRESS_FLOW else 0
    nodes: list[str] = []
    for idx, step in enumerate(PROGRESS_FLOW):
        if idx < current_idx or (status == STATUS_COMPLETED and idx == current_idx):
            cls = "pf-tl-step pf-tl-done"
            inner = icon_svg("check", size=15)
        elif idx == current_idx:
            cls = "pf-tl-step pf-tl-active"
            inner = str(idx + 1)
        else:
            cls = "pf-tl-step pf-tl-upcoming"
            inner = str(idx + 1)

        nodes.append(
            f'<div class="{cls}">'
            f'<div class="pf-tl-node">{inner}</div>'
            f'<div class="pf-tl-label">{html.escape(step)}</div>'
            f"</div>"
        )

    return f'<div class="pf-timeline">{"".join(nodes)}</div>'


def render_progress_timeline(status: str) -> None:
    """Render the 5-stage visual order-tracking progress timeline."""
    st.markdown(build_progress_timeline_html(status), unsafe_allow_html=True)


def render_audit_timeline(events: list[dict[str, Any]], include_actor: bool = False) -> None:
    """Render a clean vertical audit history timeline for student or operator views."""
    if not events:
        render_empty_state(
            "No history events recorded",
            "Events will appear here as this request progresses.",
            icon_name="clock",
        )
        return

    items_html: list[str] = []
    for ev in events:
        ev_type = str(ev.get("event_type", ""))
        item_cls = "pf-audit-item"
        if ev_type in ("LOST_PIN_OVERRIDE", "PIN_VERIFICATION_FAILED"):
            item_cls += " pf-audit-item-warn"
        elif ev_type in ("PIN_LOCKOUT", "JOB_REJECTED", "JOB_CANCELLED"):
            item_cls += " pf-audit-item-danger"

        old_s = ev.get("old_status")
        new_s = ev.get("new_status")
        transition_html = ""
        if old_s and new_s and old_s != new_s:
            transition_html = (
                f'<span style="color:{PALETTE["muted"]}; font-size:0.78rem;">'
                f'{html.escape(str(old_s))} &rarr; <strong style="color:{PALETTE["text"]};">{html.escape(str(new_s))}</strong>'
                f"</span>"
            )
        elif new_s:
            transition_html = (
                f'<span style="color:{PALETTE["muted"]}; font-size:0.78rem;">'
                f'Status: <strong style="color:{PALETTE["text"]};">{html.escape(str(new_s))}</strong>'
                f"</span>"
            )

        actor_html = ""
        if include_actor and ev.get("performed_by"):
            actor_html = (
                f'<span style="font-size:0.76rem; color:{PALETTE["indigo"]}; font-weight:600;">'
                f'By: {html.escape(str(ev["performed_by"]))}</span>'
            )

        items_html.append(
            f"""
            <div class="{item_cls}">
                <div class="pf-audit-meta">
                    <span style="font-weight:600; color:{PALETTE['text']}; font-size:0.82rem;">
                        {html.escape(ev_type.replace('_', ' ').title())}
                    </span>
                    <span style="font-size:0.76rem; color:{PALETTE['muted']}; font-variant-numeric:tabular-nums;">
                        {html.escape(str(ev.get('created_at', '')))}
                    </span>
                </div>
                <div style="color:{PALETTE['text']}; margin-bottom:0.25rem;">
                    {html.escape(str(ev.get('description', '')))}
                </div>
                <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:0.4rem;">
                    {transition_html}
                    {actor_html}
                </div>
            </div>
            """
        )

    st.markdown(f'<div class="pf-audit-list">{"".join(items_html)}</div>', unsafe_allow_html=True)


def apply_plotly_theme(fig: go.Figure, title: str, height: int = 340) -> go.Figure:
    """Apply uniform SaaS light styling, Inter typography, and clean gridlines to Plotly charts."""
    fig.update_layout(
        title=dict(
            text=title,
            font=dict(family="Inter, sans-serif", size=15, color=PALETTE["text"]),
            x=0.0,
            xanchor="left",
        ),
        height=height,
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font=dict(family="Inter, sans-serif", size=12, color=PALETTE["muted"]),
        margin=dict(t=52, b=36, l=36, r=20),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1.0,
            font=dict(size=11, color=PALETTE["text"]),
        ),
        hoverlabel=dict(
            bgcolor=PALETTE["text"],
            font_color="#FFFFFF",
            font_family="Inter, sans-serif",
        ),
    )
    fig.update_xaxes(
        showgrid=False,
        linecolor=PALETTE["border"],
        tickfont=dict(color=PALETTE["muted"], size=11),
        title_font=dict(color=PALETTE["muted"], size=12),
    )
    fig.update_yaxes(
        gridcolor=PALETTE["border"],
        zerolinecolor=PALETTE["border"],
        tickfont=dict(color=PALETTE["muted"], size=11),
        title_font=dict(color=PALETTE["muted"], size=12),
    )
    return fig
