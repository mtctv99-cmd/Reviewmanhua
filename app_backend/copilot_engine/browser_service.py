import logging
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from app_backend.copilot_engine.selectors import (
    BOT_RESPONSE_SELECTORS,
    CHAT_INPUT_SELECTORS,
    COPILOT_URLS,
    GENERATION_MARKERS,
    LOGIN_EMAIL_SELECTORS,
    LOGIN_MFA_MARKERS,
    LOGIN_NEXT_SELECTORS,
    LOGIN_PASSWORD_SELECTORS,
    LOGIN_URL_MARKERS,
)

logger = logging.getLogger("MKStudio.CopilotEngine")

BROWSER_STARTUP_TIMEOUT_MS = 30_000
PAGE_NAVIGATION_TIMEOUT_MS = 45_000
CHAT_RESPONSE_TIMEOUT_MS = 120_000
LOGIN_WAIT_TIMEOUT_S = 45
LOGIN_WAIT_HEADLESS_TIMEOUT_S = 45
CHAT_RESET_THRESHOLD = 25
NAVIGATION_RETRIES = 3
NAVIGATION_RETRY_DELAY_S = 5.0
CHAT_SEND_RETRIES = 2
SEND_READY_TIMEOUT_S = 3.0
NO_PROGRESS_RESPONSE_TIMEOUT_S = 75.0
SEND_BUTTON_XPATH = "/html/body/div[1]/div/div/main/div[2]/div/div[1]/div[1]/div/div[4]/div/div/div[2]/div/div[1]/span[2]/button"


class CopilotBrowserError(RuntimeError):
    pass


class CopilotLoginRequired(CopilotBrowserError):
    pass


class CopilotRateLimitError(CopilotBrowserError):
    pass


_RATE_LIMIT_PATTERNS = [
    "reached the limit",
    "requests per hour",
    "requests per day",
    "daily limit",
    "rate limit",
    "too many requests",
    "try again in a little while",
    "try again later",
    "you've used all",
    "limit on the number",
    "quota exceeded",
    "usage limit",
    "you have exceeded",
    "maximum number of",
]


class CopilotBrowserService:
    def __init__(
        self,
        *,
        user_data_dir: str | None = None,
        headless: bool | None = None,
        chat_timeout_sec: int = 120,
    ) -> None:
        self.user_data_dir = user_data_dir or _default_profile_dir()
        self.headless = _default_headless() if headless is None else headless
        self.chat_timeout_sec = chat_timeout_sec
        self.login_email = _default_login_email()
        self.login_password = _default_login_password()
        self.turn_count = 0
        self._profile_reset_after_login_failure = False
        self._lock = threading.RLock()
        self._started = False
        self._playwright = None
        self._context = None
        self._page = None
        self._last_error = ""

    @property
    def ready(self) -> bool:
        return bool(self._started and self._page is not None)

    @property
    def last_error(self) -> str:
        return self._last_error

    def start(self) -> None:
        with self._lock:
            if self.ready:
                return
            started_at = time.monotonic()
            logger.info(
                "copilot.browser.start profile=%s headless=%s timeout=%ss",
                self.user_data_dir,
                self.headless,
                self.chat_timeout_sec,
            )
            try:
                self._start_locked()
                self._last_error = ""
                logger.info(
                    "copilot.browser.ready profile=%s elapsed=%.2fs",
                    self.user_data_dir,
                    time.monotonic() - started_at,
                )
            except Exception as exc:
                self._last_error = str(exc)
                logger.warning(
                    "copilot.browser.start_failed profile=%s elapsed=%.2fs error=%s",
                    self.user_data_dir,
                    time.monotonic() - started_at,
                    exc,
                )
                self.stop()
                raise

    def stop(self) -> None:
        with self._lock:
            try:
                if self._context is not None:
                    self._context.close()
            except Exception:
                logger.exception("copilot_context_close_failed")
            try:
                if self._playwright is not None:
                    self._playwright.stop()
            except Exception:
                logger.exception("copilot_playwright_stop_failed")
            self._context = None
            self._page = None
            self._playwright = None
            self._started = False

    def ask(
        self,
        prompt: str,
        *,
        model: str = "copilot",
        timeout_sec: int | None = None,
        attachment_paths: list[str] | None = None,
    ) -> str:
        with self._lock:
            self.start()
            if self.turn_count >= CHAT_RESET_THRESHOLD:
                self._recover_page()
                self._wait_for_chat_ready()
            try:
                response = self._ask_with_retries(
                    prompt,
                    timeout_sec or self.chat_timeout_sec,
                    attachment_paths=attachment_paths or [],
                )
                self.turn_count += 1
                self._last_error = ""
                return clean_response(response)
            except Exception as exc:
                self._last_error = str(exc)
                raise

    def status(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "browser_ready": self.ready,
            "turn_count": self.turn_count,
            "headless": self.headless,
            "profile_dir": self.user_data_dir,
            "login_email_set": bool(self.login_email),
            "login_password_set": bool(self.login_password),
            "last_error": self._last_error,
        }

    def _start_locked(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise CopilotBrowserError(
                "Chưa cài Playwright cho Copilot engine. Hãy cài dependency Playwright trước."
            ) from exc

        if sys.platform.startswith("win"):
            try:
                import asyncio

                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            except Exception:
                pass

        self._launch_context()
        try:
            self._navigate_to_copilot()
            self._wait_for_chat_ready()
            self._recover_page()
            self._wait_for_chat_ready()
        except CopilotLoginRequired:
            if not self._reset_profile_after_login_failure():
                raise
            self._launch_context()
            self._navigate_to_copilot()
            self._wait_for_chat_ready()
            self._recover_page()
            self._wait_for_chat_ready()
        self._profile_reset_after_login_failure = False
        self._started = True

    def _launch_context(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise CopilotBrowserError(
                "Chưa cài Playwright cho Copilot engine. Hãy cài dependency Playwright trước."
            ) from exc

        Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)
        self._playwright = sync_playwright().start()
        self._context = self._playwright.chromium.launch_persistent_context(
            user_data_dir=self.user_data_dir,
            headless=self.headless,
            args=[
                "--disable-dev-shm-usage",
                "--disable-accelerated-2d-canvas",
                "--no-first-run",
                "--disable-gpu",
            ],
        )
        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        self._page.set_default_timeout(BROWSER_STARTUP_TIMEOUT_MS)

    def _reset_profile_after_login_failure(self) -> bool:
        if self._profile_reset_after_login_failure:
            return False
        self._profile_reset_after_login_failure = True
        profile_dir = Path(self.user_data_dir)
        logger.warning("copilot.browser.reset_profile_after_login_failure profile=%s", profile_dir)
        self.stop()
        if not profile_dir.exists():
            return True
        if not self._profile_reset_allowed(profile_dir):
            logger.error("copilot.browser.profile_reset_refused profile=%s", profile_dir)
            return False
        for attempt in range(6):
            try:
                shutil.rmtree(profile_dir, onerror=self._rmtree_onerror)
                logger.warning("copilot.browser.profile_reset_ok profile=%s", profile_dir)
                return True
            except Exception:
                if attempt == 5:
                    logger.exception("copilot.browser.profile_reset_failed profile=%s", profile_dir)
                    return False
                time.sleep(0.25 * (attempt + 1))
        return False

    def _rmtree_onerror(self, func, path, _exc_info) -> None:
        try:
            os.chmod(path, 0o700)
        except Exception:
            pass
        func(path)

    def _profile_reset_allowed(self, profile_dir: Path) -> bool:
        try:
            profile = profile_dir.resolve()
            home = Path.home().resolve()
            allowed_roots = [
                (home / ".mk_studio").resolve(),
                (Path(os.environ.get("TEMP", "")) / "mk-studio-copilot").resolve(),
                (Path(os.environ.get("TMP", "")) / "mk-studio-copilot").resolve(),
            ]
            workspace_root = os.environ.get("MK_STUDIO_WORKSPACE_ROOT")
            if workspace_root:
                allowed_roots.append((Path(workspace_root) / "data").resolve())
            return any(profile == root or root in profile.parents for root in allowed_roots) or any(
                parent.name == "profiles"
                and parent.parent.name in {".narration_pipeline", ".narration_engine"}
                for parent in profile.parents
            )
        except Exception:
            return False

    def _navigate_to_copilot(self) -> None:
        last_error: Exception | None = None
        for url in COPILOT_URLS:
            delay = NAVIGATION_RETRY_DELAY_S
            for attempt in range(NAVIGATION_RETRIES):
                try:
                    self._page.goto(url, timeout=PAGE_NAVIGATION_TIMEOUT_MS)
                    return
                except Exception as exc:
                    last_error = exc
                    if attempt < NAVIGATION_RETRIES - 1:
                        time.sleep(delay)
                        delay *= 2
        raise CopilotBrowserError(f"Không mở được Copilot. Lỗi cuối: {last_error}")

    def _wait_for_chat_ready(self) -> None:
        timeout = LOGIN_WAIT_HEADLESS_TIMEOUT_S if self.headless else LOGIN_WAIT_TIMEOUT_S
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._find_first_visible(CHAT_INPUT_SELECTORS):
                return
            if self._try_auto_login():
                time.sleep(1)
                continue
            time.sleep(1)
        url = str(getattr(self._page, "url", "") or "").lower()
        is_login_page = any(marker in url for marker in LOGIN_URL_MARKERS)
        if is_login_page:
            raise CopilotLoginRequired(
                "Copilot yêu cầu đăng nhập nhưng auto-login không tìm thấy form email/password."
            )
        raise CopilotLoginRequired(
            "Chưa đăng nhập Copilot hoặc không tìm thấy ô chat. Hãy đăng nhập trong cửa sổ browser rồi thử lại."
        )

    def _try_auto_login(self) -> bool:
        email = str(self.login_email or "").strip()
        password = str(self.login_password or "")
        if not email or not password:
            return False
        try:
            page_text = str(self._page.locator("body").inner_text(timeout=1000) or "").lower()
            if any(marker in page_text for marker in LOGIN_MFA_MARKERS):
                raise CopilotLoginRequired(
                    "Copilot đang yêu cầu MFA/xác minh bảo mật. Hãy xác nhận thủ công trong browser."
                )
        except CopilotLoginRequired:
            raise
        except Exception:
            pass
        email_el = self._find_first_visible(LOGIN_EMAIL_SELECTORS)
        if email_el:
            self._fill_login_field(email_el, email)
            self._click_login_next()
            password_el = self._wait_for_login_field(LOGIN_PASSWORD_SELECTORS, timeout_s=8.0)
            if password_el:
                self._fill_login_field(password_el, password)
                self._click_login_next()
            return True
        password_el = self._find_first_visible(LOGIN_PASSWORD_SELECTORS)
        if password_el:
            self._fill_login_field(password_el, password)
            self._click_login_next()
            return True
        if self._click_login_next():
            return True
        return False

    def _fill_login_field(self, element, value: str) -> None:
        try:
            element.fill(value)
            return
        except Exception:
            pass
        try:
            element.click()
            element.press("Control+A")
            element.type(value, delay=0)
        except Exception as exc:
            raise CopilotBrowserError("Không điền được form đăng nhập Copilot.") from exc

    def _wait_for_login_field(self, selectors: list[str], timeout_s: float = 8.0):
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            element = self._find_first_visible(selectors)
            if element:
                return element
            time.sleep(0.25)
        return None

    def _click_login_next(self) -> bool:
        button = self._find_first_visible(LOGIN_NEXT_SELECTORS)
        if not button:
            return False
        try:
            button.click()
            try:
                self._page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            return True
        except Exception:
            return False

    def _ask_with_retries(
        self,
        prompt: str,
        timeout_sec: int,
        *,
        attachment_paths: list[str],
    ) -> str:
        last_error: Exception | None = None
        for attempt in range(CHAT_SEND_RETRIES + 1):
            try:
                return self._ask_locked(
                    prompt,
                    timeout_sec,
                    attachment_paths=attachment_paths,
                )
            except CopilotBrowserError as exc:
                last_error = exc
                if attempt >= CHAT_SEND_RETRIES:
                    break
                logger.warning(
                    "copilot_retry_after_no_response attempt=%s error=%s", attempt + 1, exc
                )
                self._restart_browser_for_retry()
        raise last_error or CopilotBrowserError("Copilot không trả phản hồi trong thời gian chờ.")

    def _ask_locked(
        self,
        prompt: str,
        timeout_sec: int,
        *,
        attachment_paths: list[str] | None = None,
    ) -> str:
        input_el = self._find_chat_input_with_recovery()
        baseline = self._conversation_state(prompt)
        baseline_text = str(baseline.get("last_bot_text") or "")
        baseline_count = int(baseline.get("message_count") or 0)
        request_started_at = time.monotonic()
        attachment_count = len(attachment_paths or [])
        logger.info(
            "copilot.browser.request profile=%s step=attach_files attachments=%s messages_before=%s",
            self.user_data_dir,
            attachment_count,
            baseline_count,
        )
        self._attach_files(attachment_paths or [])
        input_el = self._find_chat_input_with_recovery()
        logger.info(
            "copilot.browser.request profile=%s step=set_prompt attachments=%s prompt_chars=%s",
            self.user_data_dir,
            attachment_count,
            len(prompt or ""),
        )
        self._set_prompt(input_el, prompt)
        logger.info("copilot.browser.request profile=%s step=submit", self.user_data_dir)
        if not self._submit_prompt(input_el, baseline_count):
            raise CopilotBrowserError("Copilot đã nhập prompt nhưng không bấm được nút gửi.")
        self._scroll_to_bottom()
        logger.info(
            "copilot.browser.request profile=%s step=wait_response timeout=%ss",
            self.user_data_dir,
            timeout_sec,
        )
        response = self._wait_for_response(prompt, baseline_text, timeout_sec)
        logger.info(
            "copilot.browser.request profile=%s step=done elapsed=%.2fs response_chars=%s",
            self.user_data_dir,
            time.monotonic() - request_started_at,
            len(response or ""),
        )
        return response

    def _reset_chat_for_retry(self) -> None:
        try:
            self._recover_page()
            self._wait_for_chat_ready()
            return
        except Exception:
            pass
        self._restart_browser_for_retry()

    def _restart_browser_for_retry(self) -> None:
        logger.warning("copilot.browser.restart_for_retry profile=%s", self.user_data_dir)
        self.stop()
        self.start()

    def _find_chat_input_with_recovery(self):
        input_el = self._find_first_visible(CHAT_INPUT_SELECTORS)
        if input_el:
            return input_el
        self._recover_page()
        input_el = self._find_first_visible(CHAT_INPUT_SELECTORS)
        if input_el:
            return input_el
        raise CopilotBrowserError("Không tìm thấy ô chat Copilot sau khi recovery.")

    def _recover_page(self) -> None:
        try:
            self._page.reload(timeout=BROWSER_STARTUP_TIMEOUT_MS)
            try:
                self._page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
        except Exception:
            self._navigate_to_copilot()

    def _find_first_visible(self, selectors: list[str]):
        for selector in selectors:
            try:
                contexts = [self._page, *getattr(self._page, "frames", [])]
                for context in contexts:
                    element = context.query_selector(selector)
                    if element and element.is_visible():
                        return element
            except Exception:
                continue
        return None

    def _attach_files(self, attachment_paths: list[str]) -> None:
        if not attachment_paths:
            return
        
        # Tăng cường: Retry logic cho batch upload
        max_retries = 2
        for attempt in range(max_retries):
            baseline_count = self._attachment_count()
            logger.info(
                "copilot_upload:batch_start attempt=%s expected_files=%s baseline=%s",
                attempt + 1,
                len(attachment_paths),
                baseline_count,
            )
            
            # Batch upload multi-files at once via input[type="file"]
            file_input = None
            try:
                inputs = self._page.query_selector_all('input[type="file"]')
                if inputs:
                    file_input = inputs[-1]
            except Exception:
                pass

            if file_input:
                try:
                    file_input.set_input_files(attachment_paths)
                    logger.info("copilot_upload:set_input_files_multi_ok files_count=%s", len(attachment_paths))
                    time.sleep(3.0) 
                except Exception as exc:
                    logger.warning("copilot_upload:set_input_files_multi_failed error=%s", exc)
                    self._attach_files_loop(attachment_paths)
            else:
                self._attach_files_loop(attachment_paths)

            # Kiểm tra sau khi upload
            if self._wait_for_attachments_ready_fast(baseline_count, expected_files=len(attachment_paths)):
                return
            
            logger.warning("copilot_upload:batch_failed_or_incomplete attempt=%s", attempt + 1)
            # Thử lại: Reload trang trước khi thử lần 2
            self._recover_page()
            
        raise CopilotBrowserError(f"Copilot upload file thất bại sau {max_retries} lần thử.")

    def _wait_for_attachments_ready_fast(self, baseline_count: int = 0, expected_files: int = 1) -> bool:
        """Trả về True nếu sẵn sàng, False nếu timeout/thiếu ảnh."""
        deadline = time.time() + 15
        target_count = baseline_count + expected_files
        while time.time() < deadline:
            try:
                busy = bool(self._page.evaluate("""
                    () => {
                        const text = document.body?.innerText?.toLowerCase?.() || '';
                        return text.includes('uploading') || text.includes('attaching') || text.includes('đang tải');
                    }
                    """))
                current_count = self._attachment_count()
                
                # Check đủ ảnh VÀ nút send sẵn sàng VÀ không busy
                if current_count >= target_count and self._send_button_ready() and not busy:
                    return True
            except Exception:
                pass
            time.sleep(0.5)
        return False

    def _attach_files_loop(self, attachment_paths: list[str]) -> None:
        for index, path in enumerate(attachment_paths, start=1):
            logger.info(
                "copilot_upload:file_start index=%s/%s path=%s",
                index,
                len(attachment_paths),
                path,
            )
            self._attach_file(path)
            logger.info(
                "copilot_upload:file_done index=%s/%s count_now=%s",
                index,
                len(attachment_paths),
                self._attachment_count(),
            )
            time.sleep(1.0) # slightly longer sleep per item

    def _attach_file(self, attachment_path: str) -> None:
        file_input = None
        try:
            file_input = self._page.query_selector('input[type="file"]')
        except Exception:
            pass
        if file_input:
            try:
                file_input.set_input_files(str(attachment_path))
                logger.info("copilot_upload:set_input_files_ok selector=input[type=file]")
                time.sleep(0.8)
                return
            except Exception as exc:
                logger.warning("copilot_upload:set_input_files_failed error=%s", exc)

        attach_labels = ["Attach", "Upload", "Image", "Photos"]
        for label in attach_labels:
            try:
                with self._page.expect_file_chooser(timeout=3000) as chooser_info:
                    button = self._page.query_selector(f'button[aria-label*="{label}"]')
                    if not button or not button.is_enabled():
                        continue
                    button.click()
                    logger.info("copilot_upload:attach_button_clicked label=%s", label)
                chooser_info.value.set_files(str(attachment_path))
                logger.info("copilot_upload:file_chooser_set_files_ok label=%s", label)
                time.sleep(0.8)
                return
            except Exception:
                continue
        raise CopilotBrowserError("Copilot không tìm thấy nút hoặc input để upload file đính kèm.")

    def _attachment_count(self) -> int:
        selectors = [
            'button[aria-label*="Remove attachment"]',
            'button[aria-label*="Xóa tệp đính kèm"]',
            'button[aria-label*="Delete"]',
            '.attachment-preview',
            '[data-testid*="chat-attachment"]',
            'img[alt*="image"]'
        ]
        
        # Đếm số lượng nút Xóa đính kèm là cách đáng tin cậy nhất
        for selector in selectors[:3]:
            try:
                elements = self._page.query_selector_all(selector)
                if elements:
                    # Lọc các element bị ẩn (display: none)
                    visible_count = sum(1 for e in elements if e.is_visible())
                    if visible_count > 0:
                        return visible_count
            except Exception:
                continue
                
        # Fallback đếm preview
        total = 0
        for selector in selectors[3:]:
            try:
                elements = self._page.query_selector_all(selector)
                if elements:
                    total += sum(1 for e in elements if e.is_visible())
            except Exception:
                continue
        return total

    def _wait_for_attachments_ready(self, baseline_count: int = 0, expected_files: int = 1) -> None:
        if self._wait_for_attachments_ready_fast(baseline_count, expected_files):
            return
        raise CopilotBrowserError(f"Copilot upload file chưa sẵn sàng.")

    def _wait_for_attachments_ready_fast(self, baseline_count: int = 0, expected_files: int = 1) -> bool:
        deadline = time.time() + (30 if expected_files > 1 else 12)
        target_count = baseline_count + expected_files
        while time.time() < deadline:
            try:
                # Kiểm tra trạng thái đang tải
                busy = bool(self._page.evaluate("""
                    () => {
                        const text = document.body?.innerText?.toLowerCase?.() || '';
                        return text.includes('uploading') || text.includes('attaching') || text.includes('đang tải');
                    }
                    """))
                
                # Kiểm tra số lượng ảnh hiện có trong DOM
                current_count = self._attachment_count()
                
                # Sẵn sàng khi đã đếm đủ ảnh và không còn trạng thái busy
                if current_count >= target_count and self._send_button_ready() and not busy:
                    logger.info(
                        "copilot_upload_ready:send_button_ready expected_files=%s baseline=%s count_now=%s",
                        expected_files,
                        baseline_count,
                        current_count,
                    )
                    return True
                
                logger.info(f"copilot_upload_wait: count={current_count}/{target_count}, busy={busy}")
            except Exception as exc:
                logger.warning("copilot_upload_wait:check_failed error=%s", exc)
            time.sleep(0.5)
        return False

    def _send_button_ready(self) -> bool:
        try:
            return bool(self._page.evaluate("""
                () => {
                    const labels = ['send', 'submit'];
                    const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
                    for (const btn of buttons) {
                        const text = `${btn.innerText || ''} ${btn.getAttribute('aria-label') || ''} ${btn.getAttribute('title') || ''}`.toLowerCase();
                        const rect = btn.getBoundingClientRect();
                        const style = window.getComputedStyle(btn);
                        const visible = rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
                        const disabled = btn.disabled || btn.getAttribute('aria-disabled') === 'true' || btn.className.toString().toLowerCase().includes('disabled');
                        if (visible && !disabled && labels.some(label => text.includes(label))) return true;
                    }
                    return false;
                }
                """))
        except Exception:
            return False

    def _set_prompt(self, input_el, prompt: str) -> None:
        try:
            specific = self._page.query_selector("#m365-chat-editor-target-element")
            if specific and specific.is_visible():
                input_el = specific
        except Exception:
            pass
        try:
            input_el.click()
        except Exception:
            pass
        try:
            tag = input_el.evaluate("el => el.tagName.toLowerCase()")
        except Exception:
            tag = None
        used = False
        try:
            is_content = input_el.evaluate(
                "el => el.getAttribute('contenteditable') === 'true' || el.getAttribute('role') === 'combobox'"
            )
        except Exception:
            is_content = False
        if is_content or (tag in ("div", "span") if tag else False):
            try:
                used = bool(
                    input_el.evaluate(
                        """
                    (el, text) => {
                        el.focus();
                        try {
                            const p = el.querySelector('p');
                            if (p) p.textContent = text;
                            else el.textContent = text;
                        } catch(e) {
                            el.textContent = text;
                        }
                        el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        try { document.execCommand('insertText', false, text); } catch(e) {}
                        return true;
                    }
                    """,
                        prompt,
                    )
                )
            except Exception:
                used = False
        if not used:
            try:
                input_el.fill(prompt)
                used = True
            except Exception:
                try:
                    input_el.click()
                    self._page.keyboard.type(prompt, delay=0)
                    used = True
                except Exception:
                    used = False
        if not used:
            try:
                input_el.focus()
                self._page.keyboard.down("Control")
                self._page.keyboard.press("V")
                self._page.keyboard.up("Control")
            except Exception as exc:
                raise CopilotBrowserError("Không nhập được prompt vào Copilot.") from exc
        time.sleep(0.2)

    def _submit_prompt(self, input_el, baseline_count: int) -> bool:
        if self._wait_for_send_ready() and self._click_send_button_native():
            return self._wait_for_submit_started(baseline_count)
        if self._click_send_button_native():
            return self._wait_for_submit_started(baseline_count)
        if self._click_send_button():
            logger.info("copilot_send_click:js_click_ok")
            return self._wait_for_submit_started(baseline_count)
        try:
            logger.info("copilot_send_click:enter_fallback_input")
            self._focus_chat_input(input_el)
            input_el.press("Enter")
            return self._wait_for_submit_started(baseline_count)
        except Exception:
            pass
        try:
            logger.info("copilot_send_click:enter_fallback_keyboard")
            self._focus_chat_input(input_el)
            self._page.keyboard.press("Enter")
            return self._wait_for_submit_started(baseline_count)
        except Exception:
            return False

    def _focus_chat_input(self, input_el) -> None:
        try:
            input_el.click()
        except Exception:
            pass
        try:
            input_el.evaluate("""
                el => {
                    const editable = el.matches?.('[contenteditable="true"], textarea, input')
                        ? el
                        : el.querySelector?.('[contenteditable="true"], textarea, input') || el;
                    editable.click?.();
                    editable.focus?.();
                }
                """)
        except Exception:
            pass

    def _wait_for_send_ready(self, timeout_s: float = SEND_READY_TIMEOUT_S) -> bool:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if self._send_button_ready():
                return True
            time.sleep(0.25)
        return False

    def _wait_for_submit_started(self, baseline_count: int, timeout_s: float = 5.0) -> bool:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            state = self._conversation_state()
            message_count = int(state.get("message_count") or 0)
            if message_count > baseline_count or bool(state.get("is_generating")):
                return True
            time.sleep(0.25)
        return False

    def _click_send_button_native(self) -> bool:
        try:
            button = self._page.query_selector(f"xpath={SEND_BUTTON_XPATH}")
            if button and button.is_visible() and button.is_enabled():
                logger.info("copilot_send_click:xpath_element_found")
                try:
                    button.click(timeout=3000)
                    logger.info("copilot_send_click:playwright_click_ok")
                    return True
                except Exception as exc:
                    logger.warning("copilot_send_click:playwright_click_failed error=%s", exc)
                box = button.bounding_box()
                if box:
                    self._page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                    self._page.mouse.down()
                    self._page.mouse.up()
                    logger.info("copilot_send_click:mouse_click_ok")
                    return True
        except Exception as exc:
            logger.warning("copilot_send_click:native_click_failed error=%s", exc)
        return False

    def _click_send_button(self) -> bool:
        try:
            return bool(
                self._page.evaluate(
                    """
                    (sendXPath) => {
                        const labels = ['send', 'submit'];
                        const stopLabels = ['stop responding', 'stop generating', 'cancel generating'];
                        function isVisible(el) {
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
                        }
                        function isEnabled(btn) {
                            return !(btn.disabled || btn.getAttribute('aria-disabled') === 'true' || btn.className.toString().toLowerCase().includes('disabled'));
                        }
                        function labelOf(btn) {
                            return `${btn.innerText || ''} ${btn.getAttribute('aria-label') || ''} ${btn.getAttribute('title') || ''} ${btn.getAttribute('data-testid') || ''}`.toLowerCase();
                        }
                        const xpathButton = document.evaluate(sendXPath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
                        if (xpathButton && isVisible(xpathButton) && isEnabled(xpathButton) && !stopLabels.some(label => labelOf(xpathButton).includes(label))) {
                            xpathButton.click();
                            return true;
                        }
                        const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
                        for (const btn of buttons) {
                            const text = labelOf(btn);
                            if (!isVisible(btn) || !isEnabled(btn)) continue;
                            if (stopLabels.some(label => text.includes(label))) continue;
                            if (labels.some(label => text.includes(label)) || btn.getAttribute('type') === 'submit') {
                                btn.click();
                                return true;
                            }
                        }
                        const active = document.activeElement;
                        const composer = active?.closest?.('form, [role="form"], [data-testid*="composer"], [class*="composer"], [class*="input"], [class*="chat"]');
                        const scopedButtons = Array.from((composer || document).querySelectorAll('button, [role="button"]'))
                            .filter(btn => isVisible(btn) && isEnabled(btn) && !stopLabels.some(label => labelOf(btn).includes(label)));
                        const iconButtons = scopedButtons.filter(btn => {
                            const text = labelOf(btn);
                            return !text.includes('attach') && !text.includes('upload') && !text.includes('image') && !text.includes('file') && !text.includes('photo');
                        });
                        const candidates = iconButtons.length ? iconButtons : scopedButtons;
                        if (candidates.length) {
                            candidates[candidates.length - 1].click();
                            return true;
                        }
                        return false;
                    }
                    """,
                    SEND_BUTTON_XPATH,
                )
            )
        except Exception:
            return False

    def _scroll_to_bottom(self) -> None:
        try:
            self._page.evaluate("""() => {
                // Scroll largest scrollable container to bottom
                var target = null, maxH = 0;
                document.querySelectorAll('*').forEach(function(el) {
                    var ch = el.clientHeight, sh = el.scrollHeight;
                    if (sh > ch && sh > 200) {
                        var s = window.getComputedStyle(el);
                        if (s.overflow === 'auto' || s.overflow === 'scroll' || s.overflowY === 'auto' || s.overflowY === 'scroll') {
                            if (sh > maxH) { maxH = sh; target = el; }
                        }
                    }
                });
                if (target) target.scrollTop = target.scrollHeight;
            }""")
        except Exception:
            pass

    def _wait_for_response(self, prompt: str, baseline_text: str, timeout_sec: int) -> str:
        deadline = time.time() + timeout_sec
        last_text = ""
        stable_since: float | None = None
        saw_change = False
        copy_baseline: int | None = None
        last_progress_at = time.time()
        while time.time() < deadline:
            self._scroll_to_bottom()
            state = self._conversation_state(prompt)
            text = str(state.get("last_bot_text") or "").strip()
            is_generating = bool(state.get("is_generating"))
            copy_count = int(state.get("copy_button_count") or 0)
            if copy_baseline is None:
                copy_baseline = copy_count
            if text and text != baseline_text:
                saw_change = True
                # Fast path: new copy button appeared → response complete
                if not is_generating and copy_count > copy_baseline and len(text) >= 10:
                    return text
                if text != last_text:
                    last_text = text
                    stable_since = time.time()
                    last_progress_at = time.time()
                elif stable_since and time.time() - stable_since >= 2.0 and not is_generating:
                    if len(text) >= 50 or ("{" in text and "}" in text):
                        return text
                    stable_since = None
            if time.time() - last_progress_at >= NO_PROGRESS_RESPONSE_TIMEOUT_S:
                logger.warning(
                    "copilot.browser.request profile=%s step=no_progress_timeout "
                    "elapsed=%.2fs saw_change=%s chars=%s",
                    self.user_data_dir,
                    time.time() - last_progress_at,
                    saw_change,
                    len(last_text or ""),
                )
                raise CopilotBrowserError("Copilot browser treo khi chờ phản hồi.")
            time.sleep(0.5)
        if saw_change and last_text:
            return last_text
        raise CopilotBrowserError("Copilot không trả phản hồi trong thời gian chờ.")

    def _conversation_state(self, prompt: str = "") -> dict[str, Any]:
        script = r"""
        (args) => {
            const promptLower = (args.prompt || '').toLowerCase().trim();
            const selectors = args.selectors || [];
            const generationMarkers = args.generationMarkers || [];
            const skipFragments = [
                'provide your feedback', 'type a message', 'new chat', 'new topic',
                'copilot is using', 'sign in', 'terms of use', 'privacy statement'
            ];
            function clean(text) {
                let t = (text || '').replace(/ /g, ' ').trim();
                if (t.startsWith('Copilot said:')) t = t.slice(13).trim();
                else if (t.startsWith('Copilot:')) t = t.slice(8).trim();
                const lines = t.split('\n').map(x => x.trim()).filter(Boolean);
                while (lines.length && ['Copilot', 'You'].includes(lines[0])) lines.shift();
                t = lines.join('\n').trim();
                for (const suffix of ['Generating response...', 'Generating response', 'Generating...']) {
                    if (t.endsWith(suffix)) t = t.slice(0, -suffix.length).trim();
                }
                for (const pat of ['show less', 'show more lines', 'show more', 'show full response']) {
                    if (t.toLowerCase().endsWith(pat)) t = t.slice(0, -pat.length).trim();
                }
                return t;
            }
            function isVisible(el) {
                if (!el) return false;
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
            }
            function textOf(el) { return clean(el?.innerText || el?.textContent || ''); }
            function isPromptText(text) {
                const lower = text.toLowerCase().trim();
                if (!lower || !promptLower) return false;
                return lower === promptLower || (lower.includes(promptLower) && lower.length < promptLower.length + 50);
            }
            function isUiText(text) {
                const lower = text.toLowerCase();
                if (!text || text.length < 2) return true;
                if (isPromptText(text)) return true;
                if (skipFragments.some(x => lower.includes(x))) return true;
                return false;
            }
            function scoreBot(el, text) {
                const attrs = [el.className, el.id, el.getAttribute('data-testid'), el.getAttribute('data-role'), el.getAttribute('aria-label')]
                    .map(x => String(x || '').toLowerCase()).join(' ');
                let score = 0;
                if (attrs.includes('assistant') || attrs.includes('bot') || attrs.includes('copilot')) score += 5;
                if (attrs.includes('user') || attrs.includes('human') || attrs.includes('prompt')) score -= 8;
                if (el.matches('article[role="article"], div[role="article"]')) score += 2;
                if (el.querySelector('.ac-textBlock, [class*="ac-text"], [class*="response"], [class*="message"]')) score += 1;
                if (text.length > 20) score += 1;
                return score;
            }
            const seen = new Set();
            const candidates = [];
            for (const selector of selectors) {
                for (const el of document.querySelectorAll(selector)) {
                    if (seen.has(el) || !isVisible(el)) continue;
                    seen.add(el);
                    const text = textOf(el);
                    if (isUiText(text)) continue;
                    candidates.push({ text, html: el.innerHTML || '', score: scoreBot(el, text) });
                }
            }
            const botCandidates = candidates.filter(x => x.score >= 0);
            const bestList = botCandidates.length ? botCandidates : candidates;
            const last = bestList.length ? bestList[bestList.length - 1] : null;
            const buttons = Array.from(document.querySelectorAll('button, [role="button"]')).filter(isVisible);
            const labels = buttons.map(el => (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').toLowerCase());
            const stopVisible = labels.some(t => generationMarkers.some(g => t.includes(g)));
            const textGenerating = last ? generationMarkers.some(g => last.text.toLowerCase().includes(g)) : false;
            // Find last Copy button — each response has one at its bottom
            const copyBtns = buttons.filter(b =>
                (b.innerText || b.getAttribute('aria-label') || '').toLowerCase().includes('copy')
            );
            const lastCopy = copyBtns.length ? copyBtns[copyBtns.length - 1] : null;
            const lastCopyKey = lastCopy ? (lastCopy.parentElement?.innerText || '').slice(0,30) + lastCopy.getBoundingClientRect().top : '';
            return {
                message_count: candidates.length,
                bot_candidate_count: botCandidates.length,
                last_bot_text: last ? last.text : '',
                last_bot_html: last ? last.html : '',
                is_generating: stopVisible || textGenerating,
                copy_button_count: copyBtns.length,
                last_copy_key: lastCopyKey,
            };
        }
        """
        try:
            state = self._page.evaluate(
                script,
                {
                    "prompt": prompt,
                    "selectors": BOT_RESPONSE_SELECTORS,
                    "generationMarkers": GENERATION_MARKERS,
                },
            )
            return state if isinstance(state, dict) else {}
        except Exception:
            return {}


def clean_response(response: str) -> str:
    text = str(response or "").replace("Copilot said:", "").strip()
    if text.startswith("Copilot"):
        lines = [line.strip() for line in text.splitlines()]
        text = "\n".join(line for line in lines if line and line != "Copilot")
    text = re.sub(r"\[\d+\]", "", text)

    text_lower = text.lower()
    for pattern in _RATE_LIMIT_PATTERNS:
        if pattern in text_lower:
            raise CopilotRateLimitError(f"Copilot rate limit detected: '{text[:120]}'")

    return text.strip()


def _default_profile_dir() -> str:
    env = os.environ.get("MK_STUDIO_COPILOT_PROFILE_DIR")
    if env:
        return env
    root = os.environ.get("MK_STUDIO_WORKSPACE_ROOT")
    if root:
        return str(Path(root) / "data" / "copilot_profile")
    return str(Path.home() / ".mk_studio" / "copilot_profile")


def _default_headless() -> bool:
    value = os.environ.get("MK_STUDIO_COPILOT_HEADLESS", "0").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _default_login_email() -> str:
    return os.environ.get("MK_STUDIO_COPILOT_EMAIL", "").strip()


def _default_login_password() -> str:
    return os.environ.get("MK_STUDIO_COPILOT_PASSWORD", "")
