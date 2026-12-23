use std::path::{Component, Path as StdPath, PathBuf};
use std::process::Stdio;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use std::time::{Duration, Instant};

use axum::{
    extract::DefaultBodyLimit,
    extract::{Path, Query, Request, State},
    http::{header, HeaderMap, HeaderName, HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{any, get, post},
    Json, Router,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, BufReader},
    net::TcpListener,
    sync::{Mutex, Semaphore},
    task::JoinHandle,
};
use uuid::Uuid;

use crate::image_workflow::{
    supported_image_extension, DownloadCropSessionData, ImageWorkflowService,
};

const SHARE_DURATION: Duration = Duration::from_secs(2 * 60 * 60);
const MAX_IMAGE_BYTES: u64 = 32 * 1024 * 1024;
const MAX_BODY_BYTES: usize = 16 * 1024 * 1024;
const COOKIE_NAME: &str = "mk_crop_web";

pub(crate) struct StaticSource {
    pub(crate) app_handle: Option<tauri::AppHandle>,
    pub(crate) dist_dir: Option<PathBuf>,
}

impl StaticSource {
    pub(crate) fn from_app(app_handle: tauri::AppHandle) -> Self {
        let mut candidates = Vec::new();
        if let Some(cwd) = cfg!(debug_assertions)
            .then(|| std::env::current_dir().ok())
            .flatten()
        {
            candidates.push(cwd.join("dist"));
            candidates.push(cwd.join("..").join("dist"));
        }
        let dist_dir = candidates
            .into_iter()
            .find(|dir| dir.join("index.html").is_file());
        Self {
            app_handle: Some(app_handle),
            dist_dir,
        }
    }

    fn read(&self, rel: &str) -> Option<(Vec<u8>, &'static str)> {
        let clean = rel.trim_start_matches('/');
        if clean.is_empty() || clean.contains('\\') || clean.contains('\0') {
            return None;
        }
        if StdPath::new(clean)
            .components()
            .any(|c| !matches!(c, Component::Normal(_)))
        {
            return None;
        }
        let bytes = if let Some(dir) = &self.dist_dir {
            let root = std::fs::canonicalize(dir).ok()?;
            let asset = std::fs::canonicalize(root.join(clean)).ok();
            asset
                .filter(|p| p.starts_with(&root))
                .and_then(|p| std::fs::read(p).ok())
        } else {
            None
        }
        .or_else(|| {
            self.app_handle
                .as_ref()
                .and_then(|app| app.asset_resolver().get(clean.to_string()))
                .map(|asset| asset.bytes.to_owned())
        })?;
        Some((bytes, mime_for_static(clean)))
    }
}

fn mime_for_static(path: &str) -> &'static str {
    let lower = path.to_ascii_lowercase();
    if lower.ends_with(".html") {
        "text/html; charset=utf-8"
    } else if lower.ends_with(".js") || lower.ends_with(".mjs") {
        "text/javascript; charset=utf-8"
    } else if lower.ends_with(".css") {
        "text/css; charset=utf-8"
    } else if lower.ends_with(".svg") {
        "image/svg+xml"
    } else if lower.ends_with(".png") {
        "image/png"
    } else if lower.ends_with(".jpg") || lower.ends_with(".jpeg") {
        "image/jpeg"
    } else if lower.ends_with(".webp") {
        "image/webp"
    } else if lower.ends_with(".woff2") {
        "font/woff2"
    } else if lower.ends_with(".woff") {
        "font/woff"
    } else if lower.ends_with(".ttf") {
        "font/ttf"
    } else if lower.ends_with(".json") {
        "application/json; charset=utf-8"
    } else if lower.ends_with(".ico") {
        "image/x-icon"
    } else {
        "application/octet-stream"
    }
}

struct Review {
    service: Arc<ImageWorkflowService>,
    session: DownloadCropSessionData,
    source_root: PathBuf,
    local_api_base_url: String,
    local_api_token: String,
    static_source: StaticSource,
    client: reqwest::Client,
    token: String,
    expires: Instant,
    active: AtomicBool,
    image_slots: Semaphore,
}

impl Review {
    fn new(
        service: Arc<ImageWorkflowService>,
        session: DownloadCropSessionData,
        local_api_base_url: String,
        local_api_token: String,
        static_source: StaticSource,
    ) -> Result<Self, String> {
        if session.downloaded_files.is_empty()
            || session.files_stale
            || session.stitched_height == 0
        {
            return Err("Phiên cắt chưa có bộ ảnh hợp lệ.".into());
        }
        let root = std::fs::canonicalize(&session.download_dir)
            .map_err(|_| "Không tìm thấy thư mục ảnh của phiên cắt.")?;
        if static_source.read("index.html").is_none() {
            return Err(
                "Chưa có bản build giao diện web (dist/). Hãy chạy `npm run build` hoặc dùng bản cài."
                    .into(),
            );
        }
        let client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(|_| "Không khởi tạo được kết nối nội bộ.".to_string())?;
        Ok(Self {
            service,
            session,
            source_root: root,
            local_api_base_url: local_api_base_url.trim_end_matches('/').to_string(),
            local_api_token,
            static_source,
            client,
            token: format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple()),
            expires: Instant::now() + SHARE_DURATION,
            active: AtomicBool::new(true),
            image_slots: Semaphore::new(16),
        })
    }

    async fn is_current(&self) -> bool {
        self.active.load(Ordering::Acquire)
            && Instant::now() < self.expires
            && self
                .service
                .has_review_inputs(&self.session.session_id, &self.session.input_revision)
                .await
    }

    fn matches_token(&self, headers: &HeaderMap, query_token: Option<&str>) -> bool {
        let from_auth = headers
            .get(header::AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.strip_prefix("Bearer "));
        let from_header = headers.get("x-mk-token").and_then(|v| v.to_str().ok());
        let from_cookie = headers
            .get(header::COOKIE)
            .and_then(|v| v.to_str().ok())
            .and_then(|raw| {
                raw.split(';').find_map(|part| {
                    let (k, v) = part.trim().split_once('=')?;
                    (k.trim() == COOKIE_NAME).then_some(v.trim())
                })
            });
        [from_auth, from_header, query_token, from_cookie]
            .into_iter()
            .flatten()
            .any(|candidate| candidate == self.token)
    }
}

fn router(review: Arc<Review>) -> Router {
    let protected_api = Router::new()
        .route("/workflows/download-crop/{id}", get(web_session))
        .route("/workflows/download-crop/{id}/crop/draft", post(web_draft))
        .route("/workflows/download-crop/{id}/suggest", post(web_suggest))
        .route(
            "/assets/preview/crop-source/{index}",
            get(serve_session_asset),
        )
        .layer(DefaultBodyLimit::max(MAX_BODY_BYTES))
        .route_layer(middleware::from_fn_with_state(review.clone(), authorize))
        .with_state(review.clone());

    Router::new()
        .route("/", get(serve_index))
        .route("/index.html", get(serve_index))
        .route("/__crop_web/auth", post(web_auth))
        .route("/assets/{*path}", get(serve_static_asset))
        .merge(protected_api)
        .fallback(any(serve_static_fallback))
        .layer(middleware::from_fn(web_headers))
        .with_state(review)
}

async fn web_headers(request: Request, next: Next) -> Response {
    let mut response = next.run(request).await;
    let headers = response.headers_mut();
    for (name, value) in [
        (header::REFERRER_POLICY, "no-referrer"),
        (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (
            HeaderName::from_static("x-robots-tag"),
            "noindex, nofollow",
        ),
        (
            header::CONTENT_SECURITY_POLICY,
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob: data:; font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        ),
    ] {
        headers.entry(name).or_insert(HeaderValue::from_static(value));
    }
    response
}

#[derive(serde::Deserialize)]
struct TokenQuery {
    token: Option<String>,
}

async fn authorize(
    State(review): State<Arc<Review>>,
    Query(query): Query<TokenQuery>,
    request: Request,
    next: Next,
) -> Response {
    if !review.matches_token(request.headers(), query.token.as_deref()) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    if !review.is_current().await {
        return StatusCode::GONE.into_response();
    }
    next.run(request).await
}

async fn web_auth(State(review): State<Arc<Review>>, headers: HeaderMap) -> Response {
    if !review.matches_token(&headers, None) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    if !review.is_current().await {
        return StatusCode::GONE.into_response();
    }
    let is_https = headers
        .get("x-forwarded-proto")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.eq_ignore_ascii_case("https"));
    let cookie = format!(
        "{COOKIE_NAME}={}; HttpOnly; SameSite=Strict; Path=/; Max-Age={}{}",
        review.token,
        SHARE_DURATION.as_secs(),
        if is_https { "; Secure" } else { "" }
    );
    let mut response = Json(serde_json::json!({
        "ok": true,
        "data": {
            "session_id": review.session.session_id,
            "launch_origin": "start_screen"
        }
    }))
    .into_response();
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    if let Ok(val) = HeaderValue::from_str(&cookie) {
        response.headers_mut().insert(header::SET_COOKIE, val);
    }
    response
}

async fn serve_index(State(review): State<Arc<Review>>) -> Response {
    match review.static_source.read("index.html") {
        Some((bytes, mime)) => (
            [
                (header::CONTENT_TYPE, mime),
                (header::CACHE_CONTROL, "no-store"),
            ],
            bytes,
        )
            .into_response(),
        None => StatusCode::NOT_FOUND.into_response(),
    }
}

async fn serve_static_fallback(State(review): State<Arc<Review>>, request: Request) -> Response {
    if request.method() != Method::GET && request.method() != Method::HEAD {
        return StatusCode::NOT_FOUND.into_response();
    }
    let path = request.uri().path().trim_start_matches('/');
    if path != "vite.svg" {
        return StatusCode::NOT_FOUND.into_response();
    }
    match review.static_source.read(path) {
        Some((bytes, mime)) => (
            [
                (header::CONTENT_TYPE, mime),
                (header::CACHE_CONTROL, "public, max-age=3600"),
            ],
            bytes,
        )
            .into_response(),
        None => StatusCode::NOT_FOUND.into_response(),
    }
}

async fn serve_static_asset(
    State(review): State<Arc<Review>>,
    Path(path): Path<String>,
) -> Response {
    match review.static_source.read(&format!("assets/{path}")) {
        Some((bytes, mime)) => ([(header::CONTENT_TYPE, mime)], bytes).into_response(),
        None => StatusCode::NOT_FOUND.into_response(),
    }
}

async fn serve_session_asset(
    State(review): State<Arc<Review>>,
    Path(index): Path<usize>,
) -> Response {
    let Some(file) = review.session.downloaded_files.get(index) else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let _slot = match review.image_slots.try_acquire() {
        Ok(slot) => slot,
        Err(_) => return StatusCode::TOO_MANY_REQUESTS.into_response(),
    };
    if !StdPath::new(&file.path).is_absolute() {
        return StatusCode::NOT_FOUND.into_response();
    }
    let canonical = match tokio::fs::canonicalize(&file.path).await {
        Ok(path) => path,
        Err(_) => return StatusCode::NOT_FOUND.into_response(),
    };
    if !canonical.starts_with(&review.source_root) {
        return StatusCode::NOT_FOUND.into_response();
    }
    let meta = match tokio::fs::metadata(&canonical).await {
        Ok(m) => m,
        Err(_) => return StatusCode::NOT_FOUND.into_response(),
    };
    if !meta.is_file() || meta.len() > MAX_IMAGE_BYTES {
        return StatusCode::NOT_FOUND.into_response();
    }
    let file = match tokio::fs::File::open(&canonical).await {
        Ok(f) => f,
        Err(_) => return StatusCode::NOT_FOUND.into_response(),
    };
    let mut bytes = Vec::new();
    if file
        .take(MAX_IMAGE_BYTES + 1)
        .read_to_end(&mut bytes)
        .await
        .is_err()
        || bytes.len() as u64 > MAX_IMAGE_BYTES
    {
        return StatusCode::NOT_FOUND.into_response();
    }
    if !review.is_current().await {
        return StatusCode::GONE.into_response();
    }
    let mime = match supported_image_extension(&bytes) {
        Some("jpg") => "image/jpeg",
        Some("png") => "image/png",
        Some("webp") => "image/webp",
        Some("gif") => "image/gif",
        Some("avif") => "image/avif",
        _ => return StatusCode::NOT_FOUND.into_response(),
    };
    (
        [
            (header::CONTENT_TYPE, mime),
            (header::CACHE_CONTROL, "no-store"),
        ],
        bytes,
    )
        .into_response()
}

async fn web_session(State(review): State<Arc<Review>>, Path(id): Path<String>) -> Response {
    if id != review.session.session_id {
        return StatusCode::NOT_FOUND.into_response();
    }
    let Some(session) = review.service.get_session(&id).await else {
        return StatusCode::GONE.into_response();
    };
    if session.input_revision != review.session.input_revision || session.files_stale {
        return StatusCode::GONE.into_response();
    }
    let files: Vec<_> = session.downloaded_files.iter().enumerate().map(|(index, file)| {
        serde_json::json!({"index": index, "name": file.name, "path": index.to_string(),
            "asset_url": format!("/assets/crop-source/{index}"), "width": file.width, "height": file.height})
    }).collect();
    let draft = session.crop_draft.as_ref().map(|d| serde_json::json!({
        "cuts": d.cuts, "excluded_sections": d.excluded_sections,
        "manual_kept_ranges": d.manual_kept_ranges.iter().map(|r| serde_json::json!({"start":r["start"], "end":r["end"]})).collect::<Vec<_>>(),
        "preview_zoom": d.preview_zoom, "last_edited_y": d.last_edited_y,
        "step": "crop", "blur_areas": []
    }));
    Json(serde_json::json!({"ok": true, "data": {
        "session_id": id, "input_revision": session.input_revision, "status": session.status,
        "launch_origin": "start_screen", "has_open_project": false,
        "downloaded_files": files, "cropped_files": [], "downloaded_count": files.len(),
        "cropped_count": 0, "stitched_width": session.stitched_width,
        "stitched_height": session.stitched_height, "crop_draft": draft,
        "watermarks_cleaned": true
    }}))
    .into_response()
}

#[derive(serde::Deserialize, serde::Serialize)]
struct KeptRange {
    start: f64,
    end: f64,
}

#[derive(serde::Deserialize)]
struct WebDraft {
    cuts: Vec<f64>,
    excluded_sections: Vec<usize>,
    #[serde(default)]
    manual_kept_ranges: Vec<KeptRange>,
    last_edited_y: Option<f64>,
}

async fn web_draft(
    State(review): State<Arc<Review>>,
    Path(id): Path<String>,
    Json(mut draft): Json<WebDraft>,
) -> Response {
    if id != review.session.session_id {
        return StatusCode::NOT_FOUND.into_response();
    }
    let h = f64::from(review.session.stitched_height);
    if draft.cuts.len() > 250_000
        || draft.excluded_sections.len() > draft.cuts.len() + 1
        || draft.manual_kept_ranges.len() > 250_000
        || draft.cuts.iter().any(|y| !(0.0 < *y && *y < h))
        || draft.cuts.windows(2).any(|pair| pair[0] >= pair[1])
        || draft
            .excluded_sections
            .iter()
            .any(|i| *i > draft.cuts.len())
        || draft
            .manual_kept_ranges
            .iter()
            .any(|r| !(0.0 <= r.start && r.start < r.end && r.end <= h))
        || draft.last_edited_y.is_some_and(|y| !(0.0 <= y && y <= h))
    {
        return StatusCode::BAD_REQUEST.into_response();
    }
    draft.excluded_sections.sort_unstable();
    draft.excluded_sections.dedup();
    let Some(_) = review
        .service
        .update_session_if_inputs_match(&review.session, |s| {
            let d = s
                .crop_draft
                .get_or_insert_with(|| crate::image_workflow::DownloadCropDraft {
                    preview_zoom: 0.20,
                    step: "crop".into(),
                    ..Default::default()
                });
            d.cuts = draft.cuts;
            d.excluded_sections = draft.excluded_sections;
            d.manual_kept_ranges = draft
                .manual_kept_ranges
                .into_iter()
                .map(|r| serde_json::json!({"start": r.start, "end": r.end}))
                .collect();
            d.last_edited_y = draft.last_edited_y;
        })
        .await
    else {
        return StatusCode::GONE.into_response();
    };
    Json(serde_json::json!({"ok": true, "data": true})).into_response()
}

async fn web_suggest(State(review): State<Arc<Review>>, Path(id): Path<String>) -> Response {
    if id != review.session.session_id {
        return StatusCode::NOT_FOUND.into_response();
    }
    let Ok(response) = review
        .client
        .post(format!(
            "{}/workflows/download-crop/{id}/suggest",
            review.local_api_base_url
        ))
        .header("X-MK-Token", &review.local_api_token)
        .send()
        .await
    else {
        return StatusCode::BAD_GATEWAY.into_response();
    };
    let Ok(json) = response.json::<serde_json::Value>().await else {
        return StatusCode::BAD_GATEWAY.into_response();
    };
    if !review.is_current().await {
        return StatusCode::GONE.into_response();
    }
    if json["ok"] != true {
        return Json(serde_json::json!({"ok": false, "error": "Không phân khung được phiên cắt."}))
            .into_response();
    }
    let data = &json["data"];
    Json(serde_json::json!({"ok": true, "data": {
        "cuts": data["cuts"], "excluded_ranges": data["excluded_ranges"], "stitched_height": data["stitched_height"]
    }})).into_response()
}

struct Tunnel {
    review: Arc<Review>,
    worker: JoinHandle<()>,
}

impl Drop for Tunnel {
    fn drop(&mut self) {
        self.review.active.store(false, Ordering::Release);
        self.worker.abort();
    }
}

#[derive(Default)]
pub(crate) struct CropWeb(Mutex<Option<Tunnel>>);

impl CropWeb {
    pub(crate) async fn stop(&self) {
        if let Some(mut tunnel) = self.0.lock().await.take() {
            tunnel.review.active.store(false, Ordering::Release);
            tunnel.worker.abort();
            let _ = (&mut tunnel.worker).await;
        }
    }

    pub(crate) async fn start(
        &self,
        service: Arc<ImageWorkflowService>,
        session_id: &str,
        revision: &str,
        local_api_base_url: String,
        local_api_token: String,
        static_source: StaticSource,
    ) -> Result<String, String> {
        let mut active = self.0.lock().await;
        let session = service
            .get_session(session_id)
            .await
            .filter(|s| s.input_revision == revision)
            .ok_or("Phiên cắt đã đổi, hãy tải lại Crop Tool.")?;
        let review = Arc::new(Review::new(
            service,
            session,
            local_api_base_url,
            local_api_token,
            static_source,
        )?);
        if let Some(mut prev) = active.take() {
            prev.review.active.store(false, Ordering::Release);
            prev.worker.abort();
            let _ = (&mut prev.worker).await;
        }
        let program = cloudflared_path().ok_or("Chưa tìm thấy cloudflared. Cài Cloudflare Tunnel rồi mở lại MK Studio (winget install --id Cloudflare.cloudflared -e).")?;
        let listener = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0))
            .await
            .map_err(|_| "Không mở được máy chủ xem ảnh.")?;
        let addr = listener
            .local_addr()
            .map_err(|_| "Không xác định được cổng trang xem.")?;
        let origin = format!("http://{addr}");
        let mut command = crate::process_util::tokio_cmd(program);
        // Ignore existing named-tunnel configs and environment overrides.
        command.args([
            "tunnel",
            "--config",
            if cfg!(windows) { "NUL" } else { "/dev/null" },
            "--no-autoupdate",
            "--url",
            &origin,
        ]);
        for (key, _) in std::env::vars_os() {
            let name = key.to_string_lossy().to_ascii_uppercase();
            if name.starts_with("TUNNEL_") || name.starts_with("CLOUDFLARED_") {
                command.env_remove(&key);
            }
        }
        let mut child = command
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .map_err(|_| "Không chạy được cloudflared.")?;
        let mut lines = BufReader::new(
            child
                .stderr
                .take()
                .ok_or("Không đọc được trạng thái tunnel.")?,
        )
        .lines();
        let (ready, link) = tokio::sync::oneshot::channel();
        let worker_review = review.clone();
        let app = router(review.clone());
        let worker = tokio::spawn(async move {
            tokio::select! {
                _ = async { let _ = axum::serve(listener, app).await; } => {},
                _ = child.wait() => {},
                _ = async {
                    let mut ready = Some(ready);
                    let mut url = None;
                    let mut connected = false;
                    while let Ok(Some(line)) = lines.next_line().await {
                        if ready.is_some() {
                            if let Some(found) = line.split_whitespace().find_map(quick_url) {
                                url = Some(found.to_owned());
                            }
                            connected |= line.contains("Registered tunnel connection");
                            if let Some(url) = url.as_ref().filter(|_| connected) {
                                if let Some(sender) = ready.take() {
                                    let _ = sender.send(format!("{url}/#{}", worker_review.token));
                                }
                            }
                        }
                    }
                } => {},
                _ = async {
                    while worker_review.is_current().await {
                        tokio::time::sleep(Duration::from_secs(2)).await;
                    }
                } => {},
            }
            worker_review.active.store(false, Ordering::Release);
        });
        *active = Some(Tunnel {
            review: review.clone(),
            worker,
        });
        drop(active);
        let result = tokio::time::timeout(Duration::from_secs(35), link).await;
        let mut active = self.0.lock().await;
        if !active
            .as_ref()
            .is_some_and(|tunnel| Arc::ptr_eq(&review, &tunnel.review))
        {
            return Err("Đã dừng mở web.".into());
        }
        match result {
            Ok(Ok(link)) if review.is_current().await => Ok(link),
            result => {
                if let Some(mut prev) = active.take() {
                    prev.review.active.store(false, Ordering::Release);
                    prev.worker.abort();
                    let _ = (&mut prev.worker).await;
                }
                Err(if result.is_err() {
                    "Cloudflare kết nối quá lâu. Hãy thử lại."
                } else {
                    "Không kết nối được tunnel Cloudflare hoặc phiên cắt đã đổi."
                }
                .into())
            }
        }
    }
}

fn quick_url(text: &str) -> Option<&str> {
    let label = text
        .strip_prefix("https://")?
        .strip_suffix(".trycloudflare.com")?;
    (!label.is_empty()
        && label.len() <= 63
        && label
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-'))
    .then_some(text)
}

static BUNDLED_CLOUDFLARED: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();

pub(crate) fn set_bundled_cloudflared(resource_dir: PathBuf) {
    let binary = if cfg!(windows) {
        "cloudflared.exe"
    } else {
        "cloudflared"
    };
    let _ = BUNDLED_CLOUDFLARED.set(resource_dir.join("bin").join(binary));
}

fn cloudflared_path() -> Option<PathBuf> {
    let binary = if cfg!(windows) {
        "cloudflared.exe"
    } else {
        "cloudflared"
    };
    if let Some(path) = BUNDLED_CLOUDFLARED.get().filter(|p| p.is_file()) {
        return Some(path.clone());
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for candidate in [dir.join("bin").join(binary), dir.join(binary)] {
                if candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
    }
    std::env::var_os("PATH")
        .iter()
        .flat_map(std::env::split_paths)
        .chain(
            ["ProgramFiles", "ProgramFiles(x86)"]
                .into_iter()
                .filter_map(std::env::var_os)
                .map(|p| PathBuf::from(p).join("cloudflared")),
        )
        .filter(|dir| dir.is_absolute())
        .map(|dir| dir.join(binary))
        .find(|path| path.is_file())
}

#[cfg(test)]
#[path = "crop_web_tests.rs"]
mod tests;
