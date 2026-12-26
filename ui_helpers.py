import html
import os
import re
from functools import lru_cache

import streamlit as st

_BASE_DIR = os.path.dirname(__file__)

_MARK = ('<svg viewBox="0 0 32 32" fill="none" aria-hidden="true">'
         '<path d="M16 2 28 6.4v8.7C28 22 22.8 27.1 16 30c-6.8-2.9-12-8-12-14.9V6.4Z" '
         'stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>'
         '<path d="m18.8 6-10 11.6h6.4l-1.8 8.5L23.6 14h-6.4Z" fill="currentColor"/></svg>')


def brand():
    return (f'<div class="brand-lockup"><span class="brand-mark">{_MARK}</span>'
            '<div><div class="brand-name">智电卫士</div>'
            '<div class="brand-sub">SMART GRID GUARDIAN</div></div></div>')


def navigate(page, *, focus=None):
    """Use this as an on_click callback to avoid an extra full Streamlit rerun."""
    st.session_state.pop("focused_audit", None)
    if focus:
        st.session_state.focused_audit = focus
    st.session_state.current_page = page


@lru_cache(maxsize=32)
def _read_css(css_path: str, modified_ns: int) -> str:
    with open(css_path, 'r', encoding='utf-8') as css:
        return css.read()


def inject_css_file(relative_path: str) -> None:
    css_path = os.path.join(_BASE_DIR, relative_path)
    try:
        content = _read_css(css_path, os.stat(css_path).st_mtime_ns)
        st.markdown(f'<style>{content}</style>', unsafe_allow_html=True)
    except FileNotFoundError:
        st.warning(f'样式文件缺失：{relative_path}')


def clean_label(text: str) -> str:
    return re.sub(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]', '', str(text)).strip()


def page_header(title: str, description: str = '', eyebrow: str = '') -> None:
    kicker = f'<div class="page-eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else ''
    description_html = f'<p>{html.escape(description)}</p>' if description else ''
    st.markdown(f'<div class="page-heading">{kicker}<h1>{html.escape(clean_label(title))}</h1>{description_html}</div>', unsafe_allow_html=True)


def section_header(title: str, description: str = '') -> None:
    sub = f'<p>{html.escape(description)}</p>' if description else ''
    st.markdown(f'<div class="section-heading"><h3>{html.escape(clean_label(title))}</h3>{sub}</div>', unsafe_allow_html=True)


def empty_state(title: str, description: str = '') -> None:
    icon = '<svg viewBox="0 0 48 44" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M8 24 4 28v10h40V28l-4-4M4 28h13l3 5h8l3-5h13" fill="#e4f1f2"/><path d="M11 28V4h20l6 6v18M30 4v8h7M18 15h7m-7 6h12"/></svg>'
    st.markdown(f'<div class="empty-state">{icon}<h3>{html.escape(title)}</h3><p>{html.escape(description)}</p></div>', unsafe_allow_html=True)


def status_badge(label: str, tone: str = 'neutral') -> str:
    tone = tone if tone in {'neutral', 'success', 'warning', 'danger', 'info'} else 'neutral'
    return f'<span class="status-badge status-{tone}">{html.escape(str(label))}</span>'


def render_page_title(css_path: str, class_name: str, title_html: str) -> None:
    # Retained for page compatibility; all pages now use the shared design system.
    page_header(title_html)
