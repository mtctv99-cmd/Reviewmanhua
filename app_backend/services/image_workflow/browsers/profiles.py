"""Browser profile, executable & port utilities."""

from __future__ import annotations

import os
import re
import socket
import time
from hashlib import sha1
from pathlib import Path
from urllib.parse import urlparse

from app_backend.services.image_workflow.constants import (
    DESKTOP_USER_AGENT,
    MOBILE_USER_AGENT,
)
from app_backend.services.image_workflow.url_utils import is_happymh_mangaread_url


def browser_profile_for_url(url: str) -> dict:
    """Trả về user-agent + viewport phù hợp host (mobile vs desktop)."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    is_mobile = host.startswith("m.")
    if is_mobile:
        return {
            "user_agent": MOBILE_USER_AGENT,
            "viewport": {"width": 430, "height": 932},
            "device_scale_factor": 2,
            "is_mobile": True,
            "has_touch": True,
            "platform": "Linux armv8l",
            "platform_hint": "android",
        }
    return {
        "user_agent": DESKTOP_USER_AGENT,
        "viewport": {"width": 1365, "height": 900},
        "device_scale_factor": 1,
        "is_mobile": False,
        "has_touch": False,
        "platform": "Win32",
        "platform_hint": "windows",
    }


def browser_profile_path_for_url(url: str, *, base_dir: Path) -> Path:
    """Trả về thư mục profile persistent cho host (per-domain)."""
    override = os.getenv("MK_STUDIO_HAPPYMH_PROFILE_DIR")
    if override and is_happymh_mangaread_url(url):
        override_path = Path(override).expanduser()
        if override_path.exists():
            return override_path
    host = (urlparse(url).netloc or "default").lower()
    safe_host = re.sub(r"[^a-z0-9]+", "-", host).strip("-") or "default"
    return base_dir / safe_host


def find_windows_browser_executable(browser_name: str) -> Path | None:
    browser_key = browser_name.strip().lower()
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    program_files = Path(os.environ.get("ProgramFiles") or "C:/Program Files")
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)")

    candidates_map = {
        "msedge": [
            local_app_data / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            program_files / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            program_files_x86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        ],
        "chrome": [
            local_app_data / "Google" / "Chrome" / "Application" / "chrome.exe",
            program_files / "Google" / "Chrome" / "Application" / "chrome.exe",
            program_files_x86 / "Google" / "Chrome" / "Application" / "chrome.exe",
        ],
    }
    for candidate in candidates_map.get(browser_key, []):
        if candidate.exists():
            return candidate
    return None


def wait_for_debug_port(port: int, timeout_seconds: float = 12.0) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.8):
                return True
        except OSError:
            time.sleep(0.25)
    return False


def browser_port_for_url(url: str) -> int:
    host = (urlparse(url).netloc or "default").lower()
    digest = sha1(host.encode("utf-8")).hexdigest()
    return 12000 + (int(digest[:6], 16) % 20000)
