"""Find next-chapter URL — DOM scan rel=next, label, +1 chapter."""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urljoin

from app_backend.services.image_workflow.browsers.stealth import run_browser_js
from app_backend.services.image_workflow.constants import NEXT_LABELS
from app_backend.services.image_workflow.url_utils import (
    guess_slug_and_chapter,
    is_happymh_mangaread_url,
)

logger = logging.getLogger("MKStudio.DownloadCrop.FindNext")


def _happymh_find_next_reader_url(page, current_url: str) -> str | None:
    """Cùng slug, id tiếp theo (id > id hiện tại) — ID HappyMH không +1 tuần tự."""
    if not is_happymh_mangaread_url(current_url):
        return None
    try:
        cu = json.dumps(current_url)
        raw = run_browser_js(
            page,
            f"""
            () => {{
              const currentUrl = {cu};
              function abs(href) {{
                if (!href || typeof href !== 'string') return null;
                const t = href.trim();
                if (!t || t.toLowerCase().startsWith('javascript:')) return null;
                try {{
                  return new URL(t, location.href).href;
                }} catch (e) {{
                  return null;
                }}
              }}
              let slug = null;
              let curId = NaN;
              try {{
                const u = new URL(currentUrl, location.href);
                let m = u.pathname.match(/\\/mangaread\\/([^/]+)\\/(\\d+)\\/?$/i);
                if (m) {{
                  slug = m[1];
                  curId = parseInt(m[2], 10);
                }} else {{
                  m = u.pathname.match(/\\/manga\\/read\\/([^/]+\\/[^/]+)\\/(\\d+)\\/?$/i);
                  if (m) {{
                    slug = m[1];
                    curId = parseInt(m[2], 10);
                  }}
                }}
              }} catch (e) {{
                return null;
              }}
              if (!slug || !Number.isFinite(curId)) return null;
              const seen = new Map();
              function consider(href) {{
                const full = abs(href);
                if (!full) return;
                try {{
                  const p = new URL(full).pathname;
                  let m = p.match(/\\/mangaread\\/([^/]+)\\/(\\d+)/i);
                  if (!m) m = p.match(/\\/manga\\/read\\/([^/]+\\/[^/]+)\\/(\\d+)/i);
                  if (!m || m[1] !== slug) return;
                  const id = parseInt(m[2], 10);
                  if (!Number.isFinite(id) || id === curId) return;
                  if (!seen.has(id) || seen.get(id).length > full.length) {{
                    seen.set(id, full);
                  }}
                }} catch (e) {{ /* ignore */ }}
              }}
              document.querySelectorAll('a[href]').forEach((a) => consider(a.href));
              document.querySelectorAll('[data-href]').forEach((el) => {{
                consider(el.getAttribute('data-href') || '');
              }});
              const ids = Array.from(seen.keys()).filter((id) => id > curId).sort((a, b) => a - b);
              if (ids.length) {{
                return seen.get(ids[0]);
              }}
              return null;
            }}
            """,
        )
    except Exception:
        return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _resolve_href(raw: str, current_url: str) -> str | None:
    h = raw.strip()
    if not h:
        return None
    if h.lower().startswith("javascript:"):
        return None
    if h.startswith("//"):
        h = f"https:{h}"
    if h.startswith(("http://", "https://")):
        return h
    return urljoin(current_url, h)


def find_next_chapter_url(page, current_url: str) -> str | None:
    """Tìm link chương tiếp: rel=next, nhãn/aria, hoặc URL có số chương = hiện tại + 1."""
    rel_next = run_browser_js(
        page,
        """
        () => {
          function pick(h) {
            if (!h || typeof h !== 'string') return null;
            const t = h.trim();
            if (!t || t.toLowerCase().startsWith('javascript:')) return null;
            return t;
          }
          const ln = document.querySelector('link[rel~="next"]');
          if (ln && ln.href) {
            const p = pick(ln.href);
            if (p) return p;
          }
          const an = document.querySelector('a[rel~="next"][href]');
          if (an && an.href) {
            const p = pick(an.href);
            if (p) return p;
          }
          return null;
        }
        """,
    )
    if rel_next and isinstance(rel_next, str) and rel_next.strip():
        return urljoin(current_url, rel_next.strip())

    candidates = (
        run_browser_js(
            page,
            """
            () => Array.from(document.querySelectorAll('a[href]'))
              .map((anchor) => ({
                href: anchor.href,
                text: (anchor.innerText || anchor.textContent || '').trim().toLowerCase(),
                aria: (anchor.getAttribute('aria-label') || '').trim().toLowerCase(),
                title: (anchor.getAttribute('title') || '').trim().toLowerCase(),
                rel: (anchor.getAttribute('rel') || '').trim().toLowerCase(),
              }))
            """,
        )
        or []
    )
    for candidate in candidates:
        href = str(candidate.get("href") or "").strip()
        if not href or href.lower().startswith("javascript:"):
            continue
        text = str(candidate.get("text") or "")
        aria = str(candidate.get("aria") or "")
        title = str(candidate.get("title") or "")
        rel = str(candidate.get("rel") or "")
        combined = f"{text} {aria} {title} {rel}".lower()
        if any(label in combined for label in NEXT_LABELS):
            return urljoin(current_url, href)
        if rel == "next":
            return urljoin(current_url, href)

    data_href_nodes = (
        run_browser_js(
            page,
            """
            () => Array.from(document.querySelectorAll('[data-href]'))
              .map((el) => ({
                href: (el.getAttribute('data-href') || '').trim(),
                text: (el.innerText || el.textContent || '').trim().toLowerCase(),
                aria: (el.getAttribute('aria-label') || '').trim().toLowerCase(),
                title: (el.getAttribute('title') || '').trim().toLowerCase(),
              }))
              .filter((x) => x.href && !x.href.toLowerCase().startsWith('javascript:'))
            """,
        )
        or []
    )

    for item in data_href_nodes:
        href_raw = str(item.get("href") or "").strip()
        full = _resolve_href(href_raw, current_url)
        if not full:
            continue
        text = str(item.get("text") or "")
        aria = str(item.get("aria") or "")
        title = str(item.get("title") or "")
        combined = f"{text} {aria} {title}".lower()
        if any(label in combined for label in NEXT_LABELS):
            return full

    hm_next = _happymh_find_next_reader_url(page, current_url)
    if hm_next:
        return hm_next

    _, cur_ch = guess_slug_and_chapter(current_url)
    if cur_ch is not None and not is_happymh_mangaread_url(current_url):
        for candidate in candidates:
            href = str(candidate.get("href") or "").strip()
            if not href or href.lower().startswith("javascript:"):
                continue
            full = urljoin(current_url, href)
            _, href_ch = guess_slug_and_chapter(full)
            if href_ch == cur_ch + 1:
                return full
        for item in data_href_nodes:
            full = _resolve_href(str(item.get("href") or ""), current_url)
            if not full:
                continue
            _, href_ch = guess_slug_and_chapter(full)
            if href_ch == cur_ch + 1:
                return full

    return None
