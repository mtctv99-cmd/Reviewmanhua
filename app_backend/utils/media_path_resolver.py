from __future__ import annotations

import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Iterable

MEDIA_DIR_MARKERS = {
    "image",
    "images",
    "img",
    "anh",
    "media",
    "download",
    "downloads",
    "cropped",
    "crop",
}

_CACHE_TTL_SECONDS = 10.0
_resolve_cache: dict[tuple[str, str, str], tuple[Path | None, float]] = {}


def normalize_media_path(value: str) -> str:
    if sys.platform == "win32":
        return unicodedata.normalize("NFC", value)
    return value


def resolve_windows_drive_prefix_mangled(file_path: str) -> Path | None:
    if len(file_path) >= 2 and file_path[1] == "/" and file_path[0].isalpha():
        return Path(file_path[0] + ":" + file_path[1:])
    return None


def pick_existing_file(path: Path) -> Path | None:
    try:
        resolved = path.resolve(strict=False)
    except OSError:
        return None
    if resolved.is_file():
        return resolved
    if sys.platform != "win32":
        return None
    s = os.fspath(resolved)
    if s.startswith("\\\\?\\") or len(s) < 240:
        return None
    long_s = "\\\\?\\" + s
    if os.path.isfile(long_s):
        return Path(long_s)
    return None


def _fold_part(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    return ascii_value.lower()


def _dedupe_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for path in paths:
        try:
            key = str(path.resolve(strict=False))
        except OSError:
            continue
        if sys.platform == "win32":
            key = key.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def _project_story_root(project_dir: Path) -> Path | None:
    parent = project_dir.parent
    if parent == project_dir:
        return None
    story_root = parent.parent
    if story_root == parent or story_root == story_root.parent:
        return None
    if _fold_part(parent.name) == "project":
        return story_root
    for marker in MEDIA_DIR_MARKERS:
        if (story_root / marker).exists():
            return story_root
    return None


def project_media_search_roots(
    *,
    project_file: str | Path | None,
    workspace_root: str | Path | None = None,
    extra_roots: Iterable[str | Path] | None = None,
) -> list[Path]:
    roots: list[Path] = []
    if workspace_root:
        roots.append(Path(workspace_root))

    if project_file:
        try:
            project_dir = Path(project_file).resolve(strict=False).parent
            roots.append(project_dir)
            roots.append(project_dir.parent)

            story_root = _project_story_root(project_dir)
            if story_root is not None:
                roots.append(story_root)
                for marker in MEDIA_DIR_MARKERS:
                    roots.append(story_root / marker)
        except OSError:
            pass

    for root in extra_roots or []:
        roots.append(Path(root))

    return _dedupe_paths(roots)


def project_media_allowed_roots(
    *,
    project_file: str | Path | None,
    workspace_root: str | Path | None = None,
    extra_roots: Iterable[str | Path] | None = None,
) -> list[Path]:
    roots: list[Path] = []
    if workspace_root:
        roots.append(Path(workspace_root))
    if project_file:
        try:
            project_dir = Path(project_file).resolve(strict=False).parent
            roots.append(project_dir)
            story_root = _project_story_root(project_dir)
            if story_root is not None:
                roots.append(story_root)
                for marker in MEDIA_DIR_MARKERS:
                    roots.append(story_root / marker)
        except OSError:
            pass
    for root in extra_roots or []:
        roots.append(Path(root))
    return _dedupe_paths(roots)


def _split_raw_parts(raw: str) -> list[str]:
    normalized = raw.strip().replace("/", "\\")
    return [part for part in re.split(r"\\+", normalized) if part and part not in {".", ".."}]


def _suffix_parts(raw: str) -> list[tuple[str, ...]]:
    parts = _split_raw_parts(raw)
    if not parts:
        return []

    suffixes: list[tuple[str, ...]] = []
    folded = [_fold_part(part) for part in parts]
    for index, part in enumerate(folded):
        if part in MEDIA_DIR_MARKERS:
            suffixes.append(tuple(parts[index:]))

    max_tail = min(6, len(parts))
    for count in range(2, max_tail + 1):
        suffixes.append(tuple(parts[-count:]))

    seen: set[tuple[str, ...]] = set()
    out: list[tuple[str, ...]] = []
    for suffix in suffixes:
        key = tuple(_fold_part(item) for item in suffix)
        if key in seen:
            continue
        seen.add(key)
        out.append(suffix)
    return out


def _candidate_paths(raw: str, roots: list[Path]) -> list[Path]:
    candidates: list[Path] = []
    p0 = Path(raw)
    if p0.is_absolute():
        candidates.append(p0)

    mangled = resolve_windows_drive_prefix_mangled(raw)
    if mangled is not None:
        candidates.append(mangled)

    for root in roots:
        candidates.append(root / raw)

    for suffix in _suffix_parts(raw):
        for root in roots:
            candidates.append(root.joinpath(*suffix))

    return _dedupe_paths(candidates)


def _path_is_under_root(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def _path_is_allowed(path: Path, roots: list[Path]) -> bool:
    if not roots:
        return True
    return any(_path_is_under_root(path, root) for root in roots)


def _find_by_filename(filename: str, roots: list[Path]) -> Path | None:
    folded_name = _fold_part(filename)
    matches: dict[str, Path] = {}
    for root in roots:
        try:
            if not root.exists() or not root.is_dir():
                continue
            # Direct check in root and top-level subdirectories only (avoid recursive rglob disk thrashing)
            candidates = list(root.glob(filename))
            for marker in MEDIA_DIR_MARKERS:
                marker_dir = root / marker
                if marker_dir.is_dir():
                    candidates.extend(marker_dir.glob(filename))
            for candidate in candidates:
                if not candidate.is_file() or _fold_part(candidate.name) != folded_name:
                    continue
                resolved = candidate.resolve(strict=False)
                key = str(resolved)
                if sys.platform == "win32":
                    key = key.lower()
                matches[key] = resolved
                if len(matches) > 1:
                    return None
        except OSError:
            continue
    return next(iter(matches.values())) if len(matches) == 1 else None


def resolve_media_path(
    raw_path: str | None,
    *,
    project_file: str | Path | None = None,
    workspace_root: str | Path | None = None,
    extra_roots: Iterable[str | Path] | None = None,
) -> Path | None:
    raw = normalize_media_path((raw_path or "").strip())
    if not raw or raw.endswith("..") or "/.." in raw.replace("\\", "/"):
        return None

    roots = project_media_search_roots(
        project_file=project_file,
        workspace_root=workspace_root,
        extra_roots=extra_roots,
    )
    allowed_roots = project_media_allowed_roots(
        project_file=project_file,
        workspace_root=workspace_root,
        extra_roots=extra_roots,
    )
    roots_key = "|".join(str(path.resolve(strict=False)) for path in roots)
    cache_key = (raw, str(project_file or ""), roots_key)
    now = time.monotonic()
    cached = _resolve_cache.get(cache_key)
    if cached is not None:
        cached_path, cached_at = cached
        if now - cached_at < _CACHE_TTL_SECONDS:
            return cached_path

    raw_path_obj = Path(raw)
    raw_is_absolute = (
        raw_path_obj.is_absolute() or resolve_windows_drive_prefix_mangled(raw) is not None
    )
    for candidate in _candidate_paths(raw, roots):
        existing = pick_existing_file(candidate)
        if existing is not None and _path_is_allowed(existing, allowed_roots):
            _resolve_cache[cache_key] = (existing, now)
            return existing

    if raw_is_absolute:
        _resolve_cache[cache_key] = (None, now)
        return None

    filename = Path(raw).name
    if filename:
        found = _find_by_filename(filename, roots)
        if found is not None and _path_is_allowed(found, allowed_roots):
            _resolve_cache[cache_key] = (found, now)
            return found

    _resolve_cache[cache_key] = (None, now)
    return None


def clear_media_path_resolver_cache() -> None:
    _resolve_cache.clear()
