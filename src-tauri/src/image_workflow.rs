use crate::process_util;
use anyhow::{anyhow, Result};
use base64::Engine;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::path::{Path, PathBuf};

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::RwLock;

fn reader_chapter_identity(url: &str) -> Option<(String, String)> {
    let parsed = reqwest::Url::parse(url).ok()?;
    let host = parsed.host_str()?;
    if !(host == "truyenggvn.com"
        || host.ends_with(".truyenggvn.com")
        || host == "truyenvua.com"
        || host.ends_with(".truyenvua.com"))
    {
        return None;
    }
    let regex = Regex::new(r"-(\d+)-chap-(\d+)\.html$").ok()?;
    let captures = regex.captures(parsed.path())?;
    Some((captures[1].to_string(), captures[2].to_string()))
}

fn is_chapter_image_path(url_path: &str, series: &str, chapter: &str) -> bool {
    let clean = url_path.trim_start_matches('/');
    let lower = clean.to_lowercase();
    // Loại thumbnail bìa/ebook, avatar bình luận, ảnh cover/thumb gợi ý
    if lower.contains("/ebook/")
        || lower.contains("/avatar/")
        || lower.contains("/cover/")
        || lower.contains("/thumb/")
    {
        return false;
    }
    let segments: Vec<&str> = clean.split('/').collect();
    let fname_lower = segments
        .last()
        .map(|s| s.to_lowercase())
        .unwrap_or_default();
    let has_series_name = fname_lower.starts_with(&format!("chap_{}-", series.to_lowercase()))
        || fname_lower.starts_with(&format!("chap_{}_", series.to_lowercase()));

    // Thư mục dạng số chương: "351", "fix1-351", "351.1"
    fn folder_is_chapter_like(folder: &str) -> bool {
        let f = folder.trim_start_matches("fix");
        let f = f.trim_start_matches('-');
        let head = f.split('.').next().unwrap_or(f);
        !head.is_empty() && head.chars().all(|c| c.is_ascii_digit())
    }

    if let Some(pos) = segments.iter().position(|&s| s == series) {
        if let Some(&folder) = segments.get(pos + 1) {
            if folder == chapter {
                return true;
            }
            if folder.ends_with(&format!("-{}", chapter)) {
                return true;
            }
            if let Some(int_part) = folder.split('.').next() {
                if int_part == chapter || int_part.ends_with(&format!("-{}", chapter)) {
                    return true;
                }
            }
            // Folder mang số chương KHÁC: từ chối ở lớp chặt (lớp nới lỏng xử lý sau nếu cả trang rỗng)
            if folder_is_chapter_like(folder) {
                return false;
            }
        }
        // Folder không mang số chương -> nhận theo tên file chuẩn của series
        return has_series_name;
    }
    // Không có segment series (CDN thư mục ngày img.truyenvua.com/{date}/chap_{series}-...)
    has_series_name
}

pub(crate) fn increment_chapter_url(url: &str) -> Option<String> {
    let regex = Regex::new(r"(?i)(?:_|/|chap(?:ter)?[-_/]?)(\d+)(?:\.html)?$").ok()?;
    let captures = regex.captures(url)?;
    let number = captures.get(1)?;
    let next = number.as_str().parse::<u64>().ok()?.checked_add(1)?;
    Some(format!(
        "{}{}{}",
        &url[..number.start()],
        next,
        &url[number.end()..]
    ))
}

/// Kích thước dự phòng khi không đọc được dimension thật của ảnh.
pub const FALLBACK_IMAGE_WIDTH: u32 = 800;
pub const FALLBACK_IMAGE_HEIGHT: u32 = 1200;

/// Cào ảnh qua Tauri Webview ẩn cho các trang SPA/WAF phức tạp (comix.to, v.v.)
pub async fn scrape_via_hidden_webview(
    app_handle: &tauri::AppHandle,
    url: &str,
    api_token: &str,
    api_base_url: &str,
    scraper_tasks: Arc<
        tokio::sync::Mutex<
            std::collections::HashMap<
                String,
                tokio::sync::oneshot::Sender<crate::http_server::ScraperCallbackPayload>,
            >,
        >,
    >,
    timeout_secs: u64,
) -> Result<(Vec<String>, Option<String>)> {
    let task_id = uuid::Uuid::new_v4().to_string();
    let label = format!("scraper_{}", task_id.replace('-', ""));

    let (tx, rx) = tokio::sync::oneshot::channel::<crate::http_server::ScraperCallbackPayload>();
    {
        let mut map = scraper_tasks.lock().await;
        map.insert(task_id.clone(), tx);
    }

    // Tạo init script hook fetch / XMLHttpRequest / canvas / DOM
    let hook_js = format!(
        r##"
        (function() {{
            const TASK_ID = "{task_id}";
            const API_TOKEN = "{api_token}";
            let reported = false;

            function sendResult(imageUrls, nextUrl, errorMsg) {{
                if (reported) return;
                reported = true;
                try {{
                    fetch("{api_base_url}/workflows/download-crop/scraper-callback", {{
                        method: "POST",
                        headers: {{
                            "Content-Type": "application/json",
                            "x-mk-token": API_TOKEN
                        }},
                        body: JSON.stringify({{
                            task_id: TASK_ID,
                            image_urls: imageUrls || [],
                            next_url: nextUrl || null,
                            error: errorMsg || null
                        }})
                    }}).catch(e => console.error("Scraper callback failed:", e));
                }} catch (e) {{
                    console.error("sendResult error:", e);
                }}
            }}

            // 1. Hook fetch API responses
            const origFetch = window.fetch;
            window.fetch = async function(...args) {{
                const res = await origFetch.apply(this, args);
                try {{
                    const clone = res.clone();
                    const urlStr = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url ? args[0].url : "");
                    if (urlStr.includes("/api/v1/chapters/") || urlStr.includes("/chapter")) {{
                        clone.json().then(data => {{
                            const chapter = data.result || data.chapter || data.data || data;
                            if (chapter && Array.isArray(chapter.images) && chapter.images.length > 0) {{
                                const imgs = chapter.images.map(img => typeof img === "string" ? img : (img.url || img.src || ""));
                                sendResult(imgs.filter(Boolean), null, null);
                            }}
                        }}).catch(() => {{}});
                    }}
                }} catch (e) {{}}
                return res;
            }};

            // 2. Định kỳ kiểm tra thẻ <img> / <canvas> trong trang reader
            let checkCount = 0;
            const interval = setInterval(() => {{
                checkCount++;
                const imgs = Array.from(document.querySelectorAll("img")).map(i => i.src || i.getAttribute("data-src")).filter(s => s && s.startsWith("http") && !s.includes("icon") && !s.includes("logo") && !s.includes("avatar"));
                if (imgs.length >= 3) {{
                    clearInterval(interval);
                    // Tìm link next
                    let nextLink = null;
                    const nextEl = document.querySelector("#next-chapter, .next_chapter a, a[rel='next']");
                    if (nextEl && nextEl.href && !nextEl.href.includes("javascript:")) {{
                        nextLink = nextEl.href;
                    }}
                    sendResult(imgs, nextLink, null);
                }}
                if (checkCount > 40) {{
                    clearInterval(interval);
                }}
            }}, 500);
        }})();
        "##,
        task_id = task_id,
        api_token = api_token
    );

    // Mở webview ẩn
    let target_url: tauri::WebviewUrl = tauri::WebviewUrl::External(
        url.parse()
            .map_err(|e| anyhow!("URL không hợp lệ: {}", e))?,
    );
    let builder = tauri::WebviewWindowBuilder::new(app_handle, &label, target_url)
        .title("Scraper Engine")
        .visible(false)
        .initialization_script(&hook_js);

    let win = builder
        .build()
        .map_err(|e| anyhow!("Không thể khởi tạo Webview ẩn: {}", e))?;

    // Chờ kết quả từ oneshot channel với timeout
    let wait_res = tokio::time::timeout(Duration::from_secs(timeout_secs), rx).await;

    // Dọn dẹp webview ẩn ngay lập tức
    let _ = win.destroy();

    match wait_res {
        Ok(Ok(payload)) => {
            if let Some(err) = payload.error {
                return Err(anyhow!("Lỗi từ scraper webview: {}", err));
            }
            if payload.image_urls.is_empty() {
                return Err(anyhow!("Không tìm thấy ảnh nào qua webview"));
            }
            Ok((payload.image_urls, payload.next_url))
        }
        Ok(Err(_)) => Err(anyhow!("Kênh truyền dữ liệu scraper bị ngắt")),
        Err(_) => Err(anyhow!("Quá thời gian chờ tải trang ({timeout_secs}s)")),
    }
}

/// Mở và decode ảnh robust tự động dò định dạng dựa trên magic bytes (xử lý WebP đuôi .jpg, v.v.).
pub fn open_image_robust(path: &Path) -> Result<image::DynamicImage> {
    let reader = image::ImageReader::open(path)
        .map_err(|e| anyhow!("Không thể mở file {:?}: {}", path, e))?
        .with_guessed_format()
        .map_err(|e| anyhow!("Không đoán được định dạng ảnh {:?}: {}", path, e))?;
    reader
        .decode()
        .map_err(|e| anyhow!("Lỗi decode ảnh {:?}: {}", path, e))
}

/// Đọc kích thước ảnh robust tự động dò định dạng từ magic bytes mà không cần giải mã toàn bộ ảnh.
pub fn probe_image_dimensions_robust(path: &Path) -> Result<(u32, u32)> {
    let reader = image::ImageReader::open(path)
        .map_err(|e| anyhow!("Không thể mở file {:?}: {}", path, e))?
        .with_guessed_format()
        .map_err(|e| anyhow!("Không đoán được định dạng ảnh {:?}: {}", path, e))?;
    reader
        .into_dimensions()
        .map_err(|e| anyhow!("Lỗi probe kích thước ảnh {:?}: {}", path, e))
}

/// Đọc kích thước ảnh thật từ header file (nhanh, không decode toàn bộ).
/// Luôn dùng with_guessed_format để xử lý file WebP có đuôi .jpg.
/// Trả về None nếu file hỏng / không phải ảnh hợp lệ.
pub fn probe_image_dimensions(path: &Path) -> Option<(u32, u32)> {
    probe_image_dimensions_robust(path).ok()
}

/// Chạy ffmpeg với timeout và kiểm tra exit code, trả về lỗi rõ ràng thay vì nuốt im lặng.
#[allow(dead_code)]
fn run_ffmpeg_with_timeout(ffmpeg_bin: &str, args: &[&str], timeout: Duration) -> Result<()> {
    let mut child = process_util::std_cmd(ffmpeg_bin)
        .args(args)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| anyhow!("Không chạy được ffmpeg ({}): {}", ffmpeg_bin, e))?;
    let started = std::time::Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let output = child
                    .wait_with_output()
                    .map_err(|e| anyhow!("Không đọc được output ffmpeg: {}", e))?;
                if !status.success() {
                    let stderr = String::from_utf8_lossy(&output.stderr);
                    let last_line = stderr
                        .lines()
                        .rev()
                        .find(|l| !l.trim().is_empty())
                        .unwrap_or("");
                    return Err(anyhow!(
                        "ffmpeg thất bại (code {:?}): {}",
                        status.code(),
                        last_line
                    ));
                }
                return Ok(());
            }
            Ok(None) => {
                if started.elapsed() > timeout {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(anyhow!("ffmpeg vượt thời gian chờ {}s", timeout.as_secs()));
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(e) => {
                return Err(anyhow!("Lỗi khi chờ ffmpeg: {}", e));
            }
        }
    }
}

/// Frame đã cắt kèm dimension thật của output.
#[derive(Debug, Clone)]
pub struct CroppedFrame {
    pub path: PathBuf,
    pub width: u32,
    pub height: u32,
}

/// Kiểm tra nhanh magic bytes: chỉ chấp nhận JPEG / PNG / WebP / GIF / AVIF.
/// Lọc bỏ trang HTML lỗi (403, hotlink protection) trước đây bị lưu thành .jpg hỏng.
pub(crate) fn supported_image_extension(bytes: &[u8]) -> Option<&'static str> {
    if bytes.len() < 12 {
        return None;
    }
    // JPEG: FF D8 FF
    if bytes[0] == 0xFF && bytes[1] == 0xD8 && bytes[2] == 0xFF {
        return Some("jpg");
    }
    // PNG: 89 50 4E 47 0D 0A 1A 0A
    if bytes.starts_with(&[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A]) {
        return Some("png");
    }
    // WebP: "RIFF"...."WEBP"
    if bytes.starts_with(b"RIFF") && &bytes[8..12] == b"WEBP" {
        return Some("webp");
    }
    // GIF: GIF87a / GIF89a
    if bytes.starts_with(b"GIF87a") || bytes.starts_with(b"GIF89a") {
        return Some("gif");
    }
    // AVIF: ....ftypavif / avis / mif1
    if bytes.len() >= 16
        && &bytes[4..8] == b"ftyp"
        && (&bytes[8..12] == b"avif" || &bytes[8..12] == b"avis" || &bytes[8..12] == b"mif1")
    {
        return Some("avif");
    }
    None
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DownloadCropFile {
    pub index: usize,
    pub name: String,
    pub path: String,
    pub asset_url: String,
    pub width: u32,
    pub height: u32,
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct DownloadCropDraft {
    pub cuts: Vec<f64>,
    pub excluded_sections: Vec<usize>,
    #[serde(default)]
    pub manual_kept_ranges: Vec<Value>,
    pub blur_areas: Vec<Value>,
    #[serde(default)]
    pub blur_radius: f64,
    #[serde(default = "default_preview_zoom")]
    pub preview_zoom: f64,
    #[serde(default = "default_step")]
    pub step: String,
    pub finalize_mode: Option<String>,
    pub save_dir: Option<String>,
    pub project_name: Option<String>,
    pub project_path: Option<String>,
    #[serde(default)]
    pub last_edited_y: Option<f64>,
    #[serde(default)]
    pub scroll_top: Option<f64>,
    pub updated_at: Option<String>,
}
fn default_preview_zoom() -> f64 {
    0.20
}
fn default_step() -> String {
    "crop".to_string()
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct DownloadProgressInfo {
    pub phase: Option<String>,
    pub chapter_current: Option<usize>,
    pub chapter_total: Option<usize>,
    pub image_current: Option<usize>,
    pub image_total: Option<usize>,
    pub message: Option<String>,
    pub percent: Option<f64>,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadCropSessionData {
    pub session_id: String,
    pub status: String,
    pub launch_origin: String,
    pub series_id: Option<String>,
    pub has_open_project: bool,
    pub project_path: Option<String>,
    pub download_dir: String,
    pub cropped_dir: String,
    pub downloaded_files: Vec<DownloadCropFile>,
    /// Đổi khi nạp lại bộ ảnh; không đổi khi người dùng duyệt watermark.
    #[serde(default = "new_input_revision")]
    pub input_revision: String,
    pub cropped_files: Vec<DownloadCropFile>,
    pub downloaded_count: usize,
    pub cropped_count: usize,
    pub stitched_width: u32,
    pub stitched_height: u32,
    pub error: Option<String>,
    pub crop_draft: Option<DownloadCropDraft>,
    pub download_progress: Option<DownloadProgressInfo>,
    pub source_dir: Option<String>,
    pub next_url: Option<String>,
    /// Đã quét và làm sạch watermark/logo trên file ảnh gốc chưa
    #[serde(default)]
    pub watermarks_cleaned: bool,
    /// Số file ảnh đang có trong thư mục nguồn tại lần kiểm tra gần nhất.
    #[serde(default)]
    pub disk_file_count: Option<usize>,
    /// true khi danh sách file trong phiên không còn khớp thư mục (bị xoá/đổi tên).
    #[serde(default)]
    pub files_stale: bool,
    /// Vùng watermark/credit phát hiện được nhưng CHƯA xoá; chỉ inpaint lúc lưu/xuất.
    #[serde(default)]
    pub watermark_boxes: Vec<WatermarkBoxMark>,
    /// Đã quét xong watermark cho toàn bộ file hiện tại chưa (kể cả khi không có vùng nào).
    /// Khác `watermarks_cleaned`: quét xong ≠ đã xoá.
    #[serde(default)]
    pub watermarks_scanned: bool,
    /// Các file đã OCR xong trong lần quét watermark — cho phép quét tiếp khi bị gián đoạn
    /// thay vì chạy lại từ đầu với thư mục hàng chục nghìn ảnh.
    #[serde(default)]
    pub watermark_scanned_files: Vec<String>,
    /// Kết quả của lần quét lại TỪ ĐẦU (force). Giữ riêng để không đụng vào box đã duyệt
    /// cho tới khi quét xong toàn bộ — nếu gián đoạn, kết quả cũ vẫn nguyên vẹn.
    #[serde(default)]
    pub watermark_rescan_boxes: Vec<WatermarkBoxMark>,
    #[serde(default)]
    pub watermark_rescan_files: Vec<String>,
    /// Unix seconds — cập nhật mỗi lần mutate, dùng cho sort + phát hiện busy treo.
    #[serde(default)]
    pub updated_at: u64,
}

/// Một vùng watermark/credit chờ xoá (toạ độ 0..1000 theo ảnh nguồn).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatermarkBoxMark {
    pub file: String,
    pub box_2d: [u32; 4],
    /// Box từng đoạn chữ để inpaint bám viền chữ; rỗng = xoá nguyên box_2d.
    #[serde(default)]
    pub mask_boxes: Vec<[u32; 4]>,
    /// Đường viền bám chữ (0..10000) để preview vẽ khung.
    #[serde(default)]
    pub polygon: Vec<[u32; 2]>,
    /// Người dùng bấm X để bỏ qua vùng này.
    #[serde(default)]
    pub skipped: bool,
}
/// Session mặc định (một nguồn duy nhất thay vì lặp literal "C:\\MK_Studio\\..." ở nhiều nơi).
pub fn default_session(id: &str, launch_origin: Option<&str>) -> DownloadCropSessionData {
    DownloadCropSessionData {
        session_id: id.to_string(),
        status: "idle".to_string(),
        launch_origin: launch_origin.unwrap_or("start_screen").to_string(),
        series_id: None,
        has_open_project: true,
        project_path: None,
        download_dir: dirs::download_dir()
            .map(|p| p.join("MK_Studio").to_string_lossy().to_string())
            .unwrap_or_else(|| "C:\\MK_Studio\\Downloads".to_string()),
        cropped_dir: dirs::download_dir()
            .map(|p| {
                p.join("MK_Studio")
                    .join("Cropped")
                    .to_string_lossy()
                    .to_string()
            })
            .unwrap_or_else(|| "C:\\MK_Studio\\Cropped".to_string()),
        downloaded_files: Vec::new(),
        input_revision: new_input_revision(),
        cropped_files: Vec::new(),
        downloaded_count: 0,
        cropped_count: 0,
        stitched_width: FALLBACK_IMAGE_WIDTH,
        stitched_height: 0,
        error: None,
        crop_draft: None,
        download_progress: None,
        source_dir: None,
        next_url: None,
        watermarks_cleaned: false,
        disk_file_count: None,
        files_stale: false,
        watermark_boxes: Vec::new(),
        watermarks_scanned: false,
        watermark_scanned_files: Vec::new(),
        watermark_rescan_boxes: Vec::new(),
        watermark_rescan_files: Vec::new(),
        updated_at: 0,
    }
}
fn new_input_revision() -> String {
    uuid::Uuid::new_v4().to_string()
}

impl DownloadCropSessionData {
    fn prune_watermark_inputs(&mut self) {
        let paths: std::collections::HashSet<&str> = self
            .downloaded_files
            .iter()
            .map(|file| file.path.as_str())
            .collect();
        self.watermark_boxes.retain(|mark| paths.contains(mark.file.as_str()));
        self.watermark_rescan_boxes.retain(|mark| paths.contains(mark.file.as_str()));
        for scanned in [&mut self.watermark_scanned_files, &mut self.watermark_rescan_files] {
            let mut seen = std::collections::HashSet::new();
            scanned.retain(|path| paths.contains(path.as_str()) && seen.insert(path.clone()));
        }
    }

    /// Nạp lại dù cùng đường dẫn cũng phải vô hiệu hoá kết quả async đang chạy.
    pub fn invalidate_watermark_inputs(&mut self) {
        self.input_revision = new_input_revision();
        self.prune_watermark_inputs();
        self.watermark_rescan_boxes.clear();
        self.watermark_rescan_files.clear();
        self.watermarks_cleaned = false;
        self.watermarks_scanned = !self.downloaded_files.is_empty()
            && self.watermark_scanned_files.len() == self.downloaded_files.len();
    }
}

fn now_unix_secs() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

/// So tên file trong phiên với thư mục nguồn. Chỉ đọc tên (không đọc ảnh), để phát hiện
/// ảnh bị xoá/đổi tên sau khi phiên được lưu — tránh cắt/xuất từ danh sách cũ.
fn refresh_file_staleness(data: &mut DownloadCropSessionData) {
    let dir = data
        .source_dir
        .as_deref()
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            data.downloaded_files
                .first()
                .and_then(|f| Path::new(&f.path).parent().map(Path::to_path_buf))
        });
    let Some(dir) = dir else { return };
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return;
    };
    let disk: std::collections::HashSet<String> = entries
        .flatten()
        .filter(|e| e.path().is_file())
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            let ext = Path::new(&name)
                .extension()
                .and_then(|x| x.to_str())
                .unwrap_or("")
                .to_lowercase();
            matches!(ext.as_str(), "jpg" | "jpeg" | "png" | "webp").then_some(name)
        })
        .collect();
    data.disk_file_count = Some(disk.len());
    data.files_stale = data.downloaded_files.iter().any(|f| {
        Path::new(&f.path)
            .file_name()
            .and_then(|n| n.to_str())
            .map(|n| !disk.contains(n))
            .unwrap_or(true)
    });
}
pub struct ImageWorkflowService {
    sessions: Arc<RwLock<HashMap<String, DownloadCropSessionData>>>,
    cancel_flags: Arc<RwLock<HashMap<String, Arc<AtomicBool>>>>,
    base_dir: PathBuf,
    app_handle: Arc<RwLock<Option<tauri::AppHandle>>>,
    api_token: Arc<RwLock<Option<String>>>,
    api_base_url: Arc<RwLock<Option<String>>>,
}

fn is_cancelled(flag: Option<&AtomicBool>) -> bool {
    flag.is_some_and(|f| f.load(Ordering::Relaxed))
}

/// Session id được ghép trực tiếp thành tên thư mục con dưới `base_dir`. Nếu id chứa
/// `/`, `\`, `..`, `:` hoặc ký tự lạ thì có thể ghi/xoá ra ngoài thư mục session
/// (path traversal) — nên chỉ chấp nhận ASCII alphanumeric, `_`, `-`, độ dài 1..=100.
fn is_valid_session_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 100
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

fn save_rgb_jpeg_buffered(img: &image::RgbImage, path: &Path) -> Result<()> {
    let file = std::fs::File::create(path)?;
    let mut writer = std::io::BufWriter::with_capacity(128 * 1024, file);
    use std::io::Write;
    img.write_to(&mut writer, image::ImageFormat::Jpeg)
        .map_err(|e| anyhow!("Lỗi encode JPEG {:?}: {}", path, e))?;
    writer.flush()?;
    Ok(())
}

impl ImageWorkflowService {
    pub fn new(app_data_dir: &Path) -> std::io::Result<Self> {
        let base_dir = app_data_dir
            .join("data")
            .join("tool_sessions")
            .join("download_crop");
        std::fs::create_dir_all(&base_dir)?;
        Ok(Self {
            sessions: Arc::new(RwLock::new(HashMap::new())),
            cancel_flags: Arc::new(RwLock::new(HashMap::new())),
            base_dir,
            app_handle: Arc::new(RwLock::new(None)),
            api_token: Arc::new(RwLock::new(None)),
            api_base_url: Arc::new(RwLock::new(None)),
        })
    }
    #[cfg(test)]
    pub(crate) fn new_for_tests(base_dir: PathBuf) -> Self {
        std::fs::create_dir_all(&base_dir).unwrap();
        Self {
            sessions: Arc::new(RwLock::new(HashMap::new())),
            cancel_flags: Arc::new(RwLock::new(HashMap::new())),
            base_dir,
            app_handle: Arc::new(RwLock::new(None)),
            api_token: Arc::new(RwLock::new(None)),
            api_base_url: Arc::new(RwLock::new(None)),
        }
    }

    /// Đặt lại cờ hủy cho session trước khi bắt đầu một tác vụ dài (cắt ảnh / gợi ý).
    pub async fn reset_cancel_flag(&self, id: &str) -> Arc<AtomicBool> {
        let mut flags = self.cancel_flags.write().await;
        let flag = flags
            .entry(id.to_string())
            .or_insert_with(|| Arc::new(AtomicBool::new(false)));
        flag.store(false, Ordering::SeqCst);
        Arc::clone(flag)
    }

    /// Kích hoạt cờ hủy để dừng sớm các worker Rayon/blocking đang chạy cho session.
    pub async fn trigger_cancel(&self, id: &str) {
        let mut flags = self.cancel_flags.write().await;
        let flag = flags
            .entry(id.to_string())
            .or_insert_with(|| Arc::new(AtomicBool::new(true)));
        flag.store(true, Ordering::SeqCst);
    }

    pub async fn set_app_context(
        &self,
        app_handle: tauri::AppHandle,
        api_token: String,
        api_base_url: String,
    ) {
        let mut h = self.app_handle.write().await;
        *h = Some(app_handle);
        let mut t = self.api_token.write().await;
        *t = Some(api_token);
        let mut base_url = self.api_base_url.write().await;
        *base_url = Some(api_base_url);
    }
    /// Trả None nếu session id không hợp lệ (path traversal) — mọi thao tác file phía dưới
    /// coi None như no-op thay vì chạm vào đường dẫn ngoài `base_dir`.
    fn session_dir(&self, session_id: &str) -> Option<PathBuf> {
        if !is_valid_session_id(session_id) {
            log::warn!(
                "Bỏ qua session id không hợp lệ (nghi path traversal): {:?}",
                session_id
            );
            return None;
        }
        Some(self.base_dir.join(session_id))
    }
    fn session_file(&self, session_id: &str) -> Option<PathBuf> {
        self.session_dir(session_id)
            .map(|dir| dir.join("session.json"))
    }
    /// Kiểm tra đường dẫn đã resolve vẫn nằm trong `base_dir` (chống symlink/..).
    fn is_within_base(&self, path: &Path) -> bool {
        let Ok(base) = std::fs::canonicalize(&self.base_dir) else {
            return false;
        };
        let Ok(target) = std::fs::canonicalize(path) else {
            return false;
        };
        target.starts_with(&base)
    }
    pub fn save_session_to_disk(&self, session: &DownloadCropSessionData) {
        let Some(dir) = self.session_dir(&session.session_id) else {
            return;
        };
        if std::fs::create_dir_all(&dir).is_err() || !self.is_within_base(&dir) {
            return;
        }
        let file = dir.join("session.json");
        if let Ok(json_str) = serde_json::to_string_pretty(session) {
            let _ = std::fs::write(file, json_str);
        }
    }
    pub fn load_session_from_disk(&self, session_id: &str) -> Option<DownloadCropSessionData> {
        let file = self.session_file(session_id)?;
        if file.exists() && self.is_within_base(&file) {
            if let Ok(content) = std::fs::read_to_string(file) {
                if let Ok(mut data) = serde_json::from_str::<DownloadCropSessionData>(&content) {
                    // Tự động phục hồi giải phóng trạng thái busy khi load lại từ disk sau restart/crash
                    if matches!(
                        data.status.as_str(),
                        "cropping" | "finalizing" | "downloading"
                    ) {
                        data.status = "idle".to_string();
                    }

                    // Đọc lại JSON là đủ: kích thước đã lưu từ lần nạp thư mục. Chỉ probe file
                    // thiếu metadata; probe toàn bộ ở đây làm mở phiên 300 ảnh trên ổ mạng quá 30s.
                    if !data.downloaded_files.is_empty() {
                        let mut total_h = 0u32;
                        let mut max_w = 0u32;
                        for f in &mut data.downloaded_files {
                            if f.width == 0 || f.height == 0 {
                                if let Ok((w, h)) =
                                    probe_image_dimensions_robust(Path::new(&f.path))
                                {
                                    f.width = w;
                                    f.height = h;
                                }
                            }
                            max_w = max_w.max(f.width);
                            total_h += f.height;
                        }
                        if total_h > 0 {
                            data.stitched_width = max_w;
                            data.stitched_height = total_h;
                        }
                    }

                    data.prune_watermark_inputs();
                    refresh_file_staleness(&mut data);

                    return Some(data);
                }
            }
        }
        None
    }
    pub async fn get_or_create_session(
        &self,
        id: &str,
        launch_origin: Option<&str>,
    ) -> DownloadCropSessionData {
        // id không hợp lệ: không đọc/ghi đĩa, không cache — chỉ trả session tạm trong RAM.
        if !is_valid_session_id(id) {
            log::warn!(
                "Từ chối tạo session với id không hợp lệ (nghi path traversal): {:?}",
                id
            );
            return default_session(id, launch_origin);
        }
        let mut map = self.sessions.write().await;
        if let Some(s) = map.get(id) {
            return s.clone();
        }
        // Đọc từ file disk session.json nếu có lưu trước đó
        if let Some(disk_session) = self.load_session_from_disk(id) {
            map.insert(id.to_string(), disk_session.clone());
            return disk_session;
        }
        let new_session = default_session(id, launch_origin);
        self.save_session_to_disk(&new_session);
        map.insert(id.to_string(), new_session.clone());
        new_session
    }
    /// Xóa session khỏi memory + disk (GC).
    pub async fn delete_session(&self, id: &str) -> bool {
        let mut map = self.sessions.write().await;
        let existed_mem = map.remove(id).is_some();
        let Some(dir) = self.session_dir(id) else {
            return existed_mem;
        };
        // Chỉ xoá khi thư mục thật sự nằm trong base_dir (chặn symlink/.. thoát ra ngoài).
        let existed_disk = dir.exists() && self.is_within_base(&dir);
        if existed_disk {
            let _ = std::fs::remove_dir_all(&dir);
        }
        existed_mem || existed_disk
    }
    /// Đánh dấu bắt đầu thao tác độc quyền (crop/finalize/download).
    /// Trả về (session_đã_đánh_dấu_bận, trạng_trạng_trước_đó) — dùng để khôi phục nếu lỗi.
    pub async fn begin_exclusive_operation(
        &self,
        id: &str,
        busy_status: &str,
    ) -> Result<(DownloadCropSessionData, String), String> {
        if !is_valid_session_id(id) {
            return Err("Session ID không hợp lệ".to_string());
        }
        let mut map = self.sessions.write().await;
        let session = match map.get_mut(id) {
            Some(s) => s,
            None => {
                // Chưa trong memory: thử disk, rồi tạo mới (giống get_or_create nhưng giữ lock)
                if let Some(disk_session) = self.load_session_from_disk(id) {
                    map.insert(id.to_string(), disk_session);
                    map.get_mut(id).expect("vừa insert")
                } else {
                    let ns = default_session(id, None);
                    self.save_session_to_disk(&ns);
                    map.insert(id.to_string(), ns);
                    map.get_mut(id).expect("vừa insert")
                }
            }
        };
        // Busy state có thể kẹt sau crash hoặc request trước: tự động phục hồi nếu quá 10 giây
        let stale_busy = now_unix_secs().saturating_sub(session.updated_at) > 10;
        let is_busy = matches!(
            session.status.as_str(),
            "cropping" | "finalizing" | "downloading"
        );
        if is_busy && !stale_busy {
            return Err(format!(
                "Phiên đang xử lý tác vụ khác ({}), vui lòng đợi.",
                session.status
            ));
        }
        let prev_status = session.status.clone();
        session.status = busy_status.to_string();
        session.updated_at = now_unix_secs();
        Ok((session.clone(), prev_status))
    }
    fn commit_session_update<F>(&self, session: &mut DownloadCropSessionData, f: F)
    where
        F: FnOnce(&mut DownloadCropSessionData),
    {
        let old_files = session.downloaded_files.clone();
        let old_revision = session.input_revision.clone();
        f(session);
        if old_files != session.downloaded_files && old_revision == session.input_revision {
            session.invalidate_watermark_inputs();
        }
        session.prune_watermark_inputs();
        session.updated_at = now_unix_secs();
        self.save_session_to_disk(session);
    }

    pub async fn update_session<F>(&self, id: &str, f: F) -> Option<DownloadCropSessionData>
    where
        F: FnOnce(&mut DownloadCropSessionData),
    {
        if !is_valid_session_id(id) {
            return None;
        }
        let mut map = self.sessions.write().await;
        if !map.contains_key(id) {
            map.insert(id.to_string(), self.load_session_from_disk(id)?);
        }
        let session = map.get_mut(id)?;
        self.commit_session_update(session, f);
        Some(session.clone())
    }

    /// Chỉ commit vào đúng phiên/bộ ảnh đã bắt đầu tác vụ. Không tạo hoặc nạp lại
    /// session đã bị xoá; kiểm tra và ghi đĩa cùng nằm trong một write lock.
    pub async fn update_session_if_inputs_match<F>(
        &self,
        expected: &DownloadCropSessionData,
        f: F,
    ) -> Option<DownloadCropSessionData>
    where
        F: FnOnce(&mut DownloadCropSessionData),
    {
        let mut map = self.sessions.write().await;
        let session = map.get_mut(&expected.session_id)?;
        if session.input_revision != expected.input_revision
            || session.downloaded_files != expected.downloaded_files
        {
            return None;
        }
        self.commit_session_update(session, f);
        Some(session.clone())
    }

    pub async fn get_session(&self, id: &str) -> Option<DownloadCropSessionData> {
        if !is_valid_session_id(id) {
            return None;
        }
        let mut map = self.sessions.write().await;
        if !map.contains_key(id) {
            map.insert(id.to_string(), self.load_session_from_disk(id)?);
        }
        map.get(id).cloned()
    }
    pub(crate) async fn has_review_inputs(&self, id: &str, revision: &str) -> bool {
        self.sessions.read().await.get(id).is_some_and(|session| {
            session.input_revision == revision && !session.files_stale
        })
    }

    pub async fn list_sessions(&self) -> Vec<DownloadCropSessionData> {
        let mut results = Vec::new();
        if let Ok(entries) = std::fs::read_dir(&self.base_dir) {
            for entry in entries.flatten() {
                if entry.path().is_dir() {
                    let file = entry.path().join("session.json");
                    if file.exists() {
                        if let Ok(content) = std::fs::read_to_string(file) {
                            if let Ok(data) =
                                serde_json::from_str::<DownloadCropSessionData>(&content)
                            {
                                results.push(data);
                            }
                        }
                    }
                }
            }
        }
        // Mới nhất lên đầu (theo updated_at thật, không sort theo UUID ngẫu nhiên)
        results.sort_by(|a, b| {
            b.updated_at
                .cmp(&a.updated_at)
                .then_with(|| b.session_id.cmp(&a.session_id))
        });
        results
    }
    pub fn compute_row_means_gray(img_path: &Path) -> Option<Vec<f32>> {
        let img = open_image_robust(img_path).ok()?.to_luma8();
        let (w, h) = img.dimensions();
        if w == 0 || h == 0 {
            return None;
        }

        let raw = img.as_raw();
        let width = w as usize;
        let mut row_means = Vec::with_capacity(h as usize);
        for row in raw.chunks_exact(width) {
            let sum: u64 = row.iter().map(|&px| px as u64).sum();
            row_means.push(sum as f32 / width as f32);
        }
        Some(row_means)
    }

    fn compute_solid_rows_rgb(img_path: &Path) -> Option<Vec<Option<u8>>> {
        let img = open_image_robust(img_path).ok()?.to_rgb8();
        let (w, h) = img.dimensions();
        if w == 0 || h == 0 {
            return None;
        }
        Some(
            img.as_raw()
                .chunks_exact(w as usize * 3)
                .map(|row| {
                    // Trắng: 100% pixel trên hàng đều có mọi kênh >= 240 (dung sai nén JPEG 240..255)
                    // Đen: 100% pixel trên hàng đều có mọi kênh <= 15 (dung sai nén JPEG 0..15)
                    if row.iter().all(|&channel| channel >= 240) {
                        Some(255)
                    } else if row.iter().all(|&channel| channel <= 15) {
                        Some(0)
                    } else {
                        None
                    }
                })
                .collect(),
        )
    }

    pub fn detect_background_color_type(row_means: &[f32]) -> bool {
        // Trả về true nếu là dark theme, false nếu là light theme (khớp 100% v1)
        if row_means.is_empty() {
            return false;
        }
        let mut has_light_gap = false;
        let mut consecutive = 0;
        for &rm in row_means {
            if rm >= 240.0 {
                consecutive += 1;
                if consecutive >= 10 {
                    has_light_gap = true;
                    break;
                }
            } else {
                consecutive = 0;
            }
        }
        if has_light_gap {
            return false;
        }
        let avg: f32 = row_means.iter().sum::<f32>() / (row_means.len() as f32);
        avg < 80.0
    }

    pub fn bridge_small_holes(
        row_means: &[f32],
        is_gap: &mut [bool],
        max_hole_len: usize,
        is_dark: bool,
    ) {
        let n = is_gap.len();
        let mut y = 0;
        while y < n {
            if is_gap[y] {
                y += 1;
                continue;
            }
            let start = y;
            while y < n && !is_gap[y] {
                y += 1;
            }
            let end = y;
            if start > 0 || end < n {
                let run_len = end - start;
                if run_len <= max_hole_len {
                    let hole_means = &row_means[start..end];
                    if !is_dark {
                        let min_val = hole_means.iter().copied().fold(255.0f32, f32::min);
                        if min_val > 244.0 {
                            for i in start..end {
                                is_gap[i] = true;
                            }
                        }
                    } else {
                        let max_val = hole_means.iter().copied().fold(0.0f32, f32::max);
                        if max_val < 20.0 {
                            for i in start..end {
                                is_gap[i] = true;
                            }
                        }
                    }
                }
            }
        }
    }

    pub fn get_exact_edge(
        row_means: &[f32],
        start_y: usize,
        direction: i32,
        is_dark: bool,
    ) -> usize {
        let h = row_means.len();
        let mut curr = start_y as i32;
        let threshold = if is_dark { 22.0 } else { 244.0 };
        let mut steps = 0;

        while curr > 0 && curr < (h as i32 - 1) && steps < 50 {
            let nxt = curr + direction;
            if nxt <= 0 || nxt >= (h as i32 - 1) {
                return curr as usize;
            }
            let val = row_means[curr as usize];
            let nxt_val = row_means[nxt as usize];

            if (!is_dark && nxt_val < threshold) || (is_dark && nxt_val > threshold) {
                return curr as usize;
            }
            if (nxt_val - val).abs() > 15.0 {
                return curr as usize;
            }
            curr = nxt;
            steps += 1;
        }
        curr as usize
    }

    pub fn find_whitespace_cut_ys(
        row_means: &[f32],
        height: usize,
    ) -> (Vec<usize>, Vec<(usize, usize)>) {
        if height <= 2 || row_means.is_empty() {
            log::info!(
                "[Heuristic] Bỏ qua: ảnh rỗng hoặc quá ngắn (height={})",
                height
            );
            return (Vec::new(), Vec::new());
        }

        const MIN_GAP_ROWS: usize = 40;
        const LIGHT_GAP_THRESHOLD: f32 = 254.0;
        const DARK_GAP_THRESHOLD: f32 = 14.0;
        const MIN_GAP_COVERAGE: f32 = 0.98;

        let avg = row_means.iter().sum::<f32>() / row_means.len() as f32;
        log::info!(
            "[Heuristic] height={} avg_brightness={:.1} min_gap_rows={}",
            height,
            avg,
            MIN_GAP_ROWS
        );

        let mut all_cuts = Vec::new();
        let mut all_excluded = Vec::new();

        // 1. Quét rãnh sáng (Light gaps >= 254.0, min 40px)
        let mut is_gap_light: Vec<bool> = row_means
            .iter()
            .map(|&rm| rm >= LIGHT_GAP_THRESHOLD)
            .collect();
        Self::bridge_small_holes(row_means, &mut is_gap_light, 50, false);

        let mut y_light = 0;
        while y_light < height {
            if !is_gap_light[y_light] {
                y_light += 1;
                continue;
            }
            let start = y_light;
            while y_light < height && is_gap_light[y_light] {
                y_light += 1;
            }
            let end = y_light.saturating_sub(1);
            let run_len = end.saturating_sub(start) + 1;

            let gap_coverage = row_means[start..=end]
                .iter()
                .filter(|&&v| v >= LIGHT_GAP_THRESHOLD)
                .count() as f32
                / run_len as f32;
            if run_len >= MIN_GAP_ROWS && gap_coverage >= MIN_GAP_COVERAGE {
                let e_start = Self::get_exact_edge(row_means, start, -1, false);
                let e_end = Self::get_exact_edge(row_means, end, 1, false);

                if e_start > 0
                    && e_end < height.saturating_sub(1)
                    && e_end.saturating_sub(e_start) >= 8
                {
                    // Dịch dao lùi vào phía rãnh bỏ (khúc chết) 3-8px để không chém sát mép tranh / góc chữ
                    let gap_len = e_end - e_start;
                    let pad = if gap_len >= 16 {
                        (gap_len / 5).clamp(3, 8)
                    } else if gap_len >= 8 {
                        1
                    } else {
                        0
                    };
                    let safe_start = e_start + pad;
                    let safe_end = e_end.saturating_sub(pad);

                    all_cuts.push(safe_start);
                    all_cuts.push(safe_end);
                    all_excluded.push((safe_start, safe_end));
                }
            }
        }

        // 2. Quét rãnh tối (Dark gaps <= 14.0, min 40px)
        let mut is_gap_dark: Vec<bool> = row_means
            .iter()
            .map(|&rm| rm <= DARK_GAP_THRESHOLD)
            .collect();
        Self::bridge_small_holes(row_means, &mut is_gap_dark, 50, true);

        let mut y_dark = 0;
        while y_dark < height {
            if !is_gap_dark[y_dark] {
                y_dark += 1;
                continue;
            }
            let start = y_dark;
            while y_dark < height && is_gap_dark[y_dark] {
                y_dark += 1;
            }
            let end = y_dark.saturating_sub(1);
            let run_len = end.saturating_sub(start) + 1;

            let gap_coverage = row_means[start..=end]
                .iter()
                .filter(|&&v| v <= DARK_GAP_THRESHOLD)
                .count() as f32
                / run_len as f32;
            if run_len >= MIN_GAP_ROWS && gap_coverage >= MIN_GAP_COVERAGE {
                let e_start = Self::get_exact_edge(row_means, start, -1, true);
                let e_end = Self::get_exact_edge(row_means, end, 1, true);

                if e_start > 0
                    && e_end < height.saturating_sub(1)
                    && e_end.saturating_sub(e_start) >= 8
                {
                    // Dịch dao lùi vào phía rãnh bỏ (khúc chết) 3-8px để không chém sát mép tranh / góc chữ
                    let gap_len = e_end - e_start;
                    let pad = if gap_len >= 16 {
                        (gap_len / 5).clamp(3, 8)
                    } else if gap_len >= 8 {
                        1
                    } else {
                        0
                    };
                    let safe_start = e_start + pad;
                    let safe_end = e_end.saturating_sub(pad);

                    all_cuts.push(safe_start);
                    all_cuts.push(safe_end);
                    all_excluded.push((safe_start, safe_end));
                }
            }
        }

        all_cuts.sort();
        all_cuts.dedup();
        all_excluded.sort_by_key(|&(s, e)| (s, e));
        all_excluded.dedup();
        (all_cuts, all_excluded)
    }

    pub fn compute_heuristic_cuts(
        files: &[DownloadCropFile],
        stitched_height: u32,
    ) -> (Vec<f64>, Vec<f64>, Vec<String>, Vec<Value>) {
        Self::compute_heuristic_cuts_with_progress(files, stitched_height, None)
    }

    /// Giống compute_heuristic_cuts nhưng báo tiến độ từng file (để emit SSE) và decode đa luồng bằng Rayon.
    pub fn compute_heuristic_cuts_with_progress(
        files: &[DownloadCropFile],
        stitched_height: u32,
        progress: Option<&(dyn Fn(usize, usize) + Send + Sync)>,
    ) -> (Vec<f64>, Vec<f64>, Vec<String>, Vec<Value>) {
        Self::compute_heuristic_cuts_with_options(files, stitched_height, progress, None)
            .unwrap_or_default()
    }

    /// Phân tích heuristic có hỗ trợ cờ hủy `cancel_flag` để dừng sớm khi người dùng bấm Hủy.
    pub fn compute_heuristic_cuts_with_options(
        files: &[DownloadCropFile],
        stitched_height: u32,
        progress: Option<&(dyn Fn(usize, usize) + Send + Sync)>,
        cancel_flag: Option<&AtomicBool>,
    ) -> Result<(Vec<f64>, Vec<f64>, Vec<String>, Vec<Value>)> {
        if is_cancelled(cancel_flag) {
            anyhow::bail!("Đã hủy bởi người dùng");
        }
        if files.is_empty() || stitched_height == 0 {
            return Ok((Vec::new(), Vec::new(), Vec::new(), Vec::new()));
        }

        use rayon::prelude::*;
        use std::sync::atomic::AtomicUsize;

        let total_files = files.len();
        let counter = AtomicUsize::new(0);

        // Decode đa luồng bằng Rayon cực nhanh trên toàn bộ CPU cores, dừng sớm nếu có cờ hủy
        let file_rows: Result<Vec<Vec<Option<u8>>>> = files
            .par_iter()
            .map(|f| {
                if is_cancelled(cancel_flag) {
                    anyhow::bail!("Đã hủy bởi người dùng");
                }
                let file_path = Path::new(&f.path);
                // An unreadable source must never be treated as a black/white gap.
                let rows = Self::compute_solid_rows_rgb(file_path)
                    .unwrap_or_else(|| vec![None; f.height as usize]);
                let done = counter.fetch_add(1, Ordering::SeqCst) + 1;
                if let Some(cb) = progress {
                    cb(done, total_files);
                }
                Ok(rows)
            })
            .collect();
        let file_rows = file_rows?;
        if is_cancelled(cancel_flag) {
            anyhow::bail!("Đã hủy bởi người dùng");
        }

        // Ghép màu nền tuyệt đối của từng hàng theo thứ tự ảnh trên canvas.
        let mut all_solid_rows = Vec::with_capacity(stitched_height as usize);
        for rows in file_rows {
            all_solid_rows.extend(rows);
        }

        let total_h = all_solid_rows.len();
        // Chỉ đặt dao ở rãnh trắng/đen liên tục tối thiểu MIN_GAP_ROWS (25px)
        // để loại bỏ triệt để các khoảng hở nhỏ (2-20px) bên trong nội dung tranh/bóng thoại.
        const MIN_GAP_ROWS: usize = 25;
        let mut final_cuts: Vec<f64> = Vec::new();
        let mut excluded_ranges: Vec<(usize, usize)> = Vec::new();
        let mut y = 0;
        while y < total_h {
            if let Some(color) = all_solid_rows[y] {
                let start = y;
                while y < total_h && all_solid_rows[y] == Some(color) {
                    y += 1;
                }
                let span_len = y - start;
                if span_len >= MIN_GAP_ROWS {
                    if span_len < 40 {
                        // Rãnh phân khung chuẩn hẹp (25..39px): Đặt 1 nhát dao duy nhất ở trung tâm rãnh
                        let center_y = ((start + y) / 2) as f64;
                        final_cuts.push(center_y);
                    } else {
                        // Rãnh rộng / khoảng trắng chết giữa các cảnh (>= 40px):
                        // Đặt 2 nhát dao có đệm an toàn (3-8px) để không chém sát mép tranh
                        let pad = (span_len / 5).clamp(3, 8);
                        let safe_start = start + pad;
                        let safe_end = y.saturating_sub(pad);
                        if safe_end > safe_start + 8 {
                            final_cuts.push(safe_start as f64);
                            final_cuts.push(safe_end as f64);
                            excluded_ranges.push((safe_start, safe_end));
                        } else {
                            final_cuts.push(((start + y) / 2) as f64);
                        }
                    }
                }
            } else {
                y += 1;
            }
        }
        final_cuts.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        final_cuts.dedup();

        let merged_excl = Self::merge_excluded_ranges(excluded_ranges, 10);
        let resp_excl: Vec<Value> = merged_excl
            .into_iter()
            .map(|(s, e)| serde_json::json!({ "start": s, "end": e }))
            .collect();

        let final_confs: Vec<f64> = vec![0.98; final_cuts.len()];
        let final_reasons: Vec<String> =
            vec!["Đường phân khung tự động".to_string(); final_cuts.len()];

        // Log chẩn đoán: tổng kết lần suggest này
        log::info!(
            "[Heuristic] Kết quả: {} dao, {} vùng tự loại (files={} stitched_height={})",
            final_cuts.len(),
            resp_excl.len(),
            files.len(),
            total_h
        );

        Ok((final_cuts, final_confs, final_reasons, resp_excl))
    }

    /// Gộp các khoảng [start, end] kề nhau hoặc chênh nhau <= `tol` px thành một.
    /// Trả về danh sách đã sort và không chồng lấn.
    pub fn merge_excluded_ranges(
        mut ranges: Vec<(usize, usize)>,
        tol: usize,
    ) -> Vec<(usize, usize)> {
        if ranges.is_empty() {
            return ranges;
        }
        ranges.sort_by_key(|&(s, e)| (s, e));
        ranges.dedup();
        let mut merged: Vec<(usize, usize)> = Vec::with_capacity(ranges.len());
        for &(s, e) in &ranges {
            match merged.last_mut() {
                Some(last) if s <= last.1.saturating_add(tol) => {
                    if e > last.1 {
                        last.1 = e;
                    }
                }
                _ => merged.push((s, e)),
            }
        }
        merged
    }
    pub fn estimate_cropped_frame_count(
        files: &[DownloadCropFile],
        cuts: &[f64],
        excluded_sections: &[usize],
    ) -> usize {
        let total_h: f64 = files.iter().map(|f| f.height as f64).sum();
        let mut sorted_cuts = cuts.to_vec();
        sorted_cuts.retain(|c| c.is_finite() && *c > 0.0 && *c < total_h);
        sorted_cuts.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        sorted_cuts.dedup();

        let mut boundaries = vec![0.0f64];
        boundaries.extend(sorted_cuts);
        if boundaries.last().copied().unwrap_or(0.0) < total_h {
            boundaries.push(total_h);
        }

        let mut count = 0;
        for (section_idx, pair) in boundaries.windows(2).enumerate() {
            if excluded_sections.contains(&section_idx) {
                continue;
            }
            if pair[1] <= pair[0] + 1.0 {
                continue;
            }
            let section_h = (pair[1] - pair[0]).round() as u32;
            if section_h >= 10 {
                count += 1;
            }
        }
        count
    }

    pub fn execute_crop_slices(
        ffmpeg_bin: &str,
        files: &[DownloadCropFile],
        cuts: &[f64],
        excluded_sections: &[usize],
        output_dir: &Path,
    ) -> Result<Vec<CroppedFrame>> {
        Self::execute_crop_slices_with_callback(
            ffmpeg_bin,
            files,
            cuts,
            excluded_sections,
            output_dir,
            None,
        )
    }

    pub fn execute_crop_slices_with_callback(
        ffmpeg_bin: &str,
        files: &[DownloadCropFile],
        cuts: &[f64],
        excluded_sections: &[usize],
        output_dir: &Path,
        on_frame_ready: Option<&(dyn Fn(usize, &Path) + Sync + Send)>,
    ) -> Result<Vec<CroppedFrame>> {
        Self::execute_crop_slices_with_options(
            ffmpeg_bin,
            files,
            cuts,
            excluded_sections,
            output_dir,
            on_frame_ready,
            None,
        )
    }

    /// Cắt & ghép các khúc ảnh ra thư mục staging tạm trước khi tráo atomic sang `output_dir`,
    /// đồng thời kiểm tra `cancel_flag` để dừng sớm nếu người dùng hủy thao tác.
    pub fn execute_crop_slices_with_options(
        ffmpeg_bin: &str,
        files: &[DownloadCropFile],
        cuts: &[f64],
        excluded_sections: &[usize],
        output_dir: &Path,
        on_frame_ready: Option<&(dyn Fn(usize, &Path) + Sync + Send)>,
        cancel_flag: Option<&AtomicBool>,
    ) -> Result<Vec<CroppedFrame>> {
        use rayon::prelude::*;

        if is_cancelled(cancel_flag) {
            anyhow::bail!("Đã hủy bởi người dùng");
        }

        let resolved_ffmpeg = if ffmpeg_bin == "ffmpeg" || !Path::new(ffmpeg_bin).exists() {
            let found = crate::ffmpeg_locator::FfmpegLocator::locate_ffmpeg();
            if found != "ffmpeg" {
                found
            } else {
                ffmpeg_bin.to_string()
            }
        } else {
            ffmpeg_bin.to_string()
        };
        let _ffmpeg_bin = resolved_ffmpeg.as_str();

        std::fs::create_dir_all(output_dir)?;
        if files.is_empty() {
            return Ok(Vec::new());
        }
        let total_h: f64 = files.iter().map(|f| f.height as f64).sum();
        let max_w: u32 = files
            .iter()
            .map(|f| f.width)
            .max()
            .unwrap_or(FALLBACK_IMAGE_WIDTH);

        let mut sorted_cuts = cuts.to_vec();
        sorted_cuts.retain(|c| c.is_finite() && *c > 0.0 && *c < total_h);
        sorted_cuts.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        sorted_cuts.dedup();
        let mut boundaries = vec![0.0f64];
        boundaries.extend(sorted_cuts);
        if boundaries.last().copied().unwrap_or(0.0) < total_h {
            boundaries.push(total_h);
        }

        #[derive(Clone)]
        struct FileBand {
            path: PathBuf,
            start_y: f64,
            end_y: f64,
            width: u32,
            height: u32,
        }
        impl FileBand {
            fn source_row(&self, y: f64, decoded_height: u32) -> u32 {
                ((y - self.start_y).max(0.0) * decoded_height as f64 / self.height as f64)
                    .round()
                    .clamp(0.0, decoded_height as f64) as u32
            }
        }
        let mut bands = Vec::with_capacity(files.len());
        let mut acc_y = 0.0f64;
        for f in files {
            let h = f.height as f64;
            bands.push(FileBand {
                path: PathBuf::from(&f.path),
                start_y: acc_y,
                end_y: acc_y + h,
                width: f.width,
                height: f.height,
            });
            acc_y += h;
        }

        struct CropTask {
            index: usize,
            out_filename: String,
            out_path: PathBuf,
            y_start: f64,
            y_end: f64,
            section_h: u32,
            intersecting_bands: Vec<FileBand>,
        }

        let mut tasks = Vec::new();
        let mut frame_idx = 1;

        for (section_idx, pair) in boundaries.windows(2).enumerate() {
            if excluded_sections.contains(&section_idx) {
                continue;
            }
            let y_start = pair[0];
            let y_end = pair[1];
            if y_end <= y_start + 1.0 {
                continue;
            }

            let mut intersecting = Vec::new();
            for band in &bands {
                if band.end_y <= y_start || band.start_y >= y_end {
                    continue;
                }
                intersecting.push(band.clone());
            }

            if intersecting.is_empty() {
                continue;
            }

            let section_h = (y_end - y_start).round() as u32;
            if section_h < 10 {
                continue;
            }

            let out_filename = format!("frame_{:04}.jpg", frame_idx);
            let out_path = output_dir.join(&out_filename);
            tasks.push(CropTask {
                index: frame_idx,
                out_filename,
                out_path,
                y_start,
                y_end,
                section_h,
                intersecting_bands: intersecting,
            });
            frame_idx += 1;
        }

        // 1. Chỉ decode các ảnh thực sự được dùng vào RAM (tiết kiệm 50-80% RAM khi cắt từng phần)
        let needed_paths: std::collections::HashSet<PathBuf> = tasks
            .iter()
            .flat_map(|t| t.intersecting_bands.iter().map(|b| b.path.clone()))
            .collect();

        let loaded_images: std::collections::HashMap<PathBuf, Arc<image::RgbImage>> = files
            .par_iter()
            .filter_map(|f| {
                if is_cancelled(cancel_flag) {
                    return None;
                }
                let p = PathBuf::from(&f.path);
                if !needed_paths.contains(&p) {
                    return None;
                }
                match open_image_robust(&p) {
                    Ok(img) => Some((p, Arc::new(img.to_rgb8()))),
                    Err(e) => {
                        log::error!(
                            "[MK STUDIO CROP] ❌ Không thể đọc/decode band ảnh {}: {}",
                            f.path,
                            e
                        );
                        None
                    }
                }
            })
            .collect();
        if is_cancelled(cancel_flag) {
            anyhow::bail!("Đã hủy bởi người dùng");
        }

        for task in &mut tasks {
            let mut decoded_section_h = 0;
            for band in &task.intersecting_bands {
                let image = loaded_images.get(&band.path).ok_or_else(|| {
                    anyhow!(
                        "Không thể lưu khúc {} vì ảnh nguồn {:?} không đọc được.",
                        task.index,
                        band.path
                    )
                })?;
                let legacy_dimensions =
                    band.width == FALLBACK_IMAGE_WIDTH && band.height == FALLBACK_IMAGE_HEIGHT;
                if !legacy_dimensions
                    && (image.height() != band.height || image.width() != band.width)
                {
                    anyhow::bail!(
                        "Kích thước ảnh nguồn {:?} không khớp session (session {}x{}, file {}x{}). Tải lại ảnh rồi thử lại.",
                        band.path,
                        band.width,
                        band.height,
                        image.width(),
                        image.height()
                    );
                }
                let top = band.source_row(task.y_start.max(band.start_y), image.height());
                let bottom = band.source_row(task.y_end.min(band.end_y), image.height());
                decoded_section_h += bottom.saturating_sub(top);
            }
            anyhow::ensure!(
                decoded_section_h > 0,
                "Khúc {} quá nhỏ ở kích thước ảnh thật.",
                task.index
            );
            task.section_h = decoded_section_h;
        }
        let max_w = loaded_images
            .values()
            .map(|img| img.width())
            .max()
            .unwrap_or(max_w);

        // Kiểm tra không cho xuất đè vào thư mục chứa ảnh nguồn trước khi chạm tới output_dir
        let canonical_output = std::fs::canonicalize(output_dir)?;
        for band in &bands {
            if band
                .path
                .file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|name| name.starts_with("frame_") && name.ends_with(".jpg"))
                && std::fs::canonicalize(&band.path)
                    .ok()
                    .and_then(|p| p.parent().map(Path::to_path_buf))
                    == Some(canonical_output.clone())
            {
                anyhow::bail!("Thư mục lưu trùng với thư mục ảnh nguồn: {:?}. Chọn thư mục khác để tránh mất ảnh gốc.", output_dir);
            }
        }

        // Tạo thư mục staging tạm ngay trong output_dir để đảm bảo atomic swap (lỗi/hủy không làm mất frame cũ)
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let staging_dir = output_dir.join(format!(".mk_crop_staging_{}_{}", std::process::id(), nanos));
        std::fs::create_dir_all(&staging_dir)?;
        struct StagingGuard(PathBuf);
        impl Drop for StagingGuard {
            fn drop(&mut self) {
                let _ = std::fs::remove_dir_all(&self.0);
            }
        }
        let _staging_guard = StagingGuard(staging_dir.clone());
        for task in &mut tasks {
            task.out_path = staging_dir.join(&task.out_filename);
        }

        // 2. Cắt & Encode JPEG song song đa luồng bằng Rayon vào thư mục staging
        let results: Result<Vec<Option<CroppedFrame>>> = tasks
            .into_par_iter()
            .map(|task| {
                if is_cancelled(cancel_flag) {
                    anyhow::bail!("Đã hủy bởi người dùng");
                }
                let out_frame = if task.intersecting_bands.len() == 1 {
                    let band = &task.intersecting_bands[0];
                    let cached_img = loaded_images
                        .get(&band.path)
                        .expect("Crop source was validated before writing frames");
                    let local_top = band.source_row(task.y_start, cached_img.height());
                    let local_bottom = band.source_row(task.y_end, cached_img.height());
                    let crop_h = local_bottom.saturating_sub(local_top);
                    let crop_w = cached_img.width();

                    let src_raw = cached_img.as_raw();
                    let src_w = crop_w as usize;
                    let mut cropped_rgb = image::RgbImage::new(crop_w, crop_h);
                    let dst_raw = cropped_rgb.as_mut();
                    let row_bytes = (crop_w as usize) * 3;
                    for row in 0..crop_h as usize {
                        let src_y = local_top as usize + row;
                        let src_start = (src_y * src_w) * 3;
                        let dst_start = row * row_bytes;
                        if src_start + row_bytes <= src_raw.len()
                            && dst_start + row_bytes <= dst_raw.len()
                        {
                            dst_raw[dst_start..dst_start + row_bytes]
                                .copy_from_slice(&src_raw[src_start..src_start + row_bytes]);
                        }
                    }

                    save_rgb_jpeg_buffered(&cropped_rgb, &task.out_path)
                        .map_err(|e| anyhow!("Lưu ảnh cắt khúc {} thất bại: {}", task.index, e))?;

                    CroppedFrame {
                        path: task.out_path.clone(),
                        width: crop_w,
                        height: crop_h,
                    }
                } else {
                    let target_w = max_w;
                    let mut stitched_canvas = image::RgbImage::from_pixel(
                        target_w,
                        task.section_h,
                        image::Rgb([255, 255, 255]),
                    );

                    let mut paste_y = 0;
                    for band in &task.intersecting_bands {
                        if let Some(src_img) = loaded_images.get(&band.path) {
                            let (src_w, src_h) = src_img.dimensions();
                            let overlap_start = task.y_start.max(band.start_y);
                            let overlap_end = task.y_end.min(band.end_y);

                            let src_local_top = band.source_row(overlap_start, src_h);
                            let src_local_bottom = band.source_row(overlap_end, src_h);
                            let slice_h = src_local_bottom.saturating_sub(src_local_top);

                            if slice_h == 0 {
                                continue;
                            }

                            let canvas_paste_y = paste_y;
                            paste_y += slice_h;
                            let x_offset = (target_w.saturating_sub(src_w)) / 2;

                            let src_raw = src_img.as_raw();
                            let canvas_raw = stitched_canvas.as_mut();

                            let copy_w = src_w.min(target_w.saturating_sub(x_offset));
                            for row in 0..slice_h {
                                let src_y = src_local_top + row;
                                let dst_y = canvas_paste_y + row;
                                if dst_y >= task.section_h || src_y >= src_h {
                                    break;
                                }
                                let src_row_start = ((src_y * src_w) as usize) * 3;
                                let src_row_end = src_row_start + (copy_w as usize) * 3;
                                let dst_row_start = ((dst_y * target_w + x_offset) as usize) * 3;
                                let dst_row_end = dst_row_start + (copy_w as usize) * 3;

                                if src_row_end <= src_raw.len() && dst_row_end <= canvas_raw.len() {
                                    canvas_raw[dst_row_start..dst_row_end]
                                        .copy_from_slice(&src_raw[src_row_start..src_row_end]);
                                }
                            }
                        } else {
                            unreachable!("Crop source was validated before writing frames");
                        }
                    }

                    save_rgb_jpeg_buffered(&stitched_canvas, &task.out_path)
                        .map_err(|e| anyhow!("Lưu ảnh ghép khúc {} thất bại: {}", task.index, e))?;

                    CroppedFrame {
                        path: task.out_path.clone(),
                        width: target_w,
                        height: task.section_h,
                    }
                };

                use std::io::Write;
                println!("[MK STUDIO CROP] 📷 Đã tạo & lưu {}", task.out_filename);
                let _ = std::io::stdout().flush();

                if let Some(cb) = on_frame_ready {
                    cb(task.index, &task.out_path);
                }

                Ok(Some(out_frame))
            })
            .collect();

        let staged_frames: Vec<CroppedFrame> = results?.into_iter().flatten().collect();
        if is_cancelled(cancel_flag) {
            anyhow::bail!("Đã hủy bởi người dùng");
        }

        // Chỉ xóa frame_*.jpg cũ sau khi toàn bộ frame mới đã encode thành công trong staging
        if let Ok(entries) = std::fs::read_dir(output_dir) {
            for entry in entries.flatten() {
                let p = entry.path();
                if let Some(name) = p.file_name().and_then(|n| n.to_str()) {
                    if name.starts_with("frame_") && name.ends_with(".jpg") {
                        std::fs::remove_file(&p)?;
                    }
                }
            }
        }

        let mut output_frames = Vec::with_capacity(staged_frames.len());
        for frame in staged_frames {
            let file_name = frame
                .path
                .file_name()
                .ok_or_else(|| anyhow!("Thiếu tên file frame tạm"))?;
            let final_path = output_dir.join(file_name);
            std::fs::rename(&frame.path, &final_path)?;
            output_frames.push(CroppedFrame {
                path: final_path,
                width: frame.width,
                height: frame.height,
            });
        }

        Ok(output_frames)
    }
    pub fn build_http_client() -> reqwest::Client {
        let mut builder = reqwest::Client::builder()
            .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
            .pool_max_idle_per_host(64)
            .tcp_nodelay(true);

        // Tự động sử dụng SOCKS5 proxy của Cloudflare WARP nếu đang bật chế độ proxy (127.0.0.1:40000)
        // hoặc biến môi trường ALL_PROXY / HTTPS_PROXY
        if let Ok(proxy_env) = std::env::var("ALL_PROXY").or_else(|_| std::env::var("HTTPS_PROXY"))
        {
            if let Ok(p) = reqwest::Proxy::all(&proxy_env) {
                builder = builder.proxy(p);
            }
        } else if let Ok(addr) = "127.0.0.1:40000".parse::<std::net::SocketAddr>() {
            if std::net::TcpStream::connect_timeout(&addr, Duration::from_millis(40)).is_ok() {
                if let Ok(p) = reqwest::Proxy::all("socks5://127.0.0.1:40000") {
                    log::info!("[ImageWorkflow] Tự động kích hoạt Cloudflare WARP proxy tại 127.0.0.1:40000");
                    builder = builder.proxy(p);
                }
            }
        }

        builder.build().unwrap_or_else(|_| reqwest::Client::new())
    }

    pub async fn fetch_chapter_images(
        &self,
        url: &str,
        output_dir: &Path,
        start_file_index: usize,
        cookie_header: Option<&str>,
        allow_url_increment: bool,
        scraper_tasks: Option<
            Arc<
                tokio::sync::Mutex<
                    std::collections::HashMap<
                        String,
                        tokio::sync::oneshot::Sender<crate::http_server::ScraperCallbackPayload>,
                    >,
                >,
            >,
        >,
    ) -> Result<(Vec<String>, Option<String>)> {
        let is_spa_site = url.contains("comix.to") || url.contains("/reader/");
        let mut image_urls = Vec::new();
        let mut next_url = None;

        if !is_spa_site {
            let client = Self::build_http_client();
            // Gửi kèm Cookie nếu có (site cần đăng nhập như happymh)
            let mut page_req = client.get(url).header("Referer", url);
            if let Some(cookie) = cookie_header {
                page_req = page_req.header("Cookie", cookie);
            }
            if let Ok(resp) = page_req.send().await {
                if resp.status() == reqwest::StatusCode::TOO_MANY_REQUESTS {
                    return Err(anyhow!("Trang web trả về HTTP 429 (Too Many Requests) do IP bị rate-limit tạm thời. Vui lòng đợi 2-5 phút hoặc bật VPN/đổi mạng để tiếp tục."));
                }
                if resp.status().is_success() {
                    if let Ok(html) = resp.text().await {
                        // 1. Parser chuyên biệt cho Manwame / 51manga (dữ liệu mã hóa AES-128-CBC trong biến params)
                        if url.contains("manwame.com")
                            || url.contains("51manga.com")
                            || html.contains("params = '")
                            || html.contains("params = \"")
                        {
                            let params_regex = Regex::new(r#"params\s*=\s*['"]([^'"]+)['"]"#)?;
                            if let Some(cap) = params_regex.captures(&html) {
                                if let Some(param_val) = cap.get(1) {
                                    if let Ok(decoded_bytes) =
                                        base64::engine::general_purpose::STANDARD
                                            .decode(param_val.as_str().trim())
                                    {
                                        if decoded_bytes.len() > 16 {
                                            use aes::cipher::{
                                                block_padding::Pkcs7, BlockDecryptMut, KeyIvInit,
                                            };
                                            type Aes128CbcDec = cbc::Decryptor<aes::Aes128>;
                                            let iv = &decoded_bytes[0..16];
                                            let ciphertext = &decoded_bytes[16..];

                                            // Hỗ trợ danh sách key của các trang dùng chung CMS/framework (manwame, 51manga)
                                            let candidate_keys: [&[u8; 16]; 2] = [
                                                b"9S8$vJnU2ANeSRoF", // 51manga.com
                                                b"5V&RoR%Jf@pJPydF", // manwame.com
                                            ];

                                            for key in candidate_keys {
                                                if let Ok(decipher) =
                                                    Aes128CbcDec::new_from_slices(key, iv)
                                                {
                                                    let mut buf = ciphertext.to_vec();
                                                    if let Ok(decrypted_bytes) = decipher
                                                        .decrypt_padded_mut::<Pkcs7>(&mut buf)
                                                    {
                                                        if let Ok(json_str) =
                                                            std::str::from_utf8(decrypted_bytes)
                                                        {
                                                            if let Ok(json_val) =
                                                                serde_json::from_str::<
                                                                    serde_json::Value,
                                                                >(
                                                                    json_str
                                                                )
                                                            {
                                                                // Format 1: 51manga (json.images = ["http...", ...])
                                                                if let Some(img_arr) =
                                                                    json_val["images"].as_array()
                                                                {
                                                                    for img_item in img_arr {
                                                                        if let Some(img_str) =
                                                                            img_item.as_str()
                                                                        {
                                                                            if !image_urls.contains(
                                                                                &img_str
                                                                                    .to_string(),
                                                                            ) {
                                                                                image_urls.push(
                                                                                    img_str
                                                                                        .to_string(
                                                                                        ),
                                                                                );
                                                                            }
                                                                        }
                                                                    }
                                                                }

                                                                // Format 2: Manwame (json.chapter_images + json.images_domain)
                                                                if image_urls.is_empty() {
                                                                    let host_opt = json_val
                                                                        ["images_domain"]
                                                                        .as_str()
                                                                        .or_else(|| {
                                                                            json_val["images_hosts"]
                                                                                .get(0)
                                                                                .and_then(|v| {
                                                                                    v.as_str()
                                                                                })
                                                                        })
                                                                        .or_else(|| {
                                                                            json_val["cdnurl"]
                                                                                .as_str()
                                                                        })
                                                                        .unwrap_or(
                                                                            "https://s1.gimg.top",
                                                                        );
                                                                    let base64_flag = json_val
                                                                        ["images_base64"]
                                                                        .as_bool()
                                                                        .unwrap_or(false);

                                                                    if let Some(arr) = json_val
                                                                        ["chapter_images"]
                                                                        .as_array()
                                                                    {
                                                                        for img_item in arr {
                                                                            if let Some(rel) =
                                                                                img_item.as_str()
                                                                            {
                                                                                let final_rel =
                                                                                    if base64_flag {
                                                                                        let enc = urlencoding::encode(rel).to_string();
                                                                                        base64::engine::general_purpose::STANDARD.encode(enc)
                                                                                    } else {
                                                                                        rel.to_string()
                                                                                    };
                                                                                let full_url = format!("{}/{}", host_opt.trim_end_matches('/'), final_rel.trim_start_matches('/'));
                                                                                if !image_urls
                                                                                    .contains(
                                                                                        &full_url,
                                                                                    )
                                                                                {
                                                                                    image_urls
                                                                                        .push(
                                                                                        full_url,
                                                                                    );
                                                                                }
                                                                            }
                                                                        }
                                                                    }
                                                                }

                                                                if !image_urls.is_empty() {
                                                                    break;
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // 2. Parser HTML thông thường (<img> / <amp-img>)
                        // Quét theo thứ tự ưu tiên thuộc tính thật: data-original, data-src, data-url... bỏ qua placeholder base64
                        if image_urls.is_empty() {
                            let mut seen_filenames = std::collections::HashSet::new();
                            let tag_regex = Regex::new(r#"(?i)<(?:amp-)?img\b([^>]*)>"#)?;
                            let attr_regexes = [
                                Regex::new(r#"(?i)\bdata-original\s*=\s*['"]([^'"]+)['"]"#)?,
                                Regex::new(r#"(?i)\bdata-src\s*=\s*['"]([^'"]+)['"]"#)?,
                                Regex::new(r#"(?i)\bdata-url\s*=\s*['"]([^'"]+)['"]"#)?,
                                Regex::new(r#"(?i)\bdata-lazy-src\s*=\s*['"]([^'"]+)['"]"#)?,
                                Regex::new(r#"(?i)\bdata-echo\s*=\s*['"]([^'"]+)['"]"#)?,
                                Regex::new(r#"(?i)\bsrc\s*=\s*['"]([^'"]+)['"]"#)?,
                            ];

                            for tag_cap in tag_regex.captures_iter(&html) {
                                if let Some(tag_body) = tag_cap.get(1) {
                                    let body_str = tag_body.as_str();
                                    for attr_re in &attr_regexes {
                                        if let Some(attr_cap) = attr_re.captures(body_str) {
                                            if let Some(src) = attr_cap.get(1) {
                                                let src_str = src.as_str().trim();
                                                if src_str.starts_with("data:")
                                                    || src_str.starts_with("blob:")
                                                {
                                                    continue;
                                                }
                                                let lower = src_str.to_lowercase();

                                                // Lọc bỏ icon, avatar, tracking pixel, cover gợi ý ở footer, QR app
                                                // bp.blogspot.com = meme/emoji reaction trong khung bình luận (truyenggvn, truyenvua...) — ảnh truyện không bao giờ nằm ở domain này
                                                if lower.contains("icon")
                                                    || lower.contains("logo")
                                                    || lower.contains("avatar")
                                                    || lower.contains("/cover/")
                                                    || lower.contains("recommend")
                                                    || lower.contains("qr")
                                                    || lower.contains("/assets/")
                                                    || lower.contains("bp.blogspot.com")
                                                    || lower.contains("comment")
                                                {
                                                    continue;
                                                }
                                                // Match định dạng ảnh (kể cả có query string phía sau)
                                                if lower.ends_with(".jpg")
                                                    || lower.ends_with(".png")
                                                    || lower.ends_with(".webp")
                                                    || lower.ends_with(".jpeg")
                                                    || lower.ends_with(".gif")
                                                    || lower.ends_with(".avif")
                                                    || lower.contains(".jpg?")
                                                    || lower.contains(".webp?")
                                                    || lower.contains(".png?")
                                                    || lower.contains(".jpeg?")
                                                    || lower.contains(".avif?")
                                                {
                                                    let clean_url = src_str
                                                        .split('?')
                                                        .next()
                                                        .unwrap_or(src_str);
                                                    let filename = std::path::Path::new(clean_url)
                                                        .file_name()
                                                        .unwrap_or_default()
                                                        .to_string_lossy()
                                                        .to_string();
                                                    // Web manhua thường bị lỗi nhân bản ảnh (nhiều folder date khác nhau chứa cùng file name, e.g. 241_1.webp lặp 7 lần)
                                                    if !filename.is_empty()
                                                        && seen_filenames.contains(&filename)
                                                    {
                                                        break;
                                                    }
                                                    if !filename.is_empty() {
                                                        seen_filenames.insert(filename);
                                                    }

                                                    let full_img_url =
                                                        if src_str.starts_with("http") {
                                                            src_str.to_string()
                                                        } else if src_str.starts_with("//") {
                                                            format!("https:{}", src_str)
                                                        } else if src_str.starts_with('/') {
                                                            let parsed = reqwest::Url::parse(url)?;
                                                            format!(
                                                                "{}://{}{}",
                                                                parsed.scheme(),
                                                                parsed.host_str().unwrap_or(""),
                                                                src_str
                                                            )
                                                        } else {
                                                            src_str.to_string()
                                                        };
                                                    if !image_urls.contains(&full_img_url) {
                                                        image_urls.push(full_img_url);
                                                    }
                                                    break; // Đã chốt link ảnh thật cho thẻ img này
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // Tìm next_url
                        let next_id_regex = Regex::new(
                            r#"(?i)<a[^>]+(?:id=["']next-chapter["']|data-reader-next)[^>]+href=["']([^"']+)["']|href=["']([^"']+)["'][^>]+(?:id=["']next-chapter["']|data-reader-next)"#,
                        )?;
                        if let Some(cap) = next_id_regex.captures(&html) {
                            let matched = cap.get(1).or_else(|| cap.get(2));
                            if let Some(href) = matched {
                                let h = href.as_str().trim();
                                if !h.is_empty() && h != "#" && !h.starts_with("javascript:") {
                                    next_url = Some(if h.starts_with("http") {
                                        h.to_string()
                                    } else if h.starts_with("//") {
                                        format!("https:{}", h)
                                    } else if h.starts_with('/') {
                                        match reqwest::Url::parse(url) {
                                            Ok(parsed) => format!(
                                                "{}://{}{}",
                                                parsed.scheme(),
                                                parsed.host_str().unwrap_or(""),
                                                h
                                            ),
                                            Err(_) => h.to_string(),
                                        }
                                    } else {
                                        h.to_string()
                                    });
                                }
                            }
                        }

                        if next_url.is_none() {
                            let next_class_regex = Regex::new(
                                r#"(?i)<div[^>]*class=["'][^"']*(?:next_chapter|next-chapter)[^"']*["'][^>]*>[\s\S]*?<a[^>]+href=["']([^"']+)["']"#,
                            )?;
                            for cap in next_class_regex.captures_iter(&html) {
                                if let Some(href) = cap.get(1) {
                                    let h = href.as_str().trim();
                                    if !h.ends_with("#bottom")
                                        && h != url
                                        && !h.starts_with("javascript:")
                                    {
                                        next_url = Some(if h.starts_with("http") {
                                            h.to_string()
                                        } else if h.starts_with("//") {
                                            format!("https:{}", h)
                                        } else if h.starts_with('/') {
                                            match reqwest::Url::parse(url) {
                                                Ok(parsed) => format!(
                                                    "{}://{}{}",
                                                    parsed.scheme(),
                                                    parsed.host_str().unwrap_or(""),
                                                    h
                                                ),
                                                Err(_) => h.to_string(),
                                            }
                                        } else {
                                            h.to_string()
                                        });
                                        break;
                                    }
                                }
                            }
                        }

                        if next_url.is_none() {
                            let next_link_class_regex = Regex::new(
                                r#"(?i)<a[^>]+class=["'][^"']*(?:link-next-chap|next-chap|control-button\s+link-next)[^"']*["'][^>]+href=["']([^"']+)["']|href=["']([^"']+)["'][^>]+class=["'][^"']*(?:link-next-chap|next-chap)[^"']*["']"#,
                            )?;
                            if let Some(cap) = next_link_class_regex.captures(&html) {
                                let matched = cap.get(1).or_else(|| cap.get(2));
                                if let Some(href) = matched {
                                    let h = href.as_str().trim();
                                    if !h.ends_with("#bottom")
                                        && h != url
                                        && !h.starts_with("javascript:")
                                    {
                                        next_url = Some(if h.starts_with("http") {
                                            h.to_string()
                                        } else if h.starts_with("//") {
                                            format!("https:{}", h)
                                        } else if h.starts_with('/') {
                                            match reqwest::Url::parse(url) {
                                                Ok(parsed) => format!(
                                                    "{}://{}{}",
                                                    parsed.scheme(),
                                                    parsed.host_str().unwrap_or(""),
                                                    h
                                                ),
                                                Err(_) => h.to_string(),
                                            }
                                        } else {
                                            h.to_string()
                                        });
                                    }
                                }
                            }
                        }

                        // Quét thẻ a chứa "下一" (Tiếp theo), /book/, /comic/chapter/, "chap sau", "chương sau", "tiếp theo"
                        if next_url.is_none() {
                            let next_text_regex = Regex::new(
                                r#"(?i)<a[^>]+href=["']([^"']+)["'][^>]*>([\s\S]*?)</a>"#,
                            )?;
                            for cap in next_text_regex.captures_iter(&html) {
                                if let (Some(href_m), Some(text_m)) = (cap.get(1), cap.get(2)) {
                                    let h = href_m.as_str().trim();
                                    let t = text_m.as_str().trim().to_lowercase();
                                    if (t.contains("下一")
                                        || t.contains("next")
                                        || t.contains("chap sau")
                                        || t.contains("chương sau")
                                        || t.contains("tiếp theo")
                                        || t.contains("kế tiếp"))
                                        && h != url
                                        && !h.ends_with("#bottom")
                                        && !h.starts_with("javascript:")
                                    {
                                        let full_link = if h.starts_with("http") {
                                            h.to_string()
                                        } else if h.starts_with("//") {
                                            format!("https:{}", h)
                                        } else if h.starts_with('/') {
                                            match reqwest::Url::parse(url) {
                                                Ok(parsed) => format!(
                                                    "{}://{}{}",
                                                    parsed.scheme(),
                                                    parsed.host_str().unwrap_or(""),
                                                    h
                                                ),
                                                Err(_) => h.to_string(),
                                            }
                                        } else {
                                            h.to_string()
                                        };
                                        if full_link != url {
                                            next_url = Some(full_link);
                                            break;
                                        }
                                    }
                                }
                            }
                        }

                        // Fallback quét tổng quát các thẻ a chứa /comic/chapter/ hoặc /book/
                        if next_url.is_none() {
                            let link_regex = Regex::new(r#"(?i)<a[^>]+href=["']([^"']+)["']"#)?;
                            for cap in link_regex.captures_iter(&html) {
                                if let Some(href) = cap.get(1) {
                                    let h = href.as_str().trim();
                                    if (h.contains("/comic/chapter/") || h.contains("/book/"))
                                        && h.ends_with(".html")
                                        && h != url
                                        && !h.ends_with("#bottom")
                                    {
                                        let full_link = if h.starts_with("http") {
                                            h.to_string()
                                        } else if h.starts_with("//") {
                                            format!("https:{}", h)
                                        } else if h.starts_with('/') {
                                            match reqwest::Url::parse(url) {
                                                Ok(parsed) => format!(
                                                    "{}://{}{}",
                                                    parsed.scheme(),
                                                    parsed.host_str().unwrap_or(""),
                                                    h
                                                ),
                                                Err(_) => h.to_string(),
                                            }
                                        } else {
                                            h.to_string()
                                        };
                                        if full_link != url {
                                            next_url = Some(full_link);
                                            break;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // TruyenGGVN/TruyenVua: only accept image URLs belonging to this chapter.
        // Invalid chapter URLs can return the homepage with unrelated cover thumbnails.
        if let Some((series, chapter)) = reader_chapter_identity(url) {
            image_urls.retain(|image_url| {
                reqwest::Url::parse(image_url)
                    .map(|parsed| is_chapter_image_path(parsed.path(), &series, &chapter))
                    .unwrap_or(false)
            });
            // Lớp 2: web đôi khi xếp ảnh vào thư mục lệch số chương (vd chap 357 nằm ở folder 403).
            // Chỉ nới lỏng khi lớp chặt không còn ảnh nào, và chỉ nhận file mang đúng id truyện.
            if image_urls.is_empty() {
                let prefix_a = format!("chap_{}-", series.to_lowercase());
                let prefix_b = format!("chap_{}_", series.to_lowercase());
                image_urls.retain(|image_url| {
                    let Ok(parsed) = reqwest::Url::parse(image_url) else {
                        return false;
                    };
                    let path_lower = parsed.path().to_lowercase();
                    if path_lower.contains("/ebook/")
                        || path_lower.contains("/avatar/")
                        || path_lower.contains("/cover/")
                        || path_lower.contains("/thumb/")
                    {
                        return false;
                    }
                    let fname = path_lower.rsplit('/').next().unwrap_or("");
                    fname.starts_with(&prefix_a) || fname.starts_with(&prefix_b)
                });
                if !image_urls.is_empty() {
                    log::info!(
                        "[ImageWorkflow] Dùng lớp lọc nới lỏng (folder CDN lệch số chương): {}",
                        url
                    );
                }
            }
            if image_urls.is_empty() {
                return Err(anyhow!("Trang không có ảnh nội dung của chương đang tải: {}. Đã chặn ảnh bìa/thumbnail.", url));
            }
            let expected = increment_chapter_url(url);
            next_url =
                expected.filter(|next| allow_url_increment || next_url.as_ref() == Some(next));
        }

        // 3. Fallback sang Webview2 ẩn nếu không cào được bằng reqwest
        if image_urls.is_empty() {
            let app_h_opt = self.app_handle.read().await.clone();
            let token_opt = self.api_token.read().await.clone();
            let api_base_url_opt = self.api_base_url.read().await.clone();
            if let (Some(app_h), Some(token), Some(api_base_url), Some(tasks)) =
                (app_h_opt, token_opt, api_base_url_opt, scraper_tasks)
            {
                log::info!("Kích hoạt bộ cào Webview ẩn cho URL: {}", url);
                if let Ok((wv_images, wv_next)) =
                    scrape_via_hidden_webview(&app_h, url, &token, &api_base_url, tasks, 20).await
                {
                    image_urls = wv_images;
                    if wv_next.is_some() {
                        next_url = wv_next;
                    }
                }
            }
        }

        if image_urls.is_empty() {
            return Err(anyhow!("Không tìm thấy ảnh nào từ trang {}", url));
        }

        // Fallback auto increment link nếu trang không có thẻ a next
        if next_url.is_none() && allow_url_increment {
            let num_regex = Regex::new(r"(?i)(?:_|\/|chap(?:ter)?[-_/]?)(\d+)(?:\.html)?$")?;
            if let Some(cap) = num_regex.captures(url) {
                if let Some(m) = cap.get(1) {
                    if let Ok(cur_num) = m.as_str().parse::<u64>() {
                        let next_num = cur_num + 1;
                        let new_str = next_num.to_string();
                        let auto_next =
                            format!("{}{}{}", &url[..m.start()], new_str, &url[m.end()..]);
                        if auto_next != url {
                            next_url = Some(auto_next);
                        }
                    }
                }
            }
        }

        // TẢI AN TOÀN VỚI SEMAPHORE GIỚI HẠN 2 LUỒNG TRÁNH NGHẼN VÀ RATE-LIMIT CDN
        tokio::fs::create_dir_all(output_dir).await?;
        let client_download = Self::build_http_client();
        let client_arc = Arc::new(client_download);
        let referer = url.to_string();
        let cookie_arc: Arc<Option<String>> = Arc::new(cookie_header.map(|s| s.to_string()));
        // Giữ 2 luồng tải song song nhẹ nhàng giống tốc độ đọc người dùng
        let semaphore = Arc::new(tokio::sync::Semaphore::new(2));
        let mut tasks = Vec::new();
        for (i, img_url) in image_urls.iter().enumerate() {
            let global_idx = start_file_index + i + 1;
            // ponytail: đặt tên tạm theo magic bytes sau download sẽ chuẩn hơn đoán từ URL
            // (guazimanhua URL đuôi .webp nhưng ruột JPEG). Giữ đoán URL cho đơn giản vì
            // probe_image_dimensions đọc nội dung thật nên sai đuôi không hỏng render.
            let c = Arc::clone(&client_arc);
            let u = img_url.clone();
            let ref_hdr = referer.clone();
            let cookie_hdr = Arc::clone(&cookie_arc);
            let sem = Arc::clone(&semaphore);
            let output_dir = output_dir.to_path_buf();
            tasks.push(tokio::spawn(async move {
                let _permit = sem.acquire_owned().await.ok()?;
                // Tự động thử lại tối đa 3 lần nếu gặp sự cố mạng/CDN, đảm bảo không rớt ảnh
                for attempt in 0..3 {
                    if attempt > 0 {
                        tokio::time::sleep(std::time::Duration::from_millis(500 * (1 << attempt)))
                            .await;
                    } else {
                        tokio::time::sleep(std::time::Duration::from_millis(60)).await;
                    }
                    let mut req = c.get(&u).header("Referer", &ref_hdr);
                    if let Some(cookie) = cookie_hdr.as_deref() {
                        req = req.header("Cookie", cookie);
                    }
                    if let Ok(img_resp) = req.send().await {
                        if img_resp.status().is_success() {
                            if let Ok(bytes) = img_resp.bytes().await {
                                if let Some(file_ext) = supported_image_extension(&bytes) {
                                    let file_path =
                                        output_dir.join(format!("{:04}.{}", global_idx, file_ext));
                                    if tokio::fs::write(&file_path, &bytes).await.is_ok() {
                                        return Some((
                                            global_idx,
                                            file_path.to_string_lossy().to_string(),
                                        ));
                                    }
                                }
                            }
                        }
                    }
                }
                log::warn!("[ImageWorkflow] Tải ảnh thất bại sau 3 lần thử: {}", u);
                None
            }));
        }
        let mut results = Vec::new();
        for task in tasks {
            if let Ok(Some(item)) = task.await {
                results.push(item);
            }
        }
        results.sort_by_key(|(idx, _)| *idx);

        // Lọc trùng theo NỘI DUNG (SHA-256) — mạng lưới truyenvua/truyenggvn có lỗi dữ liệu:
        // slot ảnh cuối chap trỏ về file chứa y ảnh bìa (khác URL, khác tên file nhưng cùng byte),
        // ví dụ chap 483: ảnh 5 = bản sao ảnh 1. Lọc theo tên file không bắt được loại này.
        let mut seen_hashes: std::collections::HashSet<[u8; 32]> = std::collections::HashSet::new();
        let mut deduped: Vec<String> = Vec::with_capacity(results.len());
        for (_idx, path) in results {
            let is_dup = match std::fs::read(&path) {
                Ok(bytes) => {
                    use sha2::{Digest, Sha256};
                    let hash: [u8; 32] = Sha256::digest(&bytes).into();
                    !seen_hashes.insert(hash)
                }
                Err(_) => false,
            };
            if is_dup {
                log::info!(
                    "[ImageWorkflow] Bỏ ảnh trùng nội dung (SHA-256) trong chap: {}",
                    path
                );
                let _ = std::fs::remove_file(&path);
                continue;
            }
            deduped.push(path);
        }

        // Đổi tên các file còn lại để số thứ tự liên tục, không bị đứt đoạn hay nhảy cóc
        let mut sequential_paths: Vec<String> = Vec::with_capacity(deduped.len());
        for (i, old_path_str) in deduped.iter().enumerate() {
            let expected_idx = start_file_index + i + 1;
            let old_path = std::path::Path::new(old_path_str);
            let ext = old_path
                .extension()
                .and_then(|s| s.to_str())
                .unwrap_or("jpg");
            let expected_filename = format!("{:04}.{}", expected_idx, ext);
            let expected_path = output_dir.join(&expected_filename);
            let expected_path_str = expected_path.to_string_lossy().to_string();
            if old_path != expected_path {
                if std::fs::rename(old_path, &expected_path).is_ok() {
                    sequential_paths.push(expected_path_str);
                } else {
                    sequential_paths.push(old_path_str.clone());
                }
            } else {
                sequential_paths.push(old_path_str.clone());
            }
        }

        Ok((sequential_paths, next_url))
    }
    pub fn ensure_jpeg(
        &self,
        ffmpeg_bin: &str,
        input_path: &Path,
        output_jpeg: &Path,
    ) -> Result<()> {
        if !input_path.exists() {
            return Err(anyhow!("File ảnh không tồn tại: {:?}", input_path));
        }
        let status = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-i",
                input_path.to_str().unwrap(),
                "-q:v",
                "2",
                output_jpeg.to_str().unwrap(),
            ])
            .status()?;
        if !status.success() {
            return Err(anyhow!("Chuyển đổi ảnh sang JPEG thất bại"));
        }
        Ok(())
    }
    pub fn crop_image(
        &self,
        ffmpeg_bin: &str,
        input_path: &Path,
        x: u32,
        y: u32,
        width: u32,
        height: u32,
        output_path: &Path,
    ) -> Result<()> {
        let resolved_ffmpeg = if ffmpeg_bin == "ffmpeg" || !Path::new(ffmpeg_bin).exists() {
            let found = crate::ffmpeg_locator::FfmpegLocator::locate_ffmpeg();
            if found != "ffmpeg" {
                found
            } else {
                ffmpeg_bin.to_string()
            }
        } else {
            ffmpeg_bin.to_string()
        };
        let ffmpeg_bin = resolved_ffmpeg.as_str();

        let crop_filter = format!("crop={}:{}:{}:{}", width, height, x, y);
        let status = process_util::std_cmd(ffmpeg_bin)
            .args([
                "-y",
                "-i",
                input_path.to_str().unwrap(),
                "-vf",
                &crop_filter,
                "-q:v",
                "2",
                output_path.to_str().unwrap(),
            ])
            .status()?;
        if !status.success() {
            return Err(anyhow!("Cắt ảnh thất bại"));
        }
        Ok(())
    }
    pub async fn download_image(&self, url: &str, output_path: &Path) -> Result<()> {
        let client = Self::build_http_client();
        let resp = client.get(url).send().await?;
        if !resp.status().is_success() {
            return Err(anyhow!("Tải ảnh thất bại HTTP {}", resp.status()));
        }
        let bytes = resp.bytes().await?;
        tokio::fs::write(output_path, &bytes).await?;
        Ok(())
    }
    pub fn get_image_dimensions(ffmpeg_bin: &str, input_path: &Path) -> Result<(u32, u32)> {
        // Ưu tiên đọc header bằng image crate với guessed format (nhanh và chính xác)
        if let Ok(dims) = probe_image_dimensions_robust(input_path) {
            return Ok(dims);
        }
        let input = input_path.to_string_lossy().to_string();
        let output = process_util::std_cmd(ffmpeg_bin)
            .args(["-i", input.as_str(), "-f", "null", "-"])
            .output()?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        let mut width = 0u32;
        let mut height = 0u32;
        for line in stderr.lines() {
            if line.contains("Video:") {
                if let Some(dim_part) = line.split_whitespace().find(|s| s.contains('x')) {
                    let dims: Vec<&str> = dim_part.split('x').collect();
                    if dims.len() == 2 {
                        if let Ok(w) = dims[0].parse::<u32>() {
                            width = w;
                        }
                        // Trim dấu phẩy cuối ("800x1200,") — ffmpeg in kèm fps đằng sau
                        if let Ok(h) = dims[1].trim_end_matches(',').parse::<u32>() {
                            height = h;
                        }
                    }
                }
                break;
            }
        }
        if width == 0 || height == 0 {
            return Err(anyhow!("Không đọc được kích thước ảnh: {}", input));
        }
        Ok((width, height))
    }
    pub fn get_image_info(ffmpeg_bin: &str, input_path: &Path) -> Result<ImageInfo> {
        let output = process_util::std_cmd(ffmpeg_bin)
            .args(["-i", input_path.to_str().unwrap()])
            .output()?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        let mut info = ImageInfo::default();
        for line in stderr.lines() {
            if line.contains("Video:") {
                let parts: Vec<&str> = line.split_whitespace().collect();
                for (i, part) in parts.iter().enumerate() {
                    if part.contains('x') && i > 0 {
                        let dims: Vec<&str> = part.split('x').collect();
                        if dims.len() == 2 {
                            if let Ok(w) = dims[0].parse::<u32>() {
                                info.width = w;
                            }
                            if let Ok(h) = dims[1].trim_end_matches(',').parse::<u32>() {
                                info.height = h;
                            }
                        }
                    }
                }
                break;
            }
        }
        Ok(info)
    }
}
#[derive(Debug, Default)]
pub struct ImageInfo {
    pub width: u32,
    pub height: u32,
}
#[cfg(test)]
mod tests {
    #[test]
    fn chapter_increment_preserves_series_id() {
        let url = "https://truyenggvn.com/truyen-tranh/thuc-tinh-toan-chuc-18865-chap-1.html";
        assert_eq!(
            super::increment_chapter_url(url).unwrap(),
            "https://truyenggvn.com/truyen-tranh/thuc-tinh-toan-chuc-18865-chap-2.html"
        );
        assert_eq!(
            super::reader_chapter_identity(url),
            Some(("18865".into(), "1".into()))
        );
        assert_eq!(
            super::increment_chapter_url("https://example.com/111/chapter-11.html").unwrap(),
            "https://example.com/111/chapter-12.html"
        );

        let url0 = "https://truyenggvn.com/truyen-tranh/do-de-cua-ta-deu-la-dai-phan-phai-13414-chap-0.html";
        assert_eq!(
            super::reader_chapter_identity(url0),
            Some(("13414".into(), "0".into()))
        );
        assert_eq!(super::increment_chapter_url(url0).unwrap(), "https://truyenggvn.com/truyen-tranh/do-de-cua-ta-deu-la-dai-phan-phai-13414-chap-1.html");

        // Verify CDN image path matching (including fix1-0, fix-1, chap lẻ 340.1, etc.)
        assert!(super::is_chapter_image_path(
            "/13414/fix1-0/0.jpg",
            "13414",
            "0"
        ));
        assert!(super::is_chapter_image_path(
            "/13414/fix1-1/0.jpg",
            "13414",
            "1"
        ));
        assert!(super::is_chapter_image_path("/18865/1/0.jpg", "18865", "1"));
        assert!(super::is_chapter_image_path(
            "/11951/340.1/chap_11951-time.PNG",
            "11951",
            "340"
        ));
        assert!(super::is_chapter_image_path(
            "/11951/fix1-340.1/chap_11951-time.PNG",
            "11951",
            "340"
        ));
        assert!(!super::is_chapter_image_path(
            "/13414/fix1-0/0.jpg",
            "13414",
            "1"
        ));
        assert!(!super::is_chapter_image_path(
            "/18865/10/0.jpg",
            "18865",
            "1"
        ));
        assert!(!super::is_chapter_image_path(
            "/11951/341.1/chap_11951-time.PNG",
            "11951",
            "340"
        ));
        assert!(!super::is_chapter_image_path(
            "/ebook/190x247/cover.jpg",
            "13414",
            "0"
        ));

        // CDN thư mục ngày (img.truyenvua.com/{date}/chap_{series}-...) không có segment series:
        // nhận theo tên file để không bỏ trắng các chap 354+ của Vạn Cổ Tối Cường Tông
        assert!(super::is_chapter_image_path(
            "/07-09-2024/chap_11262-time_1725721158-66dc6a463cbda.jpeg",
            "11262",
            "354"
        ));
        assert!(!super::is_chapter_image_path(
            "/07-09-2024/other_99999-time_1.jpeg",
            "11262",
            "354"
        ));
    }

    use super::*;

    #[test]
    fn workflow_session_id_validation_rejects_path_traversal() {
        assert!(is_valid_session_id("session_abc-123"));
        assert!(is_valid_session_id("s1"));
        assert!(!is_valid_session_id(""));
        assert!(!is_valid_session_id(".."));
        assert!(!is_valid_session_id("../escape"));
        assert!(!is_valid_session_id("..\\escape"));
        assert!(!is_valid_session_id("C:\\Windows"));
        assert!(!is_valid_session_id("a/b"));
        assert!(!is_valid_session_id("a\\b"));
        assert!(!is_valid_session_id("session.json"));
        assert!(!is_valid_session_id(&"a".repeat(101)));
        assert!(is_valid_session_id(&"a".repeat(100)));
    }

    fn workflow_service_with_base(base_dir: PathBuf) -> ImageWorkflowService {
        ImageWorkflowService::new_for_tests(base_dir)
    }

    #[tokio::test]
    async fn workflow_session_file_ops_ignore_traversal_ids() {
        let root = std::env::temp_dir().join(format!("mk-wf-traversal-{}", uuid::Uuid::new_v4()));
        let base = root.join("sessions");
        std::fs::create_dir_all(&base).unwrap();
        let victim = root.join("victim");
        std::fs::create_dir_all(&victim).unwrap();
        std::fs::write(victim.join("keep.txt"), b"keep").unwrap();
        let svc = workflow_service_with_base(base.clone());

        // Id đi ngược ra ngoài base_dir: mọi thao tác file phải là no-op (không xoá victim).
        let traversal = format!("..{}\\victim", std::path::MAIN_SEPARATOR);
        assert!(!svc.delete_session(&traversal).await);
        assert!(victim.join("keep.txt").exists());
        assert!(svc.load_session_from_disk(&traversal).is_none());
        assert!(svc
            .update_session(&traversal, |s| s.status = "hacked".into())
            .await
            .is_none());
        assert!(svc
            .begin_exclusive_operation(&traversal, "cropping")
            .await
            .is_err());
        let mut evil = default_session(&traversal, None);
        evil.watermarks_cleaned = true;
        svc.save_session_to_disk(&evil);
        assert!(!root.join("victim").join("session.json").exists());

        // Id hợp lệ: ghi/đọc/xoá hoạt động bình thường, giới hạn trong base_dir.
        let ok = default_session("session_ok-1", None);
        svc.save_session_to_disk(&ok);
        assert!(base.join("session_ok-1").join("session.json").exists());
        assert!(svc.load_session_from_disk("session_ok-1").is_some());
        assert!(svc.delete_session("session_ok-1").await);
        assert!(!base.join("session_ok-1").exists());

        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn test_crop_slice_preserves_pixels_across_source_boundary() {
        let root = std::env::temp_dir().join(format!(
            "mk-studio-crop-boundary-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let source_dir = root.join("source");
        let output_dir = root.join("output");
        std::fs::create_dir_all(&source_dir).unwrap();

        let mut top = image::RgbImage::new(4, 30);
        top.pixels_mut()
            .for_each(|pixel| *pixel = image::Rgb([220, 10, 10]));
        let mut bottom = image::RgbImage::new(4, 30);
        bottom
            .pixels_mut()
            .for_each(|pixel| *pixel = image::Rgb([10, 10, 220]));
        let top_path = source_dir.join("top.png");
        let bottom_path = source_dir.join("bottom.jpg");
        top.save(&top_path).unwrap();
        bottom
            .save_with_format(&bottom_path, image::ImageFormat::WebP)
            .unwrap();
        assert!(
            image::open(&bottom_path).is_err(),
            "Legacy extension-based decoder must reproduce the failure"
        );
        assert_eq!(
            probe_image_dimensions_robust(&bottom_path).unwrap(),
            (4, 30)
        );

        let files = vec![
            DownloadCropFile {
                index: 0,
                name: "top.png".to_string(),
                path: top_path.to_string_lossy().to_string(),
                asset_url: String::new(),
                width: 4,
                height: 30,
            },
            DownloadCropFile {
                index: 1,
                name: "bottom.jpg".to_string(),
                path: bottom_path.to_string_lossy().to_string(),
                asset_url: String::new(),
                width: 4,
                height: 30,
            },
        ];

        let frames = ImageWorkflowService::execute_crop_slices(
            "ffmpeg",
            &files,
            &[15.0, 35.0],
            &[],
            &output_dir,
        )
        .unwrap();
        let boundary_frame = image::ImageReader::open(&frames[1].path)
            .unwrap()
            .decode()
            .unwrap()
            .to_rgb8();
        assert_eq!(boundary_frame.dimensions(), (4, 20));
        let upper = boundary_frame.get_pixel(0, 14).0;
        let lower = boundary_frame.get_pixel(0, 15).0;
        assert!(upper[0] > upper[2]);
        assert!(lower[2] > lower[0]);

        let mut legacy_files = files.clone();
        for file in &mut legacy_files {
            file.width = FALLBACK_IMAGE_WIDTH;
            file.height = FALLBACK_IMAGE_HEIGHT;
        }
        let migrated = ImageWorkflowService::execute_crop_slices(
            "ffmpeg",
            &legacy_files,
            &[600.0, 1800.0],
            &[],
            &output_dir,
        )
        .unwrap();
        assert_eq!(
            migrated
                .iter()
                .map(|f| (f.width, f.height))
                .collect::<Vec<_>>(),
            vec![(4, 15), (4, 30), (4, 15)]
        );
        let seam = open_image_robust(&migrated[1].path).unwrap().to_rgb8();
        assert!(seam.get_pixel(0, 14)[0] > seam.get_pixel(0, 14)[2]);
        assert!(seam.get_pixel(0, 15)[2] > seam.get_pixel(0, 15)[0]);

        let kept = ImageWorkflowService::execute_crop_slices(
            "ffmpeg",
            &files,
            &[15.0, 35.0],
            &[1],
            &output_dir,
        )
        .unwrap();
        assert_eq!(
            kept.iter().map(|f| f.height).collect::<Vec<_>>(),
            vec![15, 25]
        );
        assert_eq!(kept[1].path.file_name().unwrap(), "frame_0002.jpg");

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_crop_slice_invalid_source_preserves_previous_output() {
        let root = std::env::temp_dir().join(format!("mk-crop-invalid-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        let output = root.join("frame_0001.jpg");
        std::fs::write(&output, b"previous export").unwrap();
        let input = root.join("invalid.jpg");
        std::fs::write(&input, b"invalid image").unwrap();
        let mut files = vec![DownloadCropFile {
            index: 0,
            name: "invalid.jpg".into(),
            path: input.to_string_lossy().into(),
            asset_url: String::new(),
            width: 4,
            height: 20,
        }];
        assert!(
            ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &[], &[], &root).is_err()
        );
        assert_eq!(std::fs::read(&output).unwrap(), b"previous export");
        // A genuine white source is valid, including when a user keeps a gutter.
        image::RgbImage::from_pixel(4, 20, image::Rgb([255, 255, 255]))
            .save(&input)
            .unwrap();
        files[0].height = 21;
        assert!(
            ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &[], &[], &root).is_err()
        );
        assert_eq!(std::fs::read(&output).unwrap(), b"previous export");
        files[0].height = 20;
        let frames =
            ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &[], &[], &root).unwrap();
        assert_eq!(frames.len(), 1);
        assert!(open_image_robust(&frames[0].path)
            .unwrap()
            .to_rgb8()
            .pixels()
            .all(|p| p.0 == [255; 3]));
        files[0].path = output.to_string_lossy().into();
        let previous = std::fs::read(&output).unwrap();
        assert!(
            ImageWorkflowService::execute_crop_slices("ffmpeg", &files, &[], &[], &root).is_err()
        );
        assert_eq!(std::fs::read(&output).unwrap(), previous);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_crop_slice_cancel_preserves_previous_output_and_cleans_staging() {
        let root = std::env::temp_dir().join(format!("mk-crop-cancel-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let input = root.join("src_01.png");
        image::RgbImage::from_pixel(40, 80, image::Rgb([12, 34, 56]))
            .save(&input)
            .unwrap();
        let previous_out = root.join("frame_0001.jpg");
        std::fs::write(&previous_out, b"keep-previous-frame").unwrap();

        let files = vec![DownloadCropFile {
            index: 0,
            name: "src_01.png".into(),
            path: input.to_string_lossy().into(),
            asset_url: String::new(),
            width: 40,
            height: 80,
        }];
        let cancel_flag = AtomicBool::new(true);
        let err = ImageWorkflowService::execute_crop_slices_with_options(
            "ffmpeg",
            &files,
            &[40.0],
            &[],
            &root,
            None,
            Some(&cancel_flag),
        )
        .unwrap_err();
        assert!(err.to_string().contains("Đã hủy"));
        assert_eq!(std::fs::read(&previous_out).unwrap(), b"keep-previous-frame");
        let has_staging = std::fs::read_dir(&root)
            .unwrap()
            .flatten()
            .any(|e| e.file_name().to_string_lossy().starts_with(".mk_crop_staging_"));
        assert!(!has_staging, "Thư mục staging phải được dọn sạch khi hủy");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_compute_heuristic_cuts_respects_cancel_flag() {
        let root = std::env::temp_dir().join(format!("mk-heuristic-cancel-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let input = root.join("src_01.png");
        image::RgbImage::from_pixel(40, 80, image::Rgb([255, 255, 255]))
            .save(&input)
            .unwrap();
        let files = vec![DownloadCropFile {
            index: 0,
            name: "src_01.png".into(),
            path: input.to_string_lossy().into(),
            asset_url: String::new(),
            width: 40,
            height: 80,
        }];
        let cancel_flag = AtomicBool::new(true);
        let err = ImageWorkflowService::compute_heuristic_cuts_with_options(
            &files,
            80,
            None,
            Some(&cancel_flag),
        )
        .unwrap_err();
        assert!(err.to_string().contains("Đã hủy"));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_webp_with_jpg_extension() {
        let p = Path::new("G:/My Drive/1.Manhua/3.Ta Trời Sinh Là Nhân Vật Phản Diện/rawimage/raw281-300/0132.jpg");
        if p.exists() {
            let dims =
                probe_image_dimensions_robust(p).expect("probe_image_dimensions_robust failed");
            println!("Probe dimensions: {:?}", dims);
            assert_eq!(dims, (1080, 844));

            let probe_default = probe_image_dimensions(p).expect("probe_image_dimensions failed");
            assert_eq!(probe_default, (1080, 844));

            let img = open_image_robust(p).expect("open_image_robust failed");
            println!("Decoded size: {}x{}", img.width(), img.height());
            assert_eq!((img.width(), img.height()), (1080, 844));

            // Test cropping slice (cắt thử 100..500)
            let sub = img.crop_imm(0, 100, img.width(), 400);
            assert_eq!(sub.width(), 1080);
            assert_eq!(sub.height(), 400);
            println!("Crop slice test passed: {}x{}", sub.width(), sub.height());
        }
    }

    #[test]
    fn test_compute_heuristic_cuts_multiframe() {
        let files = vec![DownloadCropFile {
            index: 0,
            name: "0001.jpg".to_string(),
            path: "non_existent.jpg".to_string(),
            asset_url: "/assets/1".to_string(),
            width: 800,
            height: 1200,
        }];

        let (cuts, confs, reasons, _) = ImageWorkflowService::compute_heuristic_cuts(&files, 1200);
        assert!(cuts.is_empty());
        assert_eq!(cuts.len(), confs.len());
        assert_eq!(cuts.len(), reasons.len());
    }

    #[test]
    fn heuristic_requires_solid_rows_and_ignores_small_spans() {
        let temp =
            std::env::temp_dir().join(format!("mk-crop-solid-spans-{}.png", std::process::id()));
        // Tạo ảnh giả lập cao 120px:
        // 0..20: nội dung tranh
        // 20..50: rãnh trắng nén JPEG [248, 250, 252] (dày 30px >= 25px) -> CẮM DAO
        // 50..70: nội dung tranh (có khoảng trắng nhỏ 60..66 dày 6px < 25px) -> KHÔNG CẮM DAO
        // 70..100: rãnh đen nén JPEG [2, 5, 8] (dày 30px >= 25px) -> CẮM DAO
        // 100..120: nội dung tranh
        let mut image = image::RgbImage::from_pixel(40, 120, image::Rgb([80, 90, 100]));
        for y in 20..50 {
            for x in 0..40 {
                image.put_pixel(x, y, image::Rgb([250, 251, 249]));
            }
        }
        for y in 60..66 {
            for x in 0..40 {
                image.put_pixel(x, y, image::Rgb([255, 255, 255]));
            }
        }
        for y in 70..100 {
            for x in 0..40 {
                image.put_pixel(x, y, image::Rgb([3, 5, 2]));
            }
        }
        image.save(&temp).unwrap();
        let files = vec![DownloadCropFile {
            index: 0,
            name: "test.png".to_string(),
            path: temp.to_string_lossy().into_owned(),
            asset_url: String::new(),
            width: 40,
            height: 120,
        }];
        let (cuts, _, _, excluded) = ImageWorkflowService::compute_heuristic_cuts(&files, 120);
        let _ = std::fs::remove_file(temp);

        // Rãnh 20..50 (30px) có dao
        assert!(cuts.iter().any(|&c| c >= 21.0 && c <= 49.0));
        // Khoảng hở 60..66 (6px giữa thoại) KHÔNG ĐƯỢC có dao
        assert!(!cuts.iter().any(|&c| c >= 60.0 && c <= 66.0));
        // Rãnh đen 70..100 (30px) có dao
        assert!(cuts.iter().any(|&c| c >= 71.0 && c <= 99.0));
        assert!(excluded.is_empty());
    }

    #[test]
    fn heuristic_scans_full_width_white_rows_and_creates_safe_cuts() {
        let temp =
            std::env::temp_dir().join(format!("mk-crop-heuristic-{}.png", std::process::id()));
        let mut image = image::GrayImage::new(40, 400);
        for y in 0..400 {
            let value = if (120..240).contains(&y) { 255 } else { 120 };
            for x in 0..40 {
                image.put_pixel(x, y, image::Luma([value]));
            }
        }
        image.save(&temp).unwrap();
        let files = vec![DownloadCropFile {
            index: 0,
            name: "test.png".to_string(),
            path: temp.to_string_lossy().into_owned(),
            asset_url: String::new(),
            width: 40,
            height: 400,
        }];

        let (cuts, _, _, excluded) = ImageWorkflowService::compute_heuristic_cuts(&files, 400);
        let _ = std::fs::remove_file(temp);
        assert_eq!(cuts, vec![128.0, 232.0]);
        assert_eq!(excluded.len(), 1);
        assert_eq!(excluded[0]["start"], 128);
        assert_eq!(excluded[0]["end"], 232);
    }

    #[test]
    fn heuristic_does_not_cut_through_ink() {
        let temp =
            std::env::temp_dir().join(format!("mk-crop-long-white-{}.png", std::process::id()));
        let mut image = image::GrayImage::from_pixel(40, 1200, image::Luma([120]));
        for y in 220..820 {
            for x in 0..40 {
                image.put_pixel(x, y, image::Luma([255]));
            }
        }
        image.save(&temp).unwrap();
        let files = vec![DownloadCropFile {
            index: 0,
            name: "test.png".to_string(),
            path: temp.to_string_lossy().into_owned(),
            asset_url: String::new(),
            width: 40,
            height: 1200,
        }];
        let (cuts, _, _, excluded) = ImageWorkflowService::compute_heuristic_cuts(&files, 1200);
        assert_eq!(cuts, vec![228.0, 812.0]);
        assert_eq!(excluded.len(), 1);

        // A speech bubble interrupts the white band, so cuts are safe around it.
        for y in 470..550 {
            image.put_pixel(20, y, image::Luma([0]));
        }
        image.save(&temp).unwrap();
        let (cuts_with_content, _, _, _) =
            ImageWorkflowService::compute_heuristic_cuts_with_progress(&files, 1200, None);
        let _ = std::fs::remove_file(temp);
        assert!(!cuts_with_content
            .iter()
            .any(|&y| (470.0..550.0).contains(&y)));
    }

    #[test]
    fn crop_draft_preserves_kept_ranges_and_loads_older_sessions() {
        let draft = DownloadCropDraft {
            manual_kept_ranges: vec![serde_json::json!({ "start": 104, "end": 200 })],
            ..DownloadCropDraft::default()
        };
        let mut saved = serde_json::to_value(&draft).unwrap();
        let restored: DownloadCropDraft = serde_json::from_value(saved.clone()).unwrap();
        assert_eq!(restored.manual_kept_ranges, draft.manual_kept_ranges);
        saved.as_object_mut().unwrap().remove("manual_kept_ranges");
        // Version 2.0.19 mixed automatic content protection into kept_ranges.
        saved["kept_ranges"] = serde_json::json!([{ "start": 0, "end": 1200 }]);
        let legacy: DownloadCropDraft = serde_json::from_value(saved).unwrap();
        assert!(legacy.manual_kept_ranges.is_empty());
    }

    #[test]
    fn test_merge_excluded_ranges_and_interior_cuts() {
        // Hai khoảng kề nhau (chênh 2px <= tol 6) gộp thành một
        let ranges = vec![(100, 150), (152, 200), (500, 600)];
        let merged = ImageWorkflowService::merge_excluded_ranges(ranges, 6);
        assert_eq!(merged, vec![(100, 200), (500, 600)]);

        // Dao nằm CHỘT bên trong vùng gộp bị loại; dao biên (ngoài [s,e]) giữ lại
        let cuts = vec![99usize, 101, 150, 151, 205, 499];
        let kept: Vec<usize> = cuts
            .into_iter()
            .filter(|&c| !merged.iter().any(|&(s, e)| c > s && c < e))
            .collect();
        assert_eq!(kept, vec![99, 205, 499]);

        // Khoảng hở lớn hơn tol thì KHÔNG gộp
        let ranges = vec![(0, 50), (60, 100)];
        let merged = ImageWorkflowService::merge_excluded_ranges(ranges, 6);
        assert_eq!(merged, vec![(0, 50), (60, 100)]);
    }
    #[tokio::test]
    async fn test_session_lifecycle() {
        let test_root = std::env::temp_dir()
            .join(format!("mk-image-workflow-session-{}", uuid::Uuid::new_v4()));
        let svc = ImageWorkflowService::new_for_tests(test_root.join("download_crop"));
        let s = svc.get_or_create_session("s1", Some("editor")).await;
        assert_eq!(s.session_id, "s1");
        assert_eq!(s.launch_origin, "editor");
        let updated = svc
            .update_session("s1", |data| {
                data.status = "downloaded".to_string();
                data.stitched_height = 2400;
            })
            .await;
        assert!(updated.is_some());
        assert_eq!(updated.unwrap().status, "downloaded");
        let retrieved = svc.get_session("s1").await;
        assert!(retrieved.is_some());
        assert_eq!(retrieved.unwrap().stitched_height, 2400);
        let _ = std::fs::remove_dir_all(test_root);
    }

    #[test]
    fn test_find_whitespace_cut_ys_dual_mode() {
        let mut row_means = Vec::new();
        // 0..100: nội dung (độ sáng 120.0)
        row_means.extend(vec![120.0f32; 100]);
        // 100..200: rãnh trắng đủ rộng
        row_means.extend(vec![255.0f32; 100]);
        // 200..300: nội dung (120.0)
        row_means.extend(vec![120.0f32; 100]);
        // 300..400: rãnh tối đủ rộng
        row_means.extend(vec![5.0f32; 100]);
        // 400..500: nội dung (120.0)
        row_means.extend(vec![120.0f32; 100]);

        let h = row_means.len();
        let (cuts, excluded) = ImageWorkflowService::find_whitespace_cut_ys(&row_means, h);

        // Phải tìm thấy cả rãnh sáng lẫn rãnh tối
        assert_eq!(excluded.len(), 2);
        assert_eq!(cuts.len(), 4);

        // Rãnh sáng Y=100..199, dịch dao vào trong rãnh chết
        assert_eq!(cuts[0], 108);
        assert_eq!(cuts[1], 191);

        // Rãnh tối Y=300..399, dịch dao vào trong rãnh chết
        assert_eq!(cuts[2], 308);
        assert_eq!(cuts[3], 391);
    }
}
