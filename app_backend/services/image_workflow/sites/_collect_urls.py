"""DOM image-URL collector — tách riêng vì JS payload lớn."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlparse

from app_backend.services.image_workflow.browsers.stealth import run_browser_js
from app_backend.services.image_workflow.constants import IMG_EXTS

logger = logging.getLogger("MKStudio.DownloadCrop.CollectUrls")


_COLLECT_JS = r"""
() => {
  const IMAGE_EXT_RE = /\.(?:jpe?g|png|webp|gif|avif)(?:[?#][^"'\s]*)?$/i;
  function firstFromSrcset(s) {
    if (!s || typeof s !== 'string') return null;
    const m = s.trim().split(',')[0].trim().split(/\s+/)[0];
    return m || null;
  }
  function absUrl(s) {
    if (!s || typeof s !== 'string' || s.startsWith('data:')) return null;
    try {
      const u = new URL(s, location.href).href;
      return u.startsWith('data:') ? null : u;
    } catch (e) {
      return null;
    }
  }
  function firstHttpFromImg(node) {
    const candidates = [
      node.currentSrc,
      node.src,
      node.getAttribute('data-src'),
      node.getAttribute('data-lazy-src'),
      node.getAttribute('data-original'),
      node.getAttribute('data-img'),
      node.getAttribute('data-imgurl'),
      node.getAttribute('data-image'),
      node.getAttribute('data-echo'),
      node.getAttribute('data-url'),
      node.getAttribute('data-srcset') ? firstFromSrcset(node.getAttribute('data-srcset')) : null,
      node.getAttribute('srcset') ? firstFromSrcset(node.getAttribute('srcset')) : null,
      node.getAttribute('data-lazy-srcset') ? firstFromSrcset(node.getAttribute('data-lazy-srcset')) : null,
      node.getAttribute('data-set') ? firstFromSrcset(node.getAttribute('data-set')) : null,
    ];
    for (const value of candidates) {
      if (!value || typeof value !== 'string' || value.startsWith('data:')) continue;
      const u = absUrl(value);
      if (u && /^https?:\/\//i.test(u)) return u;
    }
    return null;
  }
  function push(out, value) {
    const u = absUrl(value);
    if (!u || !/^https?:\/\//i.test(u)) return;
    out.push(u);
  }
  function collectFromScriptText(out, text) {
    if (!text || typeof text !== 'string') return;
    const normalizedText = text.split('\\/').join('/');
    const matches = normalizedText.match(/https?:\/\/[^"'\s]+/gi) || [];
    for (const raw of matches) {
      if (IMAGE_EXT_RE.test(raw) || /\/uploads\//i.test(raw) || /\/comic\//i.test(raw)) {
        push(out, raw);
      }
    }
    const protocolLess = normalizedText.match(/\/\/[^"'\s]+/gi) || [];
    for (const raw of protocolLess) {
      if (IMAGE_EXT_RE.test(raw) || /\/uploads\//i.test(raw) || /\/comic\//i.test(raw)) {
        push(out, `https:${raw}`);
      }
    }
    const relative = normalizedText.match(/(?:\/|\.\/)[^"'\s]+\.(?:jpe?g|png|webp|gif|avif)(?:\?[^"'\s]*)?/gi) || [];
    for (const raw of relative) {
      push(out, raw);
    }
  }
  const imgs = Array.from(document.querySelectorAll('img'));
  const scanImgs = imgs
    .filter((im) => im.id && im.id.match(/^scan\d+$/i))
    .sort((a, b) => {
      const na = parseInt(String(a.id).replace(/^scan/i, ''), 10);
      const nb = parseInt(String(b.id).replace(/^scan/i, ''), 10);
      if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
      return String(a.id).localeCompare(String(b.id));
    });
  const out = [];
  if (scanImgs.length > 0) {
    for (const node of scanImgs) {
      const u = firstHttpFromImg(node);
      if (u) out.push(u);
    }
  } else {
    for (const node of imgs) {
      const u = firstHttpFromImg(node);
      if (u) out.push(u);
    }
    for (const src of document.querySelectorAll('picture source[srcset]')) {
      const raw = firstFromSrcset(src.getAttribute('srcset') || '');
      if (raw && !raw.startsWith('data:')) {
        const u = absUrl(raw);
        if (u && /^https?:\/\//i.test(u)) out.push(u);
      }
    }
    const nodes = document.querySelectorAll('body *');
    for (let i = 0; i < nodes.length; i++) {
      const bg = getComputedStyle(nodes[i]).backgroundImage;
      if (!bg || !bg.startsWith('url(')) continue;
      const m = bg.match(/url\(["']?([^"')]+)["']?\)/);
      if (!m || !m[1] || m[1].startsWith('data:')) continue;
      const u = absUrl(m[1]);
      if (u && /^https?:\/\//i.test(u)) out.push(u);
    }
    for (const node of Array.from(nodes)) {
      if (!node.attributes) continue;
      for (const attr of Array.from(node.attributes)) {
        const name = String(attr.name || '').toLowerCase();
        const value = String(attr.value || '').trim();
        if (!value || value.startsWith('data:')) continue;
        if (
          name.includes('src') ||
          name.includes('img') ||
          name.includes('image') ||
          name.includes('poster') ||
          name.includes('thumb') ||
          name.includes('cover')
        ) {
          if (value.includes(',')) {
            const first = firstFromSrcset(value);
            if (first) push(out, first);
          } else if (
            IMAGE_EXT_RE.test(value) ||
            /^https?:\/\//i.test(value) ||
            value.startsWith('//') ||
            value.startsWith('/')
          ) {
            push(out, value);
          }
        }
      }
    }
    for (const script of Array.from(document.scripts)) {
      collectFromScriptText(out, script.textContent || '');
    }
  }
  return out;
}
"""


def collect_image_urls(page) -> list[str]:
    """Thu URL ảnh: ưu tiên id scan0/scan1 (HappyMH...), bỏ data: URI."""
    try:
        raw_urls = run_browser_js(page, _COLLECT_JS) or []
    except Exception as exc:
        logger.warning("download_crop:image_url_js_failed error=%s", exc)
        return []
    seen: set[str] = set()
    resolved: list[str] = []
    for candidate in raw_urls:
        if not candidate:
            continue
        normalized = candidate.strip()
        if normalized.lower().startswith("data:"):
            continue
        if normalized.startswith("//"):
            normalized = f"https:{normalized}"
        if not normalized.lower().startswith(("http://", "https://")):
            continue
        parsed = urlparse(normalized)
        suffix = Path(parsed.path.lower()).suffix
        if suffix not in IMG_EXTS:
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        resolved.append(normalized)
    return resolved
