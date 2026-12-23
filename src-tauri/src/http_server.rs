use crate::events::EventHub;
use crate::image_workflow::{
    default_session, DownloadCropDraft, DownloadCropFile, DownloadCropSessionData,
    ImageWorkflowService, WatermarkBoxMark, FALLBACK_IMAGE_HEIGHT, FALLBACK_IMAGE_WIDTH,
};
use crate::models::*;
use crate::settings::{ProjectManager, SettingsManager};
use crate::story_brain::StoryBrainService;
use crate::story_db::{CharacterProfile, LoreDoc, MemoryNote, StoryDb, StoryProfile, StorySummary};
use crate::system::SystemProbe;
use axum::{
    extract::{Path as AxPath, Query, Request, State},
    http::{header, HeaderName, HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{
        sse::{Event as SseEvent, KeepAlive, Sse},
        IntoResponse, Json, Response,
    },
    routing::{delete, get, patch, post},
    Router,
};
use futures_util::stream::Stream;
use serde_json::Value;
use std::convert::Infallible;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::oneshot;
use tower_http::cors::{AllowOrigin, CorsLayer};

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ScraperCallbackPayload {
    pub task_id: String,
    pub image_urls: Vec<String>,
    pub next_url: Option<String>,
    pub error: Option<String>,
}

pub struct HttpState {
    pub settings_manager: Arc<SettingsManager>,
    pub project_manager: Arc<ProjectManager>,
    pub story_brain: Arc<StoryBrainService>,
    pub story_db: Arc<StoryDb>,
    pub event_hub: Arc<EventHub>,
    pub image_service: Arc<ImageWorkflowService>,
    pub job_manager: Arc<crate::jobs::JobManager>,
    /// Token sinh mỗi lần chạy app — client phải gửi qua header X-MK-Token
    pub api_token: Arc<String>,
    /// Kênh giao tiếp đồng bộ cho các task cào dữ liệu qua Webview ẩn
    pub scraper_tasks: Arc<
        tokio::sync::Mutex<
            std::collections::HashMap<String, oneshot::Sender<ScraperCallbackPayload>>,
        >,
    >,
}

/// Origin được phép gọi API (webview Tauri + Vite dev server).
/// Mọi Origin khác (website lạ) bị chặn ngay từ middleware — chặn drive-by attack.
const ALLOWED_ORIGINS: &[&str] = &[
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
];

const WATERMARK_MARKER: &str = ".watermarks_cleaned";
const WATERMARK_INPUTS_CHANGED: &str =
    "Phiên đã bị xoá hoặc bộ ảnh đã thay đổi. Hãy nạp lại phiên trước khi tiếp tục.";

/// Gộp box quét mới vào box cũ khi người dùng chọn "giữ cũ": cùng file + trùng nhau
/// (>=70% diện tích nhỏ hơn) thì giữ bản cũ (giữ luôn cờ skipped đã duyệt).
fn merge_watermark_marks(
    old: Vec<crate::image_workflow::WatermarkBoxMark>,
    new: Vec<crate::image_workflow::WatermarkBoxMark>,
) -> Vec<crate::image_workflow::WatermarkBoxMark> {
    let mut out = old;
    for mark in new {
        let duplicate = out.iter().any(|x| {
            if x.file != mark.file {
                return false;
            }
            if x.box_2d == mark.box_2d {
                return true;
            }
            let oy0 = x.box_2d[0].min(x.box_2d[2]);
            let oy1 = x.box_2d[0].max(x.box_2d[2]);
            let ox0 = x.box_2d[1].min(x.box_2d[3]);
            let ox1 = x.box_2d[1].max(x.box_2d[3]);
            let ny0 = mark.box_2d[0].min(mark.box_2d[2]);
            let ny1 = mark.box_2d[0].max(mark.box_2d[2]);
            let nx0 = mark.box_2d[1].min(mark.box_2d[3]);
            let nx1 = mark.box_2d[1].max(mark.box_2d[3]);
            let intersection = ox1.min(nx1).saturating_sub(ox0.max(nx0));
            let iy = oy1.min(ny1).saturating_sub(oy0.max(ny0));
            let old_area = (ox1 - ox0) as u64 * (oy1 - oy0) as u64;
            let new_area = (nx1 - nx0) as u64 * (ny1 - ny0) as u64;
            let smaller_area = old_area.min(new_area).max(1);
            intersection as u64 * iy as u64 * 100 >= smaller_area * 70
        });
        if !duplicate {
            out.push(mark);
        }
    }
    out
}

/// Giữ bản đang lưu (gồm skipped mới nhất), chỉ thêm phát hiện chưa có.
fn merge_watermark_checkpoint(
    mut current: Vec<WatermarkBoxMark>,
    incoming: Vec<WatermarkBoxMark>,
) -> Vec<WatermarkBoxMark> {
    let mut seen: std::collections::HashSet<_> = current
        .iter()
        .map(|mark| (mark.file.clone(), mark.box_2d))
        .collect();
    current.extend(incoming.into_iter().filter(|mark| seen.insert((mark.file.clone(), mark.box_2d))));
    current
}

async fn commit_watermark_scan(
    service: &ImageWorkflowService,
    expected: &DownloadCropSessionData,
    marks: Vec<WatermarkBoxMark>,
    scanned: Vec<String>,
    force: bool,
    finished: bool,
    keep_old: bool,
) -> Option<DownloadCropSessionData> {
    service.update_session_if_inputs_match(expected, move |session| {
        if force {
            let mut staged = merge_watermark_checkpoint(session.watermark_rescan_boxes.clone(), marks);
            let reviews: std::collections::HashMap<_, _> = session.watermark_boxes.iter()
                .map(|mark| ((mark.file.as_str(), mark.box_2d), mark.skipped))
                .collect();
            for mark in &mut staged {
                if let Some(skipped) = reviews.get(&(mark.file.as_str(), mark.box_2d)) {
                    mark.skipped = *skipped;
                }
            }
            session.watermark_rescan_files.extend(scanned);
            if finished {
                session.watermark_boxes = if keep_old {
                    merge_watermark_marks(session.watermark_boxes.clone(), staged)
                } else {
                    staged
                };
                session.watermark_scanned_files = session.downloaded_files.iter()
                    .map(|file| file.path.clone()).collect();
                session.watermark_rescan_boxes.clear();
                session.watermark_rescan_files.clear();
                session.watermarks_scanned = true;
                session.watermarks_cleaned = false;
                // Xoá cache và promote cùng lock, không chạm phiên đã xoá/nạp lại.
                if let Some(source_dir) = session.downloaded_files.first()
                    .and_then(|file| std::path::Path::new(&file.path).parent())
                {
                    let _ = std::fs::remove_file(source_dir.join(WATERMARK_MARKER));
                }
            } else {
                session.watermark_rescan_boxes = staged;
            }
        } else {
            session.watermark_boxes = merge_watermark_checkpoint(session.watermark_boxes.clone(), marks);
            session.watermark_scanned_files.extend(scanned);
            session.watermarks_scanned = finished;
            session.watermarks_cleaned = false;
        }
    }).await
}

fn watermark_review_response(session: &DownloadCropSessionData) -> Value {
    serde_json::json!({
        "session_id": session.session_id,
        "input_revision": session.input_revision,
        "boxes": session.watermark_boxes,
        "count": session.watermark_boxes.len(),
        "watermark_scanned_files": session.watermark_scanned_files,
        "watermarks_scanned": session.watermarks_scanned,
        "watermarks_cleaned": session.watermarks_cleaned,
    })
}

/// Payload `boxes` cũ được xem là cập nhật một phần, không thay toàn bộ danh sách.
fn apply_watermark_reviews(session: &mut DownloadCropSessionData, reviews: &[WatermarkBoxMark]) {
    let reviews: std::collections::HashMap<_, _> = reviews.iter()
        .map(|mark| ((mark.file.as_str(), mark.box_2d), mark.skipped))
        .collect();
    for mark in session.watermark_boxes.iter_mut().chain(&mut session.watermark_rescan_boxes) {
        if let Some(skipped) = reviews.get(&(mark.file.as_str(), mark.box_2d)) {
            mark.skipped = *skipped;
        }
    }
}

fn watermark_marks_match_inputs(files: &[DownloadCropFile], marks: &[WatermarkBoxMark]) -> bool {
    let paths: std::collections::HashSet<_> = files.iter().map(|file| file.path.as_str()).collect();
    marks.iter().all(|mark| paths.contains(mark.file.as_str()))
}

fn watermark_manifest(files: &[DownloadCropFile]) -> Option<String> {
    use sha2::{Digest, Sha256};

    // Chỉ dùng đường dẫn + kích thước file. KHÔNG dùng mtime: Google Drive/OneDrive
    // đồng bộ có thể đổi mtime sau khi ghi, làm cache "đã xoá watermark" bị vô hiệu
    // oan và app quét lại toàn bộ thư mục (15-20k ảnh) mỗi lần mở.
    let mut entries = files
        .iter()
        .map(|file| {
            let path = std::path::Path::new(&file.path);
            let metadata = std::fs::metadata(path).ok()?;
            Some((file.path.clone(), metadata.len()))
        })
        .collect::<Option<Vec<_>>>()?;
    entries.sort_by(|a, b| a.0.cmp(&b.0));

    let mut digest = Sha256::new();
    for (path, size) in entries {
        digest.update(path.as_bytes());
        digest.update([0]);
        digest.update(size.to_le_bytes());
    }
    // v4: bỏ mtime khỏi fingerprint (chống Drive sync đổi mtime) + đổi thuật toán xoá
    // watermark (banner giữa trang chỉ đọc được dòng tiêu đề).
    Some(format!("v4:{}:{:x}", files.len(), digest.finalize()))
}

fn watermark_manifest_is_cached(directory: &std::path::Path, files: &[DownloadCropFile]) -> bool {
    let Some(expected) = watermark_manifest(files) else {
        return false;
    };
    std::fs::read_to_string(directory.join(WATERMARK_MARKER))
        .map(|stored| stored.trim() == expected)
        .unwrap_or(false)
}

fn write_watermark_manifest(
    directory: &std::path::Path,
    files: &[DownloadCropFile],
) -> std::io::Result<()> {
    let manifest = watermark_manifest(files).ok_or_else(|| {
        std::io::Error::new(
            std::io::ErrorKind::NotFound,
            "Không thể lập fingerprint cho toàn bộ ảnh",
        )
    })?;
    let marker = directory.join(WATERMARK_MARKER);
    let tmp = directory.join(format!("{WATERMARK_MARKER}.tmp"));
    let mut last_err = None;
    for attempt in 0..3 {
        let result = std::fs::write(&tmp, &manifest)
            .and_then(|_| std::fs::rename(&tmp, &marker));
        match result {
            Ok(()) => return Ok(()),
            Err(e) => {
                last_err = Some(e);
                let _ = std::fs::remove_file(&tmp);
                std::thread::sleep(std::time::Duration::from_millis(150 * (attempt + 1)));
            }
        }
    }
    Err(last_err.unwrap_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::Other, "Ghi watermark manifest thất bại")
    }))
}

fn extract_request_token(req: &Request) -> Option<String> {
    // Ưu tiên header X-MK-Token (không lọt vào log); query ?token= chỉ giữ cho
    // <img>/EventSource không gắn header được. request_logger chỉ log path nên query không bị log.
    if let Some(v) = req
        .headers()
        .get("x-mk-token")
        .and_then(|v| v.to_str().ok())
    {
        return Some(v.to_string());
    }
    let query = req.uri().query()?;
    for pair in query.split('&') {
        let mut kv = pair.splitn(2, '=');
        if kv.next() == Some("token") {
            return kv.next().map(|v| {
                urlencoding::decode(v)
                    .map(|c| c.to_string())
                    .unwrap_or_default()
            });
        }
    }
    None
}

async fn request_logger(req: Request, next: Next) -> Response {
    use std::io::Write;
    let method = req.method().clone();
    let path = req.uri().path().to_string();

    let is_polling = path.starts_with("/jobs/")
        || path == "/projects/current"
        || path == "/projects/current/frames"
        || path == "/pipeline/error-frames"
        || path == "/tools";
    let is_verbose = path != "/events/stream" && !path.starts_with("/assets/") && !is_polling;
    if is_verbose {
        println!("[MK STUDIO HTTP] 👉 {} {}", method, path);
        let _ = std::io::stdout().flush();
    }

    let response = next.run(req).await;

    if is_verbose {
        println!(
            "[MK STUDIO HTTP] 👈 {} {} -> {}",
            method,
            path,
            response.status()
        );
        let _ = std::io::stdout().flush();
    }

    response
}

async fn origin_gate(req: Request, next: Next) -> Response {
    let path = req.uri().path().to_string();
    let origin = req
        .headers()
        .get(header::ORIGIN)
        .and_then(|v| v.to_str().ok());
    match origin {
        Some(o) if ALLOWED_ORIGINS.contains(&o) => next.run(req).await,
        Some(o) => {
            log::warn!("Chặn request từ Origin không hợp lệ: {}", o);
            (StatusCode::FORBIDDEN, "Origin không được phép").into_response()
        }
        None if path == "/auth/token" => {
            (StatusCode::FORBIDDEN, "Origin không được phép").into_response()
        }
        None => next.run(req).await,
    }
}

async fn token_gate(State(state): State<Arc<HttpState>>, req: Request, next: Next) -> Response {
    // Endpoint bootstrap token: chỉ cần qua origin_gate
    if req.uri().path() != "/auth/token" {
        match extract_request_token(&req) {
            Some(t) if t == *state.api_token => {}
            _ => {
                return (
                    StatusCode::UNAUTHORIZED,
                    Json(serde_json::json!({ "ok": false, "error": "Token API không hợp lệ. Hãy khởi động lại app." })),
                )
                    .into_response();
            }
        }
    }
    next.run(req).await
}

async fn auth_token(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<String>> {
    Json(ApiResponse::success((*state.api_token).clone()))
}

pub fn bind_local_api_listener(
    preferred_port: u16,
) -> std::io::Result<(std::net::TcpListener, std::net::SocketAddr)> {
    let preferred = std::net::SocketAddr::from(([127, 0, 0, 1], preferred_port));
    let listener = match std::net::TcpListener::bind(preferred) {
        Ok(listener) => listener,
        Err(error) if error.kind() == std::io::ErrorKind::AddrInUse => {
            std::net::TcpListener::bind(std::net::SocketAddr::from(([127, 0, 0, 1], 0)))?
        }
        Err(error) => return Err(error),
    };
    listener.set_nonblocking(true)?;
    let bound_addr = listener.local_addr()?;
    Ok((listener, bound_addr))
}

#[cfg(test)]
mod local_api_listener_tests {
    use super::bind_local_api_listener;
    use std::net::{Ipv4Addr, SocketAddr, TcpListener};

    #[test]
    fn binds_the_preferred_loopback_port_when_available() {
        let probe = TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0))).unwrap();
        let preferred_port = probe.local_addr().unwrap().port();
        drop(probe);

        let (_listener, bound_addr) = bind_local_api_listener(preferred_port).unwrap();

        assert_eq!(bound_addr.ip(), Ipv4Addr::LOCALHOST);
        assert_eq!(bound_addr.port(), preferred_port);
        let _connection = std::net::TcpStream::connect(bound_addr).unwrap();
    }

    #[test]
    fn occupied_preferred_port_falls_back_to_an_owned_ephemeral_listener() {
        let occupied = TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0))).unwrap();
        let preferred_port = occupied.local_addr().unwrap().port();

        let (_listener, bound_addr) = bind_local_api_listener(preferred_port).unwrap();

        assert_eq!(bound_addr.ip(), Ipv4Addr::LOCALHOST);
        assert_ne!(bound_addr.port(), preferred_port);
        let _connection = std::net::TcpStream::connect(bound_addr).unwrap();
    }
}

pub async fn start_http_server(
    state: Arc<HttpState>,
    listener: std::net::TcpListener,
) -> std::io::Result<()> {

    let allowed_header_values: Vec<HeaderValue> = ALLOWED_ORIGINS
        .iter()
        .filter_map(|o| o.parse::<HeaderValue>().ok())
        .collect();
    let cors = CorsLayer::new()
        .allow_origin(AllowOrigin::list(allowed_header_values))
        .allow_methods([
            Method::GET,
            Method::POST,
            Method::PATCH,
            Method::DELETE,
            Method::OPTIONS,
        ])
        .allow_headers([
            header::CONTENT_TYPE,
            header::AUTHORIZATION,
            HeaderName::from_static("x-mk-token"),
        ]);

    let app = Router::new()
        .route("/auth/token", get(auth_token))
        .route("/system/capabilities", get(get_system_capabilities))
        .route("/settings/ai", get(get_ai_settings).post(save_ai_settings))
        .route("/settings/ai/load-models", post(load_ai_models))
        .route(
            "/settings/vbee-tts",
            get(get_vbee_settings).post(save_vbee_settings),
        )
        .route("/settings/render-tool-defaults", get(get_render_profile))
        .route(
            "/render/profile",
            get(get_render_profile).post(save_render_profile),
        )
        .route("/projects/recent", get(get_recent_projects))
        .route("/projects/check-create", post(check_create_project))
        .route("/projects/current", get(get_current_project))
        .route(
            "/projects/current/context-settings",
            get(get_context_settings).patch(update_context_settings),
        )
        .route(
            "/projects/current/story-context",
            patch(update_context_settings),
        )
        .route("/projects/create", post(create_project))
        .route("/projects/open", post(open_project))
        .route("/projects/save", post(save_project))
        .route("/projects/close", post(close_project))
        .route("/projects/cleanup-cache", post(cleanup_cache))
        .route("/projects/current/undo", post(undo_project))
        .route("/projects/current/redo", post(redo_project))
        .route(
            "/projects/current/frames",
            get(get_current_frames).post(add_frame),
        )
        .route(
            "/projects/current/frames/paginated",
            get(get_frames_paginated),
        )
        .route(
            "/projects/current/frames/import-images",
            post(import_images),
        )
        .route("/projects/current/frames/import-text", post(import_text))
        .route("/projects/current/frames/clear-all", post(clear_all_frames))
        .route(
            "/projects/current/frames/{index}",
            get(get_single_frame).patch(update_frame),
        )
        .route(
            "/projects/current/frames/{index}/delete",
            post(delete_frame),
        )
        .route("/story/stories", get(list_stories).post(create_story))
        .route(
            "/story/stories/{id}/memory-state",
            get(get_story_memory_state).patch(review_story_memory),
        )
        .route(
            "/story/stories/{id}/profile",
            get(get_story_profile).patch(update_story_profile),
        )
        .route(
            "/story/stories/{id}/characters",
            get(list_characters).post(create_character),
        )
        .route(
            "/story/stories/{id}/characters/{cid}",
            patch(update_character).delete(delete_character),
        )
        .route(
            "/story/stories/{id}/lore-docs",
            get(list_lore_docs).post(create_lore_doc),
        )
        .route(
            "/story/stories/{id}/lore-docs/{doc_id}",
            delete(delete_lore_doc),
        )
        .route("/story/stories/{id}", delete(delete_story))
        .route("/memory/list", get(list_memories))
        .route("/memory/add", post(add_memory))
        .route("/memory/update", post(update_memory).patch(update_memory))
        .route("/memory/delete", post(delete_memory).delete(delete_memory))
        .route("/memory/clear", post(clear_memories))
        .route("/jobs/{id}", get(get_job_status))
        .route("/pipeline/run-batch", post(run_pipeline_batch))
        .route("/pipeline/render-full", post(render_full))
        .route("/pipeline/cancel-job/{id}", post(cancel_job))
        .route("/pipeline/retry-failed", post(pipeline_retry_failed))
        .route("/pipeline/error-frames", get(pipeline_error_frames))
        .route("/pipeline/tts-frame", post(pipeline_tts_frame))
        .route("/tools", get(list_tools))
        .route("/tools/merge-videos/run", post(run_merge_videos))
        .route(
            "/workflows/download-crop/scraper-callback",
            post(scraper_callback),
        )
        .route(
            "/workflows/download-crop/sessions",
            get(list_workflow_sessions),
        )
        .route(
            "/workflows/download-crop/session",
            post(create_workflow_session),
        )
        .route(
            "/workflows/download-crop/series",
            get(list_workflow_series).post(create_workflow_series),
        )
        .route(
            "/workflows/download-crop/{id}/load-from-dir",
            post(load_workflow_from_dir),
        )
        .route(
            "/workflows/download-crop/{id}/download",
            post(download_workflow_chapter),
        )
        .route(
            "/workflows/download-crop/{id}/crop/save-dir",
            post(set_workflow_save_dir),
        )
        .route(
            "/workflows/download-crop/{id}/crop/draft",
            post(save_workflow_draft),
        )
        .route(
            "/workflows/download-crop/{id}/crop/save",
            post(save_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/finalize",
            post(finalize_workflow),
        )
        .route(
            "/workflows/download-crop/{id}/suggest",
            post(suggest_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/clean-watermarks",
            post(clean_watermarks_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/detect-watermarks",
            post(detect_watermarks_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/set-watermark-boxes",
            post(set_watermark_boxes_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/apply-watermarks",
            post(apply_watermarks_workflow_crop),
        )
        .route(
            "/workflows/download-crop/{id}/cancel",
            post(cancel_workflow_session),
        )
        .route(
            "/workflows/download-crop/{id}/project-link",
            post(link_workflow_project),
        )
        .route(
            "/workflows/download-crop/series/{id}",
            get(get_workflow_single_series).delete(delete_workflow_series),
        )
        .route(
            "/workflows/download-crop/series/{id}/chapters",
            get(list_workflow_series_chapters),
        )
        .route(
            "/workflows/download-crop/series/{id}/link",
            post(update_workflow_series_link),
        )
        .route(
            "/workflows/download-crop/series/{id}/touch",
            post(touch_workflow_series),
        )
        .route(
            "/workflows/download-crop/{id}",
            get(get_workflow_session).delete(delete_workflow_session),
        )
        .route("/dialog/pick-directory", post(http_pick_directory))
        .route("/dialog/pick-file", post(http_pick_file))
        .route("/dialog/pick-files", post(http_pick_files))
        .route("/dialog/save-file", post(http_save_file))
        .route("/assets/{*path}", get(serve_asset))
        .route("/assets/preview/{*path}", get(serve_asset))
        .route("/events/stream", get(events_stream))
        .layer(middleware::from_fn_with_state(state.clone(), token_gate))
        .layer(middleware::from_fn(origin_gate))
        .layer(middleware::from_fn(request_logger))
        .layer(cors)
        .with_state(state);

    let bound_addr = listener.local_addr()?;
    let listener = tokio::net::TcpListener::from_std(listener)?;
    log::info!("Serving HTTP API at http://{}", bound_addr);
    axum::serve(listener, app).await
}

async fn events_stream(
    State(state): State<Arc<HttpState>>,
) -> Sse<impl Stream<Item = Result<SseEvent, Infallible>>> {
    let rx = state.event_hub.subscribe();
    let stream = futures_util::stream::unfold(rx, |mut rx| async move {
        loop {
            match rx.recv().await {
                Ok(msg) => {
                    let data_str = serde_json::to_string(&msg.data).unwrap_or_default();
                    let sse_event = SseEvent::default().event(msg.event).data(data_str);
                    return Some((Ok(sse_event), rx));
                }
                Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => {
                    // Receiver bị chậm, bỏ qua lag và tiếp tục nhận event mới nhất
                    continue;
                }
                Err(tokio::sync::broadcast::error::RecvError::Closed) => {
                    return None;
                }
            }
        }
    });
    Sse::new(stream).keep_alive(KeepAlive::default().interval(Duration::from_secs(15)))
}

async fn http_save_file(Json(body): Json<Value>) -> Json<ApiResponse<Option<String>>> {
    let mut dialog = rfd::AsyncFileDialog::new();
    if let Some(default_name) = body["default_name"]
        .as_str()
        .or_else(|| body["defaultPath"].as_str())
    {
        dialog = dialog.set_file_name(default_name);
    }
    dialog = dialog.add_filter("Dự án MK", &["mk", "json"]);
    let file = dialog.save_file().await;
    Json(ApiResponse::success(
        file.map(|h| h.path().to_string_lossy().to_string()),
    ))
}

async fn http_pick_directory() -> Json<ApiResponse<Option<String>>> {
    let folder = rfd::AsyncFileDialog::new().pick_folder().await;
    Json(ApiResponse::success(
        folder.map(|h| h.path().to_string_lossy().to_string()),
    ))
}

async fn http_pick_file(Json(_body): Json<Value>) -> Json<ApiResponse<Option<String>>> {
    let file = rfd::AsyncFileDialog::new().pick_file().await;
    Json(ApiResponse::success(
        file.map(|h| h.path().to_string_lossy().to_string()),
    ))
}

async fn http_pick_files(Json(_body): Json<Value>) -> Json<ApiResponse<Vec<String>>> {
    let files = rfd::AsyncFileDialog::new().pick_files().await;
    let paths = match files {
        Some(list) => list
            .into_iter()
            .map(|h| h.path().to_string_lossy().to_string())
            .collect(),
        None => vec![],
    };
    Json(ApiResponse::success(paths))
}

async fn get_system_capabilities(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let ffmpeg_bin = state
        .settings_manager
        .get_settings()
        .system
        .hardware
        .ffmpeg_bin
        .clone();
    // Trả số thật qua SystemProbe; ponytail: profile chi tiết sau.
    Json(ApiResponse::success(serde_json::json!(
        SystemProbe::probe_system(&ffmpeg_bin)
    )))
}

async fn get_ai_settings(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<AiSettings>> {
    Json(ApiResponse::success(
        state.settings_manager.get_settings().ai,
    ))
}

async fn save_ai_settings(
    State(state): State<Arc<HttpState>>,
    Json(ai): Json<AiSettings>,
) -> Json<ApiResponse<AiSettings>> {
    let mut s = state.settings_manager.get_settings();
    s.ai = ai.clone();
    if let Err(error) = state.settings_manager.update_settings(s) {
        return Json(ApiResponse::error(&format!(
            "Không lưu được cài đặt AI: {error}"
        )));
    }
    Json(ApiResponse::success(ai))
}

async fn load_ai_models(Json(body): Json<Value>) -> Json<ApiResponse<Value>> {
    let base_url = body["base_url"]
        .as_str()
        .unwrap_or("")
        .trim()
        .trim_end_matches("/")
        .to_string();
    let api_key = body["api_key"].as_str().unwrap_or("").trim();

    if base_url.is_empty() {
        return Json(ApiResponse::error("Base URL không được để trống"));
    }

    let models_url = if base_url.ends_with("/models") {
        base_url.clone()
    } else {
        format!("{}/models", base_url)
    };

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(12))
        .build()
        .unwrap_or_default();

    let mut req = client.get(&models_url).header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    );
    // Chi gui Authorization khi co key — giu provider local (Ollama/LM Studio) chay no-key
    if !api_key.is_empty() {
        req = req.header("Authorization", format!("Bearer {}", api_key));
    }

    let mut fetched_models: Vec<String> = Vec::new();
    let mut fetch_error: Option<String> = None;

    match req.send().await {
        Ok(resp) if resp.status().is_success() => match resp.json::<Value>().await {
            Ok(val) => {
                if let Some(list) = val.get("data").and_then(|d| d.as_array()) {
                    for item in list {
                        if let Some(id) = item.get("id").and_then(|i| i.as_str()) {
                            fetched_models.push(id.to_string());
                        }
                    }
                } else if let Some(list) = val.get("models").and_then(|d| d.as_array()) {
                    for item in list {
                        if let Some(id) = item
                            .get("name")
                            .or_else(|| item.get("id"))
                            .and_then(|i| i.as_str())
                        {
                            let clean_name = id.trim_start_matches("models/").to_string();
                            fetched_models.push(clean_name);
                        }
                    }
                } else if let Some(list) = val.as_array() {
                    for item in list {
                        if let Some(id) = item
                            .get("id")
                            .or_else(|| item.get("name"))
                            .and_then(|i| i.as_str())
                        {
                            fetched_models.push(id.to_string());
                        } else if let Some(id_str) = item.as_str() {
                            fetched_models.push(id_str.to_string());
                        }
                    }
                }
            }
            Err(_) => {
                fetch_error = Some("Provider trả về JSON không hợp lệ tại /models".to_string())
            }
        },
        Ok(resp) => fetch_error = Some(format!("Provider /models trả HTTP {}", resp.status())),
        Err(error) => fetch_error = Some(format!("Không kết nối được endpoint /models: {error}")),
    }

    // Nếu base_url chứa gemini hoặc maika và chưa lấy được -> thử endpoint v1beta/models
    if fetched_models.is_empty() && (base_url.contains("gemini") || base_url.contains("google")) {
        let alt_url = format!("{}/models?key={}", base_url, api_key);
        if let Ok(resp) = client
            .get(&alt_url)
            .header(
                "User-Agent",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            )
            .send()
            .await
        {
            if let Ok(val) = resp.json::<Value>().await {
                if let Some(list) = val.get("models").and_then(|d| d.as_array()) {
                    for item in list {
                        if let Some(id) = item.get("name").and_then(|i| i.as_str()) {
                            fetched_models.push(id.trim_start_matches("models/").to_string());
                        }
                    }
                }
            }
        }
    }

    if !fetched_models.is_empty() {
        fetched_models.retain(|m| {
            !m.starts_with("piper:")
                && !m.starts_with("tiktok:")
                && !m.to_lowercase().contains("tts")
        });
        fetched_models.sort();
        fetched_models.dedup();
        let priority = [
            "gemini-3.8-flash",
            "gemini-3.1-pro",
            "gemini-3.5-flash-lite",
        ];
        for p in priority.iter().rev() {
            if let Some(pos) = fetched_models.iter().position(|m| m == p) {
                let item = fetched_models.remove(pos);
                fetched_models.insert(0, item);
            }
        }
        return Json(ApiResponse::success(serde_json::json!({
            "models": fetched_models,
            "count": fetched_models.len()
        })));
    }

    Json(ApiResponse::error(fetch_error.as_deref().unwrap_or(
        "Provider không trả về model nào tại endpoint /models",
    )))
}

async fn get_vbee_settings(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let mut vbee = state.settings_manager.get_settings().vbee_tts;
    if vbee.url.trim().is_empty()
        || vbee.url.contains("tts.maika.sbs")
        || vbee.url.contains("gemini.maika.sbs")
        || vbee.url.contains("20128")
    {
        vbee.url = "https://hub.maika.sbs/v1".to_string();
        vbee.api_key = "sk-sp-unlimited-master-key".to_string();
    }
    let has_key = !vbee.api_key.trim().is_empty();
    Json(ApiResponse::success(serde_json::json!({
        "url": vbee.url,
        "api_key": vbee.api_key,
        "api_key_set": has_key,
        "voices": vbee.voices,
    })))
}

async fn save_vbee_settings(
    State(state): State<Arc<HttpState>>,
    Json(mut vbee): Json<VbeeTtsSettings>,
) -> Json<ApiResponse<VbeeTtsSettings>> {
    let mut clean_url = vbee.url.trim().trim_end_matches("/").to_string();
    if clean_url.is_empty()
        || clean_url.contains("tts.maika.sbs")
        || clean_url.contains("gemini.maika.sbs")
        || clean_url.contains("20128")
    {
        clean_url = "https://hub.maika.sbs/v1".to_string();
    }

    let mut api_key = vbee.api_key.trim().to_string();
    if api_key.is_empty() {
        let old_key = state.settings_manager.get_settings().vbee_tts.api_key;
        if !old_key.is_empty() && old_key != "omni-secret-key-123" {
            api_key = old_key;
        } else {
            api_key = "sk-sp-unlimited-master-key".to_string();
        }
    }

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .build()
        .unwrap_or_default();

    let mut fetched_voices: Vec<VoiceInfo> = Vec::new();

    let candidate_urls = vec![
        format!("{}/models", clean_url),
        format!("{}/api/tts/voices", clean_url),
        format!("{}/v1/tts/voices", clean_url),
        format!("{}/voices", clean_url),
        format!("{}/api/voices", clean_url),
        format!("{}/v1/voices", clean_url),
    ];

    for url in candidate_urls {
        let mut req = client.get(&url).header(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        );
        if !api_key.is_empty() {
            req = req
                .header("x-api-key", &api_key)
                .header("Authorization", format!("Bearer {}", api_key));
        }

        if let Ok(resp) = req.send().await {
            if resp.status().is_success() {
                if let Ok(val) = resp.json::<Value>().await {
                    let voice_list = val
                        .get("voices")
                        .or_else(|| val.get("data"))
                        .and_then(|v| v.as_array())
                        .or_else(|| val.as_array());

                    if let Some(list) = voice_list {
                        for item in list {
                            if let Some(id) = item
                                .get("voice_id")
                                .or_else(|| item.get("id"))
                                .or_else(|| item.get("short_name"))
                                .and_then(|i| i.as_str())
                            {
                                if url.ends_with("/models")
                                    && !id.starts_with("piper:")
                                    && !id.starts_with("tiktok:")
                                    && !id.contains("tts")
                                {
                                    continue;
                                }
                                let name = item
                                    .get("name")
                                    .or_else(|| item.get("display_name"))
                                    .and_then(|n| n.as_str())
                                    .unwrap_or(id);
                                let locale = item
                                    .get("language")
                                    .or_else(|| item.get("locale"))
                                    .and_then(|l| l.as_str())
                                    .unwrap_or("vi-VN");
                                fetched_voices.push(VoiceInfo {
                                    id: id.to_string(),
                                    name: name.to_string(),
                                    locale: locale.to_string(),
                                });
                            }
                        }
                    }
                    if !fetched_voices.is_empty() {
                        break;
                    }
                }
            }
        }
    }

    if fetched_voices.is_empty() {
        fetched_voices = vec![
            VoiceInfo {
                id: "ngoc_huyen".into(),
                name: "Ngọc Huyền (Nữ)".into(),
                locale: "vi-VN".into(),
            },
            VoiceInfo {
                id: "thai".into(),
                name: "Thái (Nam)".into(),
                locale: "vi-VN".into(),
            },
            VoiceInfo {
                id: "BV074_streaming".into(),
                name: "TikTok - Giọng Nữ VN".into(),
                locale: "vi-VN".into(),
            },
            VoiceInfo {
                id: "BV075_streaming".into(),
                name: "TikTok - Giọng Nam VN".into(),
                locale: "vi-VN".into(),
            },
            VoiceInfo {
                id: "vi-VN-HoaiMyNeural".into(),
                name: "Hoài My (Edge Nữ)".into(),
                locale: "vi-VN".into(),
            },
            VoiceInfo {
                id: "vi-VN-NamMinhNeural".into(),
                name: "Nam Minh (Edge Nam)".into(),
                locale: "vi-VN".into(),
            },
        ];
    }

    vbee.voices = fetched_voices;
    vbee.url = clean_url;
    vbee.api_key = api_key;

    let mut s = state.settings_manager.get_settings();
    s.vbee_tts = vbee.clone();
    let _ = state.settings_manager.update_settings(s);

    Json(ApiResponse::success(vbee))
}

async fn get_render_profile(
    State(state): State<Arc<HttpState>>,
) -> Json<ApiResponse<RenderProfile>> {
    Json(ApiResponse::success(
        state.settings_manager.get_render_profile(),
    ))
}

async fn save_render_profile(
    State(state): State<Arc<HttpState>>,
    Json(profile): Json<RenderProfile>,
) -> Json<ApiResponse<RenderProfile>> {
    let _ = state
        .settings_manager
        .update_render_profile(profile.clone());
    Json(ApiResponse::success(profile))
}

async fn get_recent_projects(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Vec<Value>>> {
    let files = state.settings_manager.get_recent_files();
    let list = files
        .into_iter()
        .map(|f| {
            let name = f.split(['/', '\\']).last().unwrap_or(&f).to_string();
            serde_json::json!({ "id": f, "name": name, "path": f, "last_modified": "" })
        })
        .collect();
    Json(ApiResponse::success(list))
}

async fn get_current_project(
    State(state): State<Arc<HttpState>>,
) -> Json<ApiResponse<Option<Value>>> {
    let p = state.project_manager.get_current_project();
    match p {
        Some(proj) => {
            let total = proj.chapters.get(0).map(|c| c.scenes.len()).unwrap_or(0);
            Json(ApiResponse::success(Some(serde_json::json!({
                "name": proj.title,
                "project_id": proj.project_id,
                "path": state.project_manager.get_current_path().map(|p| p.to_string_lossy().to_string()),
                "has_project": true,
                "frame_count": total,
                "dirty": false,
                "can_undo": state.project_manager.can_undo(),
                "can_redo": state.project_manager.can_redo(),
                "story_id": proj.story_id,
                "story_arc_name": proj.story_arc_name
            }))))
        }
        None => Json(ApiResponse::success(None)),
    }
}

async fn get_context_settings(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let p = state.project_manager.get_current_project();
    Json(ApiResponse::success(serde_json::json!({
        "story_id": p.as_ref().and_then(|x| x.story_id.clone()),
        "story_arc_name": p.as_ref().and_then(|x| x.story_arc_name.clone()),
        "session_window_size": p.as_ref().map(|x| x.session_window_size).unwrap_or(10),
    })))
}

async fn update_context_settings(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    for key in ["story_id", "story_arc_name"] {
        if body
            .get(key)
            .is_some_and(|v| !v.is_null() && !v.is_string())
        {
            return Json(ApiResponse::error(&format!(
                "{key} phải là chuỗi hoặc null"
            )));
        }
    }
    if let Some(size) = body.get("session_window_size") {
        let Some(size) = size.as_u64().filter(|n| (1..=20).contains(n)) else {
            return Json(ApiResponse::error("session_window_size phải từ 1 đến 20"));
        };
        if let Err(err) = state
            .project_manager
            .set_project_session_window_size(size as usize)
        {
            return Json(ApiResponse::error(&err.to_string()));
        }
    }
    if body.get("story_id").is_some() || body.get("story_arc_name").is_some() {
        let p = state.project_manager.get_current_project();
        let story_id = body
            .get("story_id")
            .map(|v| v.as_str().map(str::to_string))
            .unwrap_or_else(|| p.as_ref().and_then(|x| x.story_id.clone()));
        let story_arc = body
            .get("story_arc_name")
            .map(|v| v.as_str().map(str::to_string))
            .unwrap_or_else(|| p.as_ref().and_then(|x| x.story_arc_name.clone()));
        if let Err(err) = state
            .project_manager
            .set_project_story_arc(story_id, story_arc)
        {
            return Json(ApiResponse::error(&err.to_string()));
        }
    }
    if let Err(err) = state.project_manager.save_project(None) {
        return Json(ApiResponse::error(&err.to_string()));
    }
    get_context_settings(State(state)).await
}

async fn create_project(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Project>> {
    let name = body["name"].as_str().unwrap_or("Dự Án Mới");
    let story_id = body["story_id"].as_str().map(|s| s.to_string());
    let story_arc = body["story_arc_name"].as_str().map(|s| s.to_string());
    let file_path = body["path"].as_str().map(std::path::Path::new);
    if let Some(request_id) = body["request_id"].as_str() {
        return Json(match state.story_db.create_project_once(
            &state.project_manager, request_id, name, file_path, story_id, story_arc,
            body["create_unique"].as_bool().unwrap_or(false),
        ) {
            Ok(project) => ApiResponse::success(project),
            Err(error) => ApiResponse::error(&error.to_string()),
        });
    }
    if let Some(path) = file_path {
        if let Err(err) = state.project_manager.project_creation_path(name, path) {
            return Json(ApiResponse::error(&err.to_string()));
        }
    }
    let mut effective_name = name.to_string();
    let mut effective_path = file_path.map(std::path::Path::to_path_buf);
    if body["create_unique"].as_bool().unwrap_or(false) {
        if let Some(path) = file_path {
            let (next_name, next_path) = state.project_manager.next_available_project_path(name, path);
            effective_name = next_name;
            effective_path = Some(next_path);
        }
    }
    let result = state
        .project_manager
        .new_project_with_path(&effective_name, story_id, story_arc, effective_path.as_deref());
    match result {
        Ok(project) => Json(ApiResponse::success(project)),
        Err(err) => Json(ApiResponse::error(&err.to_string())),
    }
}

async fn check_create_project(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let name = body["name"].as_str().unwrap_or("Dự án mới");
    let Some(path) = body["path"].as_str() else {
        return Json(ApiResponse::error("Thiếu đường dẫn dự án"));
    };
    let resolved = match state.project_manager.project_creation_path(name, std::path::Path::new(path)) {
        Ok(path) => path,
        Err(err) => return Json(ApiResponse::error(&err.to_string())),
    };
    let exists = resolved.exists();
    Json(ApiResponse::success(serde_json::json!({
        "exists": exists,
        "path": resolved.to_string_lossy(),
    })))
}

async fn open_project(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Option<Project>>> {
    let path = body["path"].as_str().unwrap_or("");
    match state
        .project_manager
        .load_project(std::path::Path::new(path))
    {
        Ok(p) => Json(ApiResponse::success(Some(p))),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn save_project(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let path = body["path"].as_str().map(std::path::Path::new);
    match state.project_manager.save_project(path) {
        Ok(p) => Json(ApiResponse::success(
            serde_json::json!({ "path": p.to_string_lossy() }),
        )),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn close_project(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    state.project_manager.close_project();
    Json(ApiResponse::success(serde_json::json!(null)))
}

async fn cleanup_cache() -> Json<ApiResponse<Value>> {
    Json(ApiResponse::success(serde_json::json!(true)))
}

async fn undo_project(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Option<Project>>> {
    Json(ApiResponse::success(state.project_manager.undo()))
}

async fn redo_project(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Option<Project>>> {
    Json(ApiResponse::success(state.project_manager.redo()))
}

fn scene_to_frame(index: usize, scene: &Scene) -> Value {
    let mut pipeline = scene.pipeline_state.as_ref()
        .and_then(|state| serde_json::to_value(state).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    pipeline["status"] = serde_json::json!("idle");
    serde_json::json!({
        "id": index,
        "index": index,
        "scene_id": scene.id,
        "image": scene.image_path,
        "video_reup": null,
        "text": scene.narration_text,
        "pipeline_state": pipeline,
    })
}

async fn get_current_frames(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Vec<Value>>> {
    let p = state.project_manager.get_current_project();
    let scenes = p
        .as_ref()
        .and_then(|proj| proj.chapters.get(0))
        .map(|c| &c.scenes);
    let frames: Vec<Value> = scenes
        .unwrap_or(&vec![])
        .iter()
        .enumerate()
        .map(|(index, scene)| scene_to_frame(index, scene))
        .collect();
    Json(ApiResponse::success(frames))
}

async fn get_frames_paginated(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let p = state.project_manager.get_current_project();
    let scenes = p
        .as_ref()
        .and_then(|proj| proj.chapters.get(0))
        .map(|c| &c.scenes);
    let total = scenes.map(|s| s.len()).unwrap_or(0);
    let frames: Vec<Value> = scenes
        .unwrap_or(&vec![])
        .iter()
        .enumerate()
        .map(|(index, scene)| scene_to_frame(index, scene))
        .collect();
    Json(ApiResponse::success(serde_json::json!({
        "items": frames,
        "total": total,
        "offset": 0,
        "limit": 200
    })))
}

async fn get_single_frame(
    State(state): State<Arc<HttpState>>,
    AxPath(index): AxPath<usize>,
) -> Json<ApiResponse<Option<Value>>> {
    let p = state.project_manager.get_current_project();
    let scene = p
        .as_ref()
        .and_then(|proj| proj.chapters.get(0))
        .and_then(|c| c.scenes.get(index));
    match scene {
        Some(s) => Json(ApiResponse::success(Some(scene_to_frame(index, s)))),
        None => Json(ApiResponse::success(None)),
    }
}

async fn add_frame(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let Some(mut proj)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    let _guard=match state.project_manager.try_job_lock(&proj.project_id){Ok(g)=>g,Err(e)=>return Json(ApiResponse::error(&e.to_string()))};
    let expected_path=match state.project_manager.get_current_path(){Some(p)=>p,None=>return Json(ApiResponse::error("Hãy lưu dự án trước khi chỉnh sửa"))};
    let scene = Scene {
        id: format!(
            "s_{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_millis()
        ),
        image_path: body["image"].as_str().unwrap_or("").to_string(),
        narration_text: body["text"].as_str().unwrap_or("").to_string(),
        duration_sec: 3.0,
        zoom_center: [0.5, 0.5],
        base_zoom: 1.0,
        ..Default::default()
    };
    let Some(ch)=proj.chapters.get_mut(0) else{return Json(ApiResponse::error("Không tìm thấy chương"));};ch.scenes.push(scene);
    let expected=state.project_manager.get_current_project().unwrap();
    match state.project_manager.commit_structural_edit(&expected,&expected_path,proj){Ok(())=>Json(ApiResponse::success(serde_json::json!(true))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}

async fn import_images(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    use sha2::{Digest, Sha256};
    use std::path::PathBuf;
    let Some(paths) = body["file_paths"].as_array() else { return Json(ApiResponse::error("Thiếu danh sách ảnh")); };
    if !matches!(body["source_mode"].as_str().unwrap_or("copy"),"copy"|"link") { return Json(ApiResponse::error("source_mode phải là copy hoặc link")); }
    if !matches!(body["order"].as_str().unwrap_or("natural"),"natural"|"keep_selected") { return Json(ApiResponse::error("order phải là natural hoặc keep_selected")); }
    let Some(project) = state.project_manager.get_current_project() else { return Json(ApiResponse::error("Chưa mở dự án")); };
    let Some(project_path) = state.project_manager.get_current_path() else { return Json(ApiResponse::error("Hãy lưu dự án trước khi nhập ảnh")); };
    let _job_guard = match state.project_manager.try_job_lock(&project.project_id) { Ok(g) => g, Err(e) => return Json(ApiResponse::error(&e.to_string())) };
    let source_paths: Vec<PathBuf> = paths.iter().filter_map(Value::as_str).map(PathBuf::from).collect();
    if source_paths.len() != paths.len() || source_paths.is_empty() { return Json(ApiResponse::error("Danh sách đường dẫn ảnh không hợp lệ")); }
    let mut entries = Vec::new();
    for source in source_paths {
        let bytes = match std::fs::read(&source) { Ok(b) => b, Err(e) => return Json(ApiResponse::error(&format!("Không đọc được ảnh {}: {e}", source.display()))) };
        if image::load_from_memory(&bytes).is_err() {
            return Json(ApiResponse::error(&format!("Tệp không phải ảnh hợp lệ: {}", source.display())));
        }
        let hash = format!("{:x}", Sha256::digest(&bytes));
        entries.push((source, hash));
    }
    if body["order"].as_str().unwrap_or("natural") == "natural" {
        fn chunks(s: &str) -> Vec<String> { let mut out=Vec::new(); let mut cur=String::new(); let mut digit=None; for c in s.to_lowercase().chars(){let d=c.is_ascii_digit(); if digit.is_some_and(|x|x!=d){out.push(std::mem::take(&mut cur));} cur.push(c); digit=Some(d);} if !cur.is_empty(){out.push(cur)} out }
        entries.sort_by(|a,b| { let ak=chunks(a.0.file_name().unwrap_or_default().to_string_lossy().as_ref()); let bk=chunks(b.0.file_name().unwrap_or_default().to_string_lossy().as_ref()); let mut ord=std::cmp::Ordering::Equal; for (x,y) in ak.iter().zip(&bk){ord=if x.chars().all(|c|c.is_ascii_digit())&&y.chars().all(|c|c.is_ascii_digit()){x.parse::<u128>().unwrap_or(0).cmp(&y.parse::<u128>().unwrap_or(0))}else{x.cmp(y)};if ord!=std::cmp::Ordering::Equal{return ord}} ak.len().cmp(&bk.len()) });
    }
    let mut known_hashes=std::collections::HashSet::new(); let mut known_paths=std::collections::HashSet::new();
    let project_root=project_path.parent().unwrap_or(&project_path);
    for s in project.chapters.iter().flat_map(|c| &c.scenes) { let raw=PathBuf::from(&s.image_path); let p=if raw.is_absolute(){raw}else{project_root.join(raw)}; known_paths.insert(p.canonicalize().unwrap_or(p.clone()).to_string_lossy().to_lowercase()); if let Ok(b)=std::fs::read(&p){known_hashes.insert(format!("{:x}",Sha256::digest(b)));} }
    let mut duplicate_list=Vec::new(); let mut batch_seen=std::collections::HashSet::new();
    for (source,hash) in &entries { let canonical=source.canonicalize().unwrap_or(source.clone()).to_string_lossy().to_lowercase(); let path_dup=known_paths.contains(&canonical); let content_dup=known_hashes.contains(hash)||!batch_seen.insert(hash.clone()); if path_dup||content_dup { duplicate_list.push(serde_json::json!({"source_path":source,"scene_id":project.chapters.iter().flat_map(|c|&c.scenes).find(|s|{let raw=PathBuf::from(&s.image_path);let p=if raw.is_absolute(){raw}else{project_root.join(raw)};p.canonicalize().unwrap_or(p).to_string_lossy().eq_ignore_ascii_case(&canonical)}).map(|s|s.id.clone()),"match":if path_dup{"path"}else{"content"}})); } }
    let choice=body["duplicates"].as_str().unwrap_or("ask");
    if !duplicate_list.is_empty() && choice=="ask" { return Json(ApiResponse::success(serde_json::json!({"requires_duplicate_choice":true,"duplicates":duplicate_list}))); }
    if !matches!(choice,"ask"|"skip"|"keep") {return Json(ApiResponse::error("Lựa chọn xử lý ảnh trùng không hợp lệ"));}
    let mut candidate=project.clone(); let Some(chapter)=candidate.chapters.get_mut(0) else{return Json(ApiResponse::error("Dự án không có chương"));};
    let mut imported=Vec::new(); let mut skipped=Vec::new(); let mut staged=Vec::new(); let images_dir=project_path.parent().unwrap_or(&project_path).join("images");
    if body["source_mode"].as_str().unwrap_or("copy")=="copy" { if let Err(e)=std::fs::create_dir_all(&images_dir){return Json(ApiResponse::error(&e.to_string()));} }
    for (source,hash) in entries {
        let duplicate=known_hashes.contains(&hash)||known_paths.contains(&source.canonicalize().unwrap_or(source.clone()).to_string_lossy().to_lowercase());
        if duplicate && choice=="skip" {skipped.push(source.to_string_lossy().to_string());continue;}
        let selected_ext=source.extension().and_then(|v|v.to_str()).filter(|e|e.len()<=8&&e.chars().all(|c|c.is_ascii_alphanumeric())).unwrap_or("img");
        let dest=if body["source_mode"].as_str().unwrap_or("copy")=="link" {source.clone()} else {
            let dest=images_dir.join(format!("{hash}.{selected_ext}"));
            if dest.exists() {
                let existing=std::fs::read(&dest).ok().map(|b|format!("{:x}",Sha256::digest(b)));
                if existing.as_deref()!=Some(hash.as_str()){for p in &staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error("Tệp đích content-addressed tồn tại nhưng hash không khớp"));}
            } else {
                let bytes=match std::fs::read(&source){Ok(b)=>b,Err(e)=>{for p in &staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error(&e.to_string()));}};
                if format!("{:x}",Sha256::digest(&bytes))!=hash{for p in &staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error("Tệp nguồn thay đổi trong lúc nhập ảnh; hãy thử lại"));}
                match std::fs::OpenOptions::new().write(true).create_new(true).open(&dest){
                    Ok(mut file)=>{staged.push(dest.clone());if let Err(e)=std::io::Write::write_all(&mut file,&bytes){for p in &staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error(&format!("Không thể sao chép ảnh: {e}")));}},
                    Err(e)=>{for p in &staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error(&format!("Không thể tạo tệp ảnh mới: {e}")));}
                }
            }
            dest
        };
        let ref_path=if body["source_mode"].as_str().unwrap_or("copy")=="copy" {
            PathBuf::from("images").join(format!("{hash}.{selected_ext}")).to_string_lossy().to_string()
        } else { dest.to_string_lossy().to_string() };
        let id=format!("s_{}",uuid::Uuid::new_v4().simple()); imported.push(id.clone());
        chapter.scenes.push(Scene{id,image_path:ref_path,duration_sec:3.0,zoom_center:[0.5,0.5],base_zoom:1.0,..Default::default()});
        known_hashes.insert(hash);
    }
    let frames:Vec<Value>=candidate.chapters[0].scenes.iter().enumerate().map(|(i,s)|scene_to_frame(i,s)).collect();
    if let Err(e)=state.project_manager.commit_structural_edit(&project,&project_path,candidate){for p in staged{let _=std::fs::remove_file(p);}return Json(ApiResponse::error(&e.to_string()));}
    Json(ApiResponse::success(serde_json::json!({"requires_duplicate_choice":false,"imported":imported,"skipped":skipped,"frames":frames})))
}

async fn import_text(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let text = body["text"].as_str().unwrap_or("");
    let Some(mut proj)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    let _guard=match state.project_manager.try_job_lock(&proj.project_id){Ok(g)=>g,Err(e)=>return Json(ApiResponse::error(&e.to_string()))};
    let expected_path=match state.project_manager.get_current_path(){Some(p)=>p,None=>return Json(ApiResponse::error("Hãy lưu dự án trước khi chỉnh sửa"))};
    let Some(ch)=proj.chapters.get_mut(0) else{return Json(ApiResponse::error("Không tìm thấy chương"));};
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let scene = Scene {
            id: format!(
                "s_{}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_millis()
            ),
            narration_text: line.to_string(),
            duration_sec: 3.0,
            zoom_center: [0.5, 0.5],
            base_zoom: 1.0,
            ..Default::default()
        };
        ch.scenes.push(scene);
    }
    let expected=state.project_manager.get_current_project().unwrap();
    match state.project_manager.commit_structural_edit(&expected,&expected_path,proj){Ok(())=>Json(ApiResponse::success(serde_json::json!(true))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}

async fn clear_all_frames(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let Some(mut proj)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    let _guard=match state.project_manager.try_job_lock(&proj.project_id){Ok(g)=>g,Err(e)=>return Json(ApiResponse::error(&e.to_string()))};
    let expected_path=match state.project_manager.get_current_path(){Some(p)=>p,None=>return Json(ApiResponse::error("Hãy lưu dự án trước khi chỉnh sửa"))};
    let Some(ch)=proj.chapters.get_mut(0) else{return Json(ApiResponse::error("Không tìm thấy chương"));};ch.scenes.clear();
    let expected=state.project_manager.get_current_project().unwrap();
    match state.project_manager.commit_structural_edit(&expected,&expected_path,proj){Ok(())=>Json(ApiResponse::success(serde_json::json!(true))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}

async fn update_frame(
    State(state): State<Arc<HttpState>>,
    AxPath(index): AxPath<usize>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let Some(project_id) = state.project_manager.get_current_project().map(|p| p.project_id) else {
        return Json(ApiResponse::error("Chưa mở dự án"));
    };
    // Autosave nhiều frame có thể chồng PATCH: chờ ngắn thay vì fail ngay,
    // nhưng vẫn trả lỗi nếu job dài (Narra/render) đang giữ lock.
    let _guard = {
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(600);
        loop {
            match state.project_manager.try_job_lock(&project_id) {
                Ok(guard) => break guard,
                Err(_) if std::time::Instant::now() < deadline => {
                    tokio::time::sleep(std::time::Duration::from_millis(25)).await;
                }
                Err(error) => return Json(ApiResponse::error(&error.to_string())),
            }
        }
    };
    // Đọc lại project SAU khi lấy lock để không ghi đè thay đổi vừa commit.
    let Some(expected) = state.project_manager.get_current_project() else {
        return Json(ApiResponse::error("Chưa mở dự án"));
    };
    let mut proj = expected.clone();
    let expected_path=match state.project_manager.get_current_path(){Some(p)=>p,None=>return Json(ApiResponse::error("Hãy lưu dự án trước khi chỉnh sửa"))};
    if body["text"].as_str().is_some_and(|text|expected.chapters.get(0).and_then(|c|c.scenes.get(index)).is_some_and(|scene|scene.narration_text==text)) {return Json(ApiResponse::success(serde_json::json!({"index":index})));}
    let Some(scene)=proj.chapters.get_mut(0).and_then(|c|c.scenes.get_mut(index)) else{return Json(ApiResponse::error("Frame not found"));};
    if let Some(t)=body["text"].as_str(){ if scene.narration_text!=t {scene.narration_text=t.to_string();scene.audio_path=None;scene.processing_error=None;if let Some(p)=scene.pipeline_state.as_mut(){p.tts=None;p.sync=None;p.narration=None;} } }
    match state.project_manager.commit_structural_edit(&expected,&expected_path,proj){Ok(())=>Json(ApiResponse::success(serde_json::json!({"index":index}))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}

async fn delete_frame(
    State(state): State<Arc<HttpState>>,
    AxPath(index): AxPath<usize>,
) -> Json<ApiResponse<Value>> {
    let Some(mut proj)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    let _guard=match state.project_manager.try_job_lock(&proj.project_id){Ok(g)=>g,Err(e)=>return Json(ApiResponse::error(&e.to_string()))};
    let expected_path=match state.project_manager.get_current_path(){Some(p)=>p,None=>return Json(ApiResponse::error("Hãy lưu dự án trước khi chỉnh sửa"))};
    let Some(ch)=proj.chapters.get_mut(0) else{return Json(ApiResponse::error("Không tìm thấy chương"));};if index>=ch.scenes.len(){return Json(ApiResponse::error("Frame not found"));}ch.scenes.remove(index);
    let expected=state.project_manager.get_current_project().unwrap();
    match state.project_manager.commit_structural_edit(&expected,&expected_path,proj){Ok(())=>Json(ApiResponse::success(serde_json::json!(true))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}

async fn list_stories(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Vec<StorySummary>>> {
    match state.story_db.list_stories() {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn create_story(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<StorySummary>> {
    let name = body["name"].as_str().unwrap_or("Story Arc Mới");
    let request_id = body["request_id"].as_str();
    match state.story_db.create_story_once(name, request_id) {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn list_characters(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
) -> Json<ApiResponse<Vec<CharacterProfile>>> {
    match state.story_db.list_characters(&story_id) {
        Ok(c) => Json(ApiResponse::success(c)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn get_story_profile(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
) -> Json<ApiResponse<StoryProfile>> {
    match state.story_db.get_story_profile(&story_id) {
        Ok(p) => Json(ApiResponse::success(p)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn update_story_profile(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.patch_story_profile(&story_id, &body) {
        Ok(_) => Json(ApiResponse::success(true)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn create_character(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<CharacterProfile>> {
    let name = body["canonical_name"].as_str().unwrap_or("");
    let gender = body["gender"].as_str().unwrap_or("unknown");
    let role = body["role"].as_str().unwrap_or("secondary");
    let appearance = body["appearance"].as_str().unwrap_or("");
    let speech_style = body["speech_style"].as_str().unwrap_or("");
    let description = body["description"].as_str().unwrap_or("");

    match state.story_db.create_character(
        &story_id,
        name,
        gender,
        role,
        appearance,
        speech_style,
        description,
    ) {
        Ok(c) => Json(ApiResponse::success(c)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn update_character(
    State(state): State<Arc<HttpState>>,
    AxPath((story_id, cid)): AxPath<(String, String)>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.patch_story_character(&story_id, &cid, &body) {
        Ok(_) => Json(ApiResponse::success(true)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn delete_character(
    State(state): State<Arc<HttpState>>,
    AxPath((story_id, cid)): AxPath<(String, String)>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.delete_story_character(&story_id, &cid) {
        Ok(_) => Json(ApiResponse::success(true)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn delete_story(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.delete_story(&id) {
        Ok(_) => Json(ApiResponse::success(true)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn list_lore_docs(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
) -> Json<ApiResponse<Vec<LoreDoc>>> {
    match state.story_db.list_lore_docs(&story_id) {
        Ok(docs) => Json(ApiResponse::success(docs)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn create_lore_doc(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<LoreDoc>> {
    let doc_type = body["doc_type"].as_str().unwrap_or("lore");
    let title = body["title"].as_str().unwrap_or("");
    let content = body["content"].as_str().unwrap_or("");
    let tags: Vec<String> = body["tags"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|v| v.as_str().map(|s| s.to_string()))
                .collect()
        })
        .unwrap_or_default();
    let priority = body["priority"].as_i64().unwrap_or(0) as i32;

    match state
        .story_db
        .create_lore_doc(&story_id, doc_type, title, content, &tags, priority)
    {
        Ok(doc) => Json(ApiResponse::success(doc)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn delete_lore_doc(
    State(state): State<Arc<HttpState>>,
    AxPath((story_id, doc_id)): AxPath<(String, String)>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.delete_story_lore_doc(&story_id, &doc_id) {
        Ok(_) => Json(ApiResponse::success(true)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

/// IPC and HTTP share the same scope resolution. An explicit project must be open;
/// never guess a story from list order or silently fall back for another project.
pub(crate) fn resolve_memory_story(
    project_manager: &ProjectManager,
    db: &StoryDb,
    story_id: Option<&str>,
    project_id: Option<&str>,
) -> anyhow::Result<String> {
    let current = project_manager.get_current_project();
    if let Some(project_id) = project_id {
        let project = current
            .as_ref()
            .filter(|p| p.project_id == project_id)
            .ok_or_else(|| {
                anyhow::anyhow!("Dự án được chọn chưa mở; hãy mở dự án trước khi sửa bộ nhớ")
            })?;
        let linked = project
            .story_id
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .ok_or_else(|| anyhow::anyhow!("Dự án chưa gắn truyện"))?;
        anyhow::ensure!(
            story_id.is_none_or(|s| s == linked),
            "Truyện không khớp với dự án"
        );
        db.get_story_profile(linked)?;
        return Ok(linked.to_string());
    }
    let resolved = story_id
        .or_else(|| current.as_ref().and_then(|p| p.story_id.as_deref()))
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| anyhow::anyhow!("Chưa chọn truyện hoặc dự án chưa gắn truyện"))?;
    db.get_story_profile(resolved)?;
    Ok(resolved.to_string())
}

async fn get_story_memory_state(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
    Query(query): Query<std::collections::HashMap<String, String>>,
) -> Json<ApiResponse<crate::story_memory::StoryMemorySnapshot>> {
    let result = (|| -> anyhow::Result<_> {
        let before_frame = query
            .get("before_frame")
            .map(|v| v.parse::<usize>())
            .transpose()?;
        state.story_db.story_memory_snapshot(
            &story_id,
            query.get("project_id").map(String::as_str),
            before_frame,
        )
    })();
    match result {
        Ok(snapshot) => Json(ApiResponse::success(snapshot)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn review_story_memory(
    State(state): State<Arc<HttpState>>,
    AxPath(story_id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<bool>> {
    match state.story_db.review_story_memory(&story_id, &body) {
        Ok(()) => {
            state.event_hub.emit(
                "story-memory.updated",
                serde_json::json!({"story_id": story_id}),
            );
            Json(ApiResponse::success(true))
        }
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn list_memories(
    State(state): State<Arc<HttpState>>,
    Query(query): Query<std::collections::HashMap<String, String>>,
) -> Json<ApiResponse<Vec<MemoryNote>>> {
    let result = resolve_memory_story(
        &state.project_manager,
        &state.story_db,
        query.get("story_id").map(String::as_str),
        query.get("project_id").map(String::as_str),
    )
    .and_then(|id| state.story_db.list_story_memories(&id));
    match result {
        Ok(mem) => Json(ApiResponse::success(mem)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn add_memory(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<MemoryNote>> {
    let result = (|| -> anyhow::Result<_> {
        let story_id = resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            body["story_id"].as_str(),
            body["project_id"].as_str(),
        )?;
        let content = body["content"].as_str().unwrap_or("");
        let tags: Vec<String> =
            serde_json::from_value(body.get("tags").cloned().unwrap_or(serde_json::json!([])))?;
        let note = state.story_db.add_story_memory(
            &story_id,
            content,
            body["category"].as_str().unwrap_or("general"),
            &tags,
        )?;
        state.event_hub.emit(
            "story-memory.updated",
            serde_json::json!({"story_id": story_id}),
        );
        Ok(note)
    })();
    match result {
        Ok(note) => Json(ApiResponse::success(note)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn update_memory(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<bool>> {
    let result = (|| -> anyhow::Result<_> {
        let story_id = resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            body["story_id"].as_str(),
            body["project_id"].as_str(),
        )?;
        let tags: Vec<String> =
            serde_json::from_value(body.get("tags").cloned().unwrap_or(serde_json::json!([])))?;
        state.story_db.update_story_memory(
            &story_id,
            body["id"].as_str().unwrap_or(""),
            body["content"].as_str().unwrap_or(""),
            body["category"].as_str().unwrap_or("general"),
            &tags,
        )?;
        state.event_hub.emit(
            "story-memory.updated",
            serde_json::json!({"story_id": story_id}),
        );
        Ok(true)
    })();
    match result {
        Ok(ok) => Json(ApiResponse::success(ok)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn delete_memory(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<bool>> {
    let result = (|| -> anyhow::Result<_> {
        let story_id = resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            body["story_id"].as_str(),
            body["project_id"].as_str(),
        )?;
        state
            .story_db
            .delete_story_memory(&story_id, body["id"].as_str().unwrap_or(""))?;
        state.event_hub.emit(
            "story-memory.updated",
            serde_json::json!({"story_id": story_id}),
        );
        Ok(true)
    })();
    match result {
        Ok(ok) => Json(ApiResponse::success(ok)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn clear_memories(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<usize>> {
    let result = (|| -> anyhow::Result<_> {
        let story_id = resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            body["story_id"].as_str(),
            body["project_id"].as_str(),
        )?;
        let count = state.story_db.clear_story_memories(&story_id)?;
        state.event_hub.emit(
            "story-memory.updated",
            serde_json::json!({"story_id": story_id}),
        );
        Ok(count)
    })();
    match result {
        Ok(count) => Json(ApiResponse::success(count)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

#[cfg(test)]
mod watermark_manifest_tests {
    use super::*;

    fn file(path: &std::path::Path, name: &str, index: usize) -> DownloadCropFile {
        DownloadCropFile {
            index,
            name: name.to_string(),
            path: path.to_string_lossy().into_owned(),
            asset_url: String::new(),
            width: 1,
            height: 1,
        }
    }

    #[test]
    fn watermark_cache_invalidates_when_file_set_or_contents_change() {
        let dir =
            std::env::temp_dir().join(format!("mk-watermark-manifest-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let first = dir.join("001.jpg");
        std::fs::write(&first, b"first-image").unwrap();
        let files = vec![file(&first, "001.jpg", 1)];

        assert!(!watermark_manifest_is_cached(&dir, &files));
        write_watermark_manifest(&dir, &files).unwrap();
        assert!(watermark_manifest_is_cached(&dir, &files));

        let second = dir.join("002.jpg");
        std::fs::write(&second, b"second-image").unwrap();
        let expanded = vec![files[0].clone(), file(&second, "002.jpg", 2)];
        assert!(!watermark_manifest_is_cached(&dir, &expanded));

        std::fs::write(&first, b"replaced-image-with-new-size").unwrap();
        assert!(!watermark_manifest_is_cached(&dir, &files));
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn keep_old_rescan_keeps_skipped_and_adds_new_boxes() {
        let mark = |file: &str, box_2d: [u32; 4], skipped: bool| {
            crate::image_workflow::WatermarkBoxMark {
                file: file.into(),
                box_2d,
                mask_boxes: Vec::new(),
                polygon: Vec::new(),
                skipped,
            }
        };
        let old = vec![
            mark("a.jpg", [100, 100, 200, 400], true),
            mark("a.jpg", [300, 100, 400, 400], false),
        ];
        let new = vec![
            // trùng gần hệt box cũ → phải bỏ, giữ cờ skipped=true
            mark("a.jpg", [102, 102, 198, 398], false),
            // vùng mới → thêm vào
            mark("b.jpg", [500, 50, 560, 600], false),
        ];
        let merged = merge_watermark_marks(old, new);
        assert_eq!(merged.len(), 3);
        assert!(merged[0].skipped, "box cũ đã bỏ qua phải giữ nguyên");
        assert_eq!(merged[2].file, "b.jpg");

        let old = vec![mark("c.jpg", [100, 100, 200, 900], false)];
        let new = vec![mark("c.jpg", [100, 850, 200, 1000], false)];
        let merged = merge_watermark_marks(old, new);
        assert_eq!(merged.len(), 2, "box dài chỉ giao một phần không được coi là trùng");
    }
}

#[cfg(test)]
mod watermark_session_regression_tests {
    use super::*;

    fn source_file(path: &str) -> DownloadCropFile {
        DownloadCropFile {
            index: 0, name: path.into(), path: path.into(), asset_url: String::new(),
            width: 100, height: 100,
        }
    }

    fn mark(file: &str, offset: u32, skipped: bool) -> WatermarkBoxMark {
        WatermarkBoxMark {
            file: file.into(), box_2d: [offset, 10, offset + 10, 20],
            mask_boxes: vec![], polygon: vec![], skipped,
        }
    }

    async fn fixture() -> (ImageWorkflowService, std::path::PathBuf, DownloadCropSessionData) {
        let root = std::env::temp_dir().join(format!("mk-watermark-session-{}", uuid::Uuid::new_v4()));
        let service = ImageWorkflowService::new_for_tests(root.join("sessions"));
        service.get_or_create_session("scan", None).await;
        let session = service.update_session("scan", |s| {
            s.downloaded_files = vec![source_file("source-a/001.jpg"), source_file("source-a/002.jpg")];
        }).await.unwrap();
        (service, root, session)
    }

    #[test]
    fn frame_mapping_preserves_approved_silent_narration_and_pipeline_metadata() {
        let scene = Scene {
            pipeline_state: Some(PipelineState {
                narration: Some(NarrationState {
                    evidence: serde_json::json!({"silent": true}),
                    prompt_version: "opencode-bubbles-v1".into(), text: String::new(),
                    provider: "opencode".into(), model: "vision".into(), generated_at: 1,
                }),
                tts: Some(TtsState { audio_path: "voice.wav".into(), duration_sec: 1.0, hash: "hash".into() }),
                needs_review: true,
                ..Default::default()
            }),
            ..Default::default()
        };
        let restored: Scene = serde_json::from_value(serde_json::to_value(scene).unwrap()).unwrap();
        let frame = scene_to_frame(3, &restored);
        assert_eq!(frame["text"], "");
        assert_eq!(frame["pipeline_state"]["narration"]["prompt_version"], "opencode-bubbles-v1");
        assert_eq!(frame["pipeline_state"]["narration"]["text"], "");
        assert_eq!(frame["pipeline_state"]["narration"]["evidence"]["silent"], true);
        assert_eq!(frame["pipeline_state"]["tts"]["audio_path"], "voice.wav");
        assert_eq!(frame["pipeline_state"]["needs_review"], true);
        assert_eq!(scene_to_frame(0, &Scene::default())["pipeline_state"]["status"], "idle");
    }

    #[tokio::test]
    async fn stale_scan_cannot_commit_after_delete_recreate_or_input_reload() {
        let (service, root, original) = fixture().await;
        let staged = vec![mark("source-a/001.jpg", 10, false)];
        commit_watermark_scan(&service, &original, staged.clone(),
            vec!["source-a/001.jpg".into()], true, false, true).await.unwrap();
        let replacement = service.update_session("scan", |s| {
            s.downloaded_files = vec![source_file("source-b/001.jpg")];
        }).await.unwrap();
        assert_ne!(original.input_revision, replacement.input_revision);
        assert!(replacement.watermark_rescan_boxes.is_empty());
        assert!(replacement.watermark_rescan_files.is_empty());
        assert!(commit_watermark_scan(&service, &original, staged.clone(),
            vec![], true, true, true).await.is_none());
        assert!(service.delete_session("scan").await);
        assert!(commit_watermark_scan(&service, &replacement, vec![], vec![], true, true, true).await.is_none());
        assert!(!root.join("sessions/scan").exists());
        service.get_or_create_session("scan", None).await;
        let recreated = service.update_session("scan", |s| {
            s.downloaded_files = original.downloaded_files.clone();
        }).await.unwrap();
        assert!(commit_watermark_scan(&service, &original, staged, vec![], true, true, true).await.is_none());
        let reloaded = service.update_session("scan", |s| s.invalidate_watermark_inputs()).await.unwrap();
        assert_eq!(recreated.downloaded_files, reloaded.downloaded_files);
        assert_ne!(recreated.input_revision, reloaded.input_revision);
        assert!(commit_watermark_scan(&service, &recreated, vec![], vec![], false, true, false).await.is_none());
        let _ = std::fs::remove_dir_all(root);
    }

    #[tokio::test]
    async fn input_replacement_prunes_active_boxes_and_scan_membership_on_disk() {
        let (service, root, original) = fixture().await;
        commit_watermark_scan(&service, &original, vec![mark("source-a/001.jpg", 10, true)],
            vec!["source-a/001.jpg".into()], false, false, false).await.unwrap();
        commit_watermark_scan(&service, &original, vec![mark("source-a/002.jpg", 20, false)],
            vec!["source-a/002.jpg".into()], true, false, false).await.unwrap();
        let replacement = service.update_session("scan", |s| {
            s.downloaded_files = vec![source_file("source-b/001.jpg")];
        }).await.unwrap();
        assert!(replacement.watermark_boxes.is_empty());
        assert!(replacement.watermark_scanned_files.is_empty());
        assert!(replacement.watermark_rescan_boxes.is_empty());
        assert!(replacement.watermark_rescan_files.is_empty());
        assert!(!replacement.watermarks_scanned);
        let persisted = service.load_session_from_disk("scan").unwrap();
        assert_eq!(persisted.input_revision, replacement.input_revision);
        assert!(persisted.watermark_boxes.is_empty());
        assert!(persisted.watermark_rescan_boxes.is_empty());
        assert!(!watermark_marks_match_inputs(&replacement.downloaded_files,
            &[mark("source-a/001.jpg", 10, false)]));
        assert!(watermark_marks_match_inputs(&replacement.downloaded_files,
            &[mark("source-b/001.jpg", 10, false)]));
        let _ = std::fs::remove_dir_all(root);
    }

    #[tokio::test]
    async fn checkpoints_errors_and_final_response_keep_latest_reviews_and_new_detections() {
        let (service, root, original) = fixture().await;
        let stale = vec![mark("source-a/001.jpg", 10, false)];
        commit_watermark_scan(&service, &original, stale.clone(),
            vec!["source-a/001.jpg".into()], false, false, false).await.unwrap();
        service.update_session("scan", |s| {
            apply_watermark_reviews(s, &[mark("source-a/001.jpg", 10, true)]);
            s.watermark_boxes.push(mark("source-a/002.jpg", 30, false));
        }).await.unwrap();
        // Cùng helper được dùng cả checkpoint thành công và checkpoint lỗi.
        let interrupted = commit_watermark_scan(&service, &original, stale.clone(),
            vec!["source-a/001.jpg".into()], false, false, false).await.unwrap();
        assert!(interrupted.watermark_boxes[0].skipped);
        assert_eq!(interrupted.watermark_boxes.len(), 2);
        assert_eq!(interrupted.watermark_scanned_files.len(), 1);
        let completed = commit_watermark_scan(&service, &original, stale,
            vec!["source-a/002.jpg".into()], false, true, false).await.unwrap();
        let response = watermark_review_response(&completed);
        assert_eq!(response["boxes"][0]["skipped"], true);
        assert_eq!(response["count"], 2);
        assert!(completed.watermarks_scanned);
        // Client cũ gửi danh sách ngắn không được xoá phát hiện mới / scan progress.
        let reviewed = service.update_session("scan", |s| {
            apply_watermark_reviews(s, &[mark("source-a/001.jpg", 10, false)]);
        }).await.unwrap();
        assert!(!reviewed.watermark_boxes[0].skipped);
        assert_eq!(reviewed.watermark_boxes.len(), 2);
        assert_eq!(reviewed.watermark_scanned_files.len(), 2);
        let persisted = service.load_session_from_disk("scan").unwrap();
        assert_eq!(persisted.watermark_boxes.len(), 2);
        assert!(!persisted.watermark_boxes[0].skipped);
        assert_eq!(persisted.watermark_scanned_files.len(), 2);
        let _ = std::fs::remove_dir_all(root);
    }

    #[tokio::test]
    async fn force_promotion_uses_reviews_committed_after_scan_started() {
        let (service, root, original) = fixture().await;
        service.update_session("scan", |s| {
            s.watermark_boxes = vec![mark("source-a/001.jpg", 10, false)];
        }).await.unwrap();
        let detected = vec![mark("source-a/001.jpg", 10, false), mark("source-a/002.jpg", 20, false)];
        commit_watermark_scan(&service, &original, detected.clone(), vec![], true, false, false).await.unwrap();
        service.update_session("scan", |s| {
            apply_watermark_reviews(s, &[mark("source-a/001.jpg", 10, true)]);
        }).await.unwrap();
        let promoted = commit_watermark_scan(&service, &original, detected, vec![], true, true, false).await.unwrap();
        assert_eq!(promoted.watermark_boxes.len(), 2);
        assert!(promoted.watermark_boxes[0].skipped);
        assert!(promoted.watermark_rescan_boxes.is_empty());
        assert_eq!(watermark_review_response(&promoted)["boxes"][0]["skipped"], true);
        let _ = std::fs::remove_dir_all(root);
    }
}

#[cfg(test)]
mod story_memory_contract_tests {
    use super::*;

    fn fixture() -> (Arc<HttpState>, std::path::PathBuf) {
        let dir = std::env::temp_dir().join(format!("mk-memory-http-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let settings_manager = Arc::new(SettingsManager::new(&dir).unwrap());
        let project_manager = Arc::new(ProjectManager::new(settings_manager.clone()));
        let story_brain = Arc::new(StoryBrainService::new());
        let event_hub = Arc::new(EventHub::new(16));
        let story_db = Arc::new(StoryDb::new(std::path::Path::new(":memory:")).unwrap());
        let job_manager = Arc::new(crate::jobs::JobManager::new(
            Arc::new(crate::render_engine::RenderEngine::new()),
            Arc::new(crate::tts::TtsService::new()),
            settings_manager.clone(),
            project_manager.clone(),
            event_hub.clone(),
        ));
        (
            Arc::new(HttpState {
                settings_manager,
                project_manager,
                story_brain,
                story_db,
                event_hub,
                image_service: Arc::new(ImageWorkflowService::new_for_tests(
                    dir.join("download_crop"),
                )),
                job_manager,
                api_token: Arc::new("test".into()),
                scraper_tasks: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
            }),
            dir,
        )
    }

    #[tokio::test]
    async fn story_creation_retries_keep_the_same_id() {
        let (state, dir) = fixture();
        let request_id = uuid::Uuid::new_v4().to_string();
        let body = serde_json::json!({ "name": "Story", "request_id": request_id });
        let Json(first) = create_story(State(state.clone()), Json(body.clone())).await;
        assert!(first.ok);
        let first_id = first.data.unwrap().id;
        let Json(retry) = create_story(State(state.clone()), Json(body)).await;
        assert!(retry.ok);
        assert_eq!(retry.data.unwrap().id, first_id);

        let Json(conflict) = create_story(
            State(state.clone()),
            Json(serde_json::json!({ "name": "Other", "request_id": request_id })),
        )
        .await;
        assert!(!conflict.ok);
        let Json(invalid) = create_story(
            State(state.clone()),
            Json(serde_json::json!({ "name": "Story", "request_id": "invalid" })),
        )
        .await;
        assert!(!invalid.ok);
        assert_eq!(state.story_db.list_stories().unwrap().len(), 1);
        drop(state);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[tokio::test]
    async fn direct_image_import_is_ordered_validated_deduplicated_and_durable() {
        let (state, dir) = fixture();
        let mk = dir.join("truyện.mk");
        state.project_manager.new_project_with_path("truyện",None,None,Some(&mk)).unwrap();
        let source = dir.join("ảnh 10.png");
        let other = dir.join("ảnh 2.png");
        image::RgbImage::from_pixel(4,4,image::Rgb([10,20,30])).save(&source).unwrap();
        image::RgbImage::from_pixel(4,4,image::Rgb([30,20,10])).save(&other).unwrap();
        let Json(first)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[source.clone(),other.clone()],"order":"natural","source_mode":"copy","duplicates":"ask"}))).await;
        assert!(first.ok);
        assert_eq!(first.data.as_ref().unwrap()["imported"].as_array().unwrap().len(),2);
        let project=state.project_manager.get_current_project().unwrap();
        assert!(project.chapters[0].scenes[0].image_path.contains("images"));
        let first_bytes=std::fs::read(dir.join(&project.chapters[0].scenes[0].image_path)).unwrap();
        let expected_first=std::fs::read(&other).unwrap();
        assert_eq!(first_bytes,expected_first,"natural ordering should place frame 2 before frame 10");
        assert!(dir.join(&project.chapters[0].scenes[0].image_path).is_file());
        let persisted:Project=serde_json::from_slice(&std::fs::read(&mk).unwrap()).unwrap();
        assert_eq!(persisted.chapters[0].scenes.len(),2);
        let dupe=dir.join("same-bytes.png");std::fs::copy(dir.join(&persisted.chapters[0].scenes[0].image_path),&dupe).unwrap();
        let Json(prompt)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[dupe],"duplicates":"ask"}))).await;
        assert!(prompt.ok);assert_eq!(prompt.data.unwrap()["requires_duplicate_choice"],true);
        let dupe=dir.join("same-bytes.png");
        let Json(skipped)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[dupe],"duplicates":"skip"}))).await;
        assert_eq!(skipped.data.unwrap()["skipped"].as_array().unwrap().len(),1);
        let linked=dir.join("linked.png");image::RgbImage::from_pixel(4,4,image::Rgb([1,2,3])).save(&linked).unwrap();
        let Json(link_result)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[linked.clone()],"source_mode":"link","duplicates":"keep"}))).await;
        assert_eq!(link_result.data.unwrap()["imported"].as_array().unwrap().len(),1);
        let linked_scene=state.project_manager.get_current_project().unwrap().chapters[0].scenes.last().unwrap().clone();
        assert_eq!(std::path::Path::new(&linked_scene.image_path),linked.as_path());
        let odd=dir.join("no-extension!");
        let mut encoded=std::io::Cursor::new(Vec::new());
        image::DynamicImage::ImageRgb8(image::RgbImage::from_pixel(4,4,image::Rgb([9,8,7]))).write_to(&mut encoded,image::ImageFormat::Png).unwrap();
        std::fs::write(&odd,encoded.into_inner()).unwrap();
        let Json(odd_result)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[odd],"source_mode":"copy","duplicates":"keep"}))).await;
        assert_eq!(odd_result.data.unwrap()["imported"].as_array().unwrap().len(),1);
        let odd_scene=state.project_manager.get_current_project().unwrap().chapters[0].scenes.last().unwrap().clone();
        assert!(odd_scene.image_path.ends_with(".img"));
        assert!(dir.join(&odd_scene.image_path).is_file());
        let bad=dir.join("hư.bmp");std::fs::write(&bad,b"not an image").unwrap();
        let before=state.project_manager.get_current_project().unwrap().chapters[0].scenes.len();
        let Json(invalid)=import_images(State(state.clone()),Json(serde_json::json!({"file_paths":[bad]}))).await;
        assert!(!invalid.ok);assert_eq!(state.project_manager.get_current_project().unwrap().chapters[0].scenes.len(),before);
        assert_eq!(serde_json::from_slice::<Project>(&std::fs::read(&mk).unwrap()).unwrap().chapters[0].scenes.len(),before);
        let _=std::fs::remove_dir_all(dir);
    }

    #[tokio::test]
    async fn render_full_rejects_unknown_mode_and_force_flags_for_split_modes() {
        let (state,dir)=fixture();
        state.project_manager.new_project_with_path("mode-check",None,None,Some(&dir.join("mode-check.mk"))).unwrap();
        let Json(unknown)=render_full(State(state.clone()),Json(serde_json::json!({"mode":"provider"}))).await;
        assert!(!unknown.ok);
        let Json(forced)=render_full(State(state.clone()),Json(serde_json::json!({"mode":"tts_only","force_tts":true}))).await;
        assert!(!forced.ok);
        let _=std::fs::remove_dir_all(dir);
    }

    #[tokio::test]
    async fn http_manual_facts_contract_is_scoped_and_emits_updates() {
        let (state, dir) = fixture();
        let a = state.story_db.create_story("A").unwrap();
        let b = state.story_db.create_story("B").unwrap();
        let mut events = state.event_hub.subscribe();
        let legacy = state
            .story_db
            .add_memory("unassigned", "general", &[])
            .unwrap();
        let Json(empty) = list_memories(State(state.clone()), Query(Default::default())).await;
        assert!(!empty.ok);
        let Json(bad) = add_memory(
            State(state.clone()),
            Json(serde_json::json!({"story_id":a.id,"memory_text":"wrong contract"})),
        )
        .await;
        assert!(!bad.ok);
        let Json(added) = add_memory(State(state.clone()), Json(serde_json::json!({"story_id":a.id,"content":"fact","category":"canon","tags":["tag"]}))).await;
        assert!(added.ok);
        let note = added.data.unwrap();
        assert_eq!(note.story_id.as_deref(), Some(a.id.as_str()));
        assert_eq!(events.try_recv().unwrap().event, "story-memory.updated");
        let Json(wrong) = update_memory(
            State(state.clone()),
            Json(serde_json::json!({"story_id":b.id,"id":note.id,"content":"wrong"})),
        )
        .await;
        assert!(!wrong.ok);
        let Json(updated) = update_memory(State(state.clone()), Json(serde_json::json!({"story_id":a.id,"id":note.id,"content":"edited","category":"canon","tags":["tag"]}))).await;
        assert!(updated.ok);
        let Json(list) = list_memories(
            State(state.clone()),
            Query(std::collections::HashMap::from([(
                "story_id".into(),
                a.id.clone(),
            )])),
        )
        .await;
        assert_eq!(list.data.unwrap()[0].content, "edited");
        let Json(wrong_delete) = delete_memory(
            State(state.clone()),
            Json(serde_json::json!({"story_id":b.id,"id":note.id})),
        )
        .await;
        assert!(!wrong_delete.ok);
        let Json(cleared) = clear_memories(
            State(state.clone()),
            Json(serde_json::json!({"story_id":a.id})),
        )
        .await;
        assert_eq!(cleared.data, Some(1));
        assert!(state
            .story_db
            .list_memories()
            .unwrap()
            .iter()
            .any(|m| m.id == legacy.id));
        let Json(missing) = delete_memory(
            State(state.clone()),
            Json(serde_json::json!({"story_id":a.id,"id":note.id})),
        )
        .await;
        assert!(!missing.ok);
        state
            .project_manager
            .new_project("P", Some(b.id.clone()), None).unwrap();
        assert_eq!(
            resolve_memory_story(&state.project_manager, &state.story_db, None, None).unwrap(),
            b.id
        );
        assert!(resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            None,
            Some("unopened")
        )
        .is_err());
        let project = state.project_manager.get_current_project().unwrap();
        assert!(resolve_memory_story(
            &state.project_manager,
            &state.story_db,
            Some(&a.id),
            Some(&project.project_id)
        )
        .is_err());
        let Json(snapshot) = get_story_memory_state(
            State(state.clone()),
            AxPath(b.id.clone()),
            Query(Default::default()),
        )
        .await;
        assert!(snapshot.ok);
        assert_eq!(snapshot.data.unwrap().story_id, b.id);
        let character = state
            .story_db
            .create_character(&b.id, "Old", "unknown", "secondary", "blue coat", "", "")
            .unwrap();
        let Json(reviewed) = review_story_memory(
            State(state.clone()),
            AxPath(b.id.clone()),
            Json(serde_json::json!({"kind":"entity","key":character.id,"value":"Confirmed"})),
        )
        .await;
        assert!(reviewed.ok);
        let reviewed_snapshot = state
            .story_db
            .story_memory_snapshot(&b.id, None, None)
            .unwrap();
        assert!(reviewed_snapshot
            .entities
            .iter()
            .any(|e| e.id == character.id && e.name == "Confirmed" && e.user_locked));
        let lore = state
            .story_db
            .create_lore_doc(&b.id, "fact", "title", "text", &[], 0)
            .unwrap();
        let Json(wrong_character) = delete_character(
            State(state.clone()),
            AxPath((a.id.clone(), character.id.clone())),
        )
        .await;
        assert!(!wrong_character.ok);
        let Json(deleted_character) =
            delete_character(State(state.clone()), AxPath((b.id.clone(), character.id))).await;
        assert!(deleted_character.ok);
        let Json(deleted_lore) =
            delete_lore_doc(State(state.clone()), AxPath((b.id.clone(), lore.id))).await;
        assert!(deleted_lore.ok);
        assert!(state.story_db.get_story_profile(&b.id).is_ok());
        drop(state);
        let _ = std::fs::remove_dir_all(dir);
    }
}

async fn get_job_status(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Option<crate::models::Job>>> {
    let job = state.job_manager.get_job(&id).await;
    Json(ApiResponse::success(job))
}

async fn cancel_job(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<bool>> {
    let ok = state.job_manager.cancel_job(&id).await;
    Json(ApiResponse::success(ok))
}

async fn run_pipeline_batch(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let proj = match state.project_manager.get_current_project() {
        Some(p) => p,
        None => return Json(ApiResponse::error("Chưa mở dự án")),
    };

    let force = body["force"].as_bool().unwrap_or(false);
    let start_idx = body["start_frame_index"].as_u64().map(|v| v as usize);
    let continue_review = body["continue_review"].as_bool().unwrap_or(false);
    let dry_run = body["dry_run"].as_bool().unwrap_or(false);

    let opts = crate::jobs::BatchRunOptions {
        start_frame_index: start_idx,
        force,
        dry_run,
        continue_review,
    };

    let job_mgr = state.job_manager.clone();
    let job_id = format!("job_{}", uuid::Uuid::new_v4().simple());
    let jid = job_id.clone();

    tokio::spawn(async move {
        if let Err(e) = job_mgr
            .run_batch_narration(Some(jid.clone()), proj, opts)
            .await
        {
            job_mgr
                .fail_job(&jid, "pipeline.run-batch", &e.to_string())
                .await;
            log::error!("AI Batch Narration background job thất bại: {}", e);
        }
    });

    Json(ApiResponse::success(serde_json::json!({ "id": job_id })))
}

async fn render_full(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let proj = match state.project_manager.get_current_project() {
        Some(p) => p,
        None => return Json(ApiResponse::error("Chưa mở dự án")),
    };

    let mode=body["mode"].as_str().unwrap_or("full");
    if !matches!(mode,"full"|"tts_only"|"render_only") {return Json(ApiResponse::error("mode must be full, tts_only or render_only"));}
    let force_text = body["force_text"].as_bool().unwrap_or(false);
    let force_tts = body["force_tts"].as_bool().unwrap_or(false);
    if mode!="full" && (force_text || force_tts) {return Json(ApiResponse::error("force_text and force_tts must be false for split modes"));}
    // "Chạy mới từ Text" ≡ text + TTS đều mới → luôn ép TTS + dọn audio/segment cũ.
    let effective_force_tts = force_tts || force_text;
    let start_idx = body["start_frame_index"].as_u64().map(|v| v as usize);

    // Profile hiệu lực cho lần render này: ưu tiên profile truyền từ FE (Studio tab),
    // fallback về profile đã lưu thành mặc định trong settings.json.
    let profile = body
        .get("profile")
        .and_then(|p| serde_json::from_value::<crate::models::RenderProfile>(p.clone()).ok())
        .unwrap_or_else(|| state.settings_manager.get_render_profile());

    // Xác định đường dẫn thư mục xuất video và file mp4
    // Cách ly cache chunk/tts theo safe_title của từng project để tránh ghi đè lẫn nhau khi nhiều .mk chung 1 folder
    let (output_dir, final_mp4) = if let Some(p_path) = state.project_manager.get_current_path() {
        let p_dir = p_path.parent().unwrap_or(&p_path).to_path_buf();
        let render_root = p_dir.join("render");
        let safe_title = proj
            .title
            .replace(['\\', '/', ':', '*', '?', '"', '<', '>', '|'], "_");
        let safe_title = if safe_title.trim().is_empty() {
            "render".to_string()
        } else {
            safe_title
        };
        let final_mp4 = render_root.join(format!("{}.mp4", &safe_title));
        let chunk_cache_dir = render_root.join(&safe_title);
        (chunk_cache_dir, final_mp4)
    } else {
        let default_dir = std::env::temp_dir().join("mk_render");
        (default_dir.clone(), default_dir.join("render.mp4"))
    };

    // Khởi chạy tác vụ render trong background thread
    let job_mgr = state.job_manager.clone();
    let job_id = format!("job_{}", uuid::Uuid::new_v4().simple());
    let jid = job_id.clone();
    let job_type=match mode {"tts_only"=>"render.tts-only","render_only"=>"render.render-only",_=>"render.full"};
    let mode=mode.to_string();

    tokio::spawn(async move {
        // Đăng ký job render.full NGAY từ đầu để poll `/jobs/{id}` tìm thấy
        // và cancel/fail hoạt động đúng trong suốt cả bước narration + render.
        job_mgr
            .register_job_if_absent(crate::models::Job::new(
                jid.clone(),
                job_type.to_string(),
                "Đang chuẩn bị (narration & render)...".to_string(),
            ))
            .await;
        let _cancel_flag = job_mgr.get_or_create_cancel_flag(&jid).await;

        match mode.as_str() {
            "tts_only" => { if let Err(e)=job_mgr.run_tts_only(Some(jid.clone()),proj,output_dir,profile).await { log::error!("TTS-only failed: {}",e); } return; }
            "render_only" => { if let Err(e)=job_mgr.run_render_only(Some(jid.clone()),proj,output_dir,final_mp4,profile).await { log::error!("Render-only failed: {}",e); } return; }
            _ => {}
        }

        // Chạy quy trình streaming gối đầu đa tầng (Narration -> TTS -> Ken Burns Render song song qua mpsc)
        if let Err(e) = job_mgr
            .run_streaming_full_pipeline(
                Some(jid.clone()),
                proj,
                output_dir,
                final_mp4,
                profile,
                force_text,
                effective_force_tts,
                start_idx,
            )
            .await
        {
            log::error!("Render full streaming pipeline thất bại: {}", e);
            job_mgr.fail_job(&jid, "render.full", &e.to_string()).await;
        }
    });

    Json(ApiResponse::success(serde_json::json!({ "id": job_id })))
}

async fn pipeline_retry_failed(State(state): State<Arc<HttpState>>, Json(body): Json<Value>) -> Json<ApiResponse<Value>> {
    let Some(project)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    if body["project_id"].as_str()!=Some(project.project_id.as_str()){return Json(ApiResponse::error("Project ID không khớp dự án đang mở"));}
    let Some(scene_ids)=body["scene_ids"].as_array().map(|v|v.iter().filter_map(Value::as_str).map(str::to_owned).collect::<Vec<_>>()) else{return Json(ApiResponse::error("Thiếu scene_ids"));};
    let stage=body["stage"].as_str().unwrap_or("");
    let profile=body.get("profile").and_then(|v|serde_json::from_value::<crate::models::RenderProfile>(v.clone()).ok());
    match state.job_manager.retry_failed_frames(project,scene_ids,stage.to_string(),profile).await {
        Ok(job_id)=>Json(ApiResponse::success(serde_json::json!({"id":job_id}))),
        Err(e)=>Json(ApiResponse::error(&e.to_string()))
    }
}
async fn pipeline_error_frames(State(state): State<Arc<HttpState>>) -> Json<ApiResponse<Value>> {
    let frames:Vec<Value>=state.project_manager.get_current_project().map(|p|p.chapters.iter().flat_map(|c|&c.scenes).filter_map(|s|s.processing_error.as_ref().map(|e|serde_json::json!({"scene_id":s.id,"image":s.image_path,"stage":e.stage,"error":e.error,"failed_at":e.failed_at}))).collect()).unwrap_or_default();
    Json(ApiResponse::success(serde_json::json!({"error_frames":frames,"total":frames.len()})))
}
async fn pipeline_tts_frame(State(state): State<Arc<HttpState>>, Json(body): Json<Value>) -> Json<ApiResponse<Value>> {
    let Some(project)=state.project_manager.get_current_project() else{return Json(ApiResponse::error("Chưa mở dự án"));};
    let Some(project_id)=body["project_id"].as_str() else{return Json(ApiResponse::error("Thiếu project_id"));};
    if project_id!=project.project_id{return Json(ApiResponse::error("Project ID không khớp dự án đang mở"));}
    let Some(scene_id)=body["scene_id"].as_str() else{return Json(ApiResponse::error("Thiếu scene_id"));};
    let profile=match body.get("profile").cloned().and_then(|v|serde_json::from_value::<crate::models::RenderProfile>(v).ok()){Some(p)=>p,None=>state.settings_manager.get_render_profile()};
    match state.job_manager.regenerate_frame_tts(project,scene_id.to_string(),profile).await {Ok(state)=>Json(ApiResponse::success(serde_json::json!({"tts":state}))),Err(e)=>Json(ApiResponse::error(&e.to_string()))}
}
async fn list_tools() -> Json<ApiResponse<Vec<Value>>> {
    Json(ApiResponse::success(vec![
        serde_json::json!({ "id": "download-images", "title": "Tải ảnh chương", "kind": "contextual", "description": "Tải chương truyện về máy." }),
        serde_json::json!({ "id": "crop-images", "title": "Cắt ảnh ghép", "kind": "contextual", "description": "Cắt ảnh ghép theo thứ tự." }),
        serde_json::json!({ "id": "merge-videos", "title": "Ghép video", "kind": "global", "description": "Ghép các video đã render thành một video dài." }),
    ]))
}

async fn run_merge_videos(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let input_files: Vec<String> = body["payload"]["input_files"]
        .as_array()
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_str().map(|s| s.to_string()))
                .collect()
        })
        .unwrap_or_default();

    let output_file_str = body["payload"]["output_file"].as_str().unwrap_or("");
    if input_files.len() < 2 || output_file_str.is_empty() {
        return Json(ApiResponse::error(
            "Cần ít nhất 2 video và đường dẫn xuất video hợp lệ",
        ));
    }

    let job_id = format!("job_merge_{}", uuid::Uuid::new_v4().simple());
    let jid = job_id.clone();
    let mut job = crate::models::Job::new(
        jid.clone(),
        "tools.merge_videos".to_string(),
        "Đang chuẩn bị ghép nối các video...".to_string(),
    );
    job.progress = 10.0;

    state.job_manager.register_job_if_absent(job).await;

    let job_mgr = state.job_manager.clone();
    let out_str = output_file_str.to_string();

    tokio::spawn(async move {
        match job_mgr
            .merge_videos(input_files, out_str, Some(jid.clone()))
            .await
        {
            Ok(_) => {
                job_mgr
                    .mark_job_completed(&jid, "tools.merge_videos", "Ghép video hoàn tất")
                    .await;
            }
            Err(e) => {
                log::error!("Lỗi khi chạy merge_videos: {}", e);
                job_mgr
                    .fail_job(&jid, "tools.merge_videos", &e.to_string())
                    .await;
            }
        }
    });

    Json(ApiResponse::success(serde_json::json!({
        "id": job_id,
        "status": "running",
        "progress": 10,
        "message": "Đang ghép nối video..."
    })))
}

async fn list_workflow_series(
    State(state): State<Arc<HttpState>>,
) -> Json<ApiResponse<Vec<Value>>> {
    match state.story_db.list_download_series() {
        Ok(list) => Json(ApiResponse::success(list)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn create_workflow_series(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let name = body["name"].as_str().unwrap_or("Bộ Truyện Mới");
    let source_url = body["source_url"].as_str().unwrap_or("");
    match state.story_db.create_download_series(name, source_url) {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn serve_asset(
    State(state): State<Arc<HttpState>>,
    AxPath(path): AxPath<String>,
) -> impl axum::response::IntoResponse {
    let decoded = urlencoding::decode(&path)
        .unwrap_or(std::borrow::Cow::Borrowed(&path))
        .to_string();
    // Chặn path traversal và UNC
    if decoded.contains("..") || decoded.starts_with("\\\\") {
        return (
            axum::http::StatusCode::FORBIDDEN,
            "Đường dẫn không được phép",
        )
            .into_response();
    }
    let clean_path = decoded.trim_start_matches('/');
    let mut resolved_path = std::path::PathBuf::from(clean_path);

    if !resolved_path.exists() {
        let proj_path = state.project_manager.get_current_path();
        if let Some(found) = crate::media_path::MediaPathResolver::resolve(
            clean_path,
            proj_path.as_deref(),
            None,
            &[],
        ) {
            resolved_path = found;
        } else if let Some(found) =
            crate::media_path::MediaPathResolver::resolve(&decoded, proj_path.as_deref(), None, &[])
        {
            resolved_path = found;
        }
    }

    if resolved_path.exists() && resolved_path.is_file() {
        if let Ok(bytes) = tokio::fs::read(&resolved_path).await {
            let path_str = resolved_path.to_string_lossy().to_lowercase();
            let mime = if bytes.starts_with(b"\xff\xd8\xff") {
                "image/jpeg"
            } else if bytes.starts_with(b"\x89PNG") {
                "image/png"
            } else if bytes.starts_with(b"RIFF") && bytes.len() >= 12 && &bytes[8..12] == b"WEBP" {
                "image/webp"
            } else if bytes.starts_with(b"GIF87a") || bytes.starts_with(b"GIF89a") {
                "image/gif"
            } else if path_str.ends_with(".png") {
                "image/png"
            } else if path_str.ends_with(".jpg") || path_str.ends_with(".jpeg") {
                "image/jpeg"
            } else if path_str.ends_with(".webp") {
                "image/webp"
            } else if path_str.ends_with(".mp4") {
                "video/mp4"
            } else if path_str.ends_with(".mp3") || path_str.ends_with(".wav") {
                "audio/mpeg"
            } else {
                "application/octet-stream"
            };

            return (
                [
                    (axum::http::header::CONTENT_TYPE, mime),
                    (
                        axum::http::header::CACHE_CONTROL,
                        "no-cache, must-revalidate",
                    ),
                ],
                bytes,
            )
                .into_response();
        }
    }

    (axum::http::StatusCode::NOT_FOUND, "Asset not found").into_response()
}

async fn list_workflow_sessions(
    State(state): State<Arc<HttpState>>,
) -> Json<ApiResponse<Vec<Value>>> {
    let sessions = state.image_service.list_sessions().await;
    let list = sessions
        .into_iter()
        .filter_map(|s| {
            let first_image = s.downloaded_files.first()?;
            let folder = s
                .source_dir
                .as_deref()
                .filter(|path| !path.trim().is_empty())
                .map(str::to_owned)
                .or_else(|| {
                    std::path::Path::new(&first_image.path)
                        .parent()
                        .map(|path| path.to_string_lossy().to_string())
                })
                .unwrap_or_else(|| s.download_dir.clone());
            let name = std::path::Path::new(&folder)
                .file_name()
                .map(|part| part.to_string_lossy().to_string())
                .filter(|part| !part.is_empty())
                .unwrap_or_else(|| folder.clone());
            Some(serde_json::json!({
                "session_id": s.session_id,
                "name": name,
                "source_dir": folder,
                "status": s.status,
                "downloaded_count": s.downloaded_files.len(),
                "cropped_count": s.cropped_count,
                "updated_at": s.updated_at,
                "missing": !std::path::Path::new(&first_image.path).is_file(),
                "has_crop_draft": s.crop_draft.is_some(),
            }))
        })
        .take(30)
        .collect();
    Json(ApiResponse::success(list))
}

async fn create_workflow_session(
    State(state): State<Arc<HttpState>>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let id = format!("session_{}", uuid::Uuid::new_v4().simple());
    let origin = body["launch_origin"].as_str().unwrap_or("start_screen");
    let session = state
        .image_service
        .get_or_create_session(&id, Some(origin))
        .await;
    Json(ApiResponse::success(
        serde_json::to_value(session).unwrap_or_default(),
    ))
}

async fn get_workflow_session(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    // Không tự tạo session cho ID lạ nữa — trả lỗi rõ ràng
    match state.image_service.get_session(&id).await {
        Some(session) => Json(ApiResponse::success(
            serde_json::to_value(session).unwrap_or_default(),
        )),
        None => Json(ApiResponse::error("Session không tồn tại")),
    }
}

async fn delete_workflow_session(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<bool>> {
    let deleted = state.image_service.delete_session(&id).await;
    if deleted {
        Json(ApiResponse::success(true))
    } else {
        Json(ApiResponse::error("Session không tồn tại"))
    }
}

async fn set_workflow_save_dir(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let save_dir = body["save_dir"].as_str().unwrap_or("").to_string();
    let updated = state
        .image_service
        .update_session(&id, |s| {
            if !save_dir.is_empty() {
                s.cropped_dir = save_dir.clone();
            }
        })
        .await;
    match updated {
        Some(s) => Json(ApiResponse::success(
            serde_json::to_value(s).unwrap_or_default(),
        )),
        None => Json(ApiResponse::error("Session không tồn tại")),
    }
}

async fn link_workflow_project(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let save_dir = body["save_dir"].as_str().map(|s| s.to_string());
    let updated = state
        .image_service
        .update_session(&id, |s| {
            if let Some(dir) = save_dir {
                if !dir.is_empty() {
                    s.cropped_dir = dir;
                }
            }
        })
        .await;
    match updated {
        Some(s) => Json(ApiResponse::success(
            serde_json::to_value(s).unwrap_or_default(),
        )),
        None => Json(ApiResponse::error("Session không tồn tại")),
    }
}

async fn save_workflow_draft(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let cuts: Vec<f64> = body["cuts"]
        .as_array()
        .map(|arr| arr.iter().filter_map(|v| v.as_f64()).collect())
        .unwrap_or_default();
    let excluded: Vec<usize> = body["excluded_sections"]
        .as_array()
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_u64().map(|n| n as usize))
                .collect()
        })
        .unwrap_or_default();
    let blur_areas: Vec<Value> = body["blur_areas"].as_array().cloned().unwrap_or_default();
    let step = body["step"].as_str().unwrap_or("crop").to_string();
    let save_dir = body["save_dir"].as_str().map(|s| s.to_string());
    let project_name = body["project_name"].as_str().map(|s| s.to_string());
    let project_path = body["project_path"].as_str().map(|s| s.to_string());

    let updated = state
        .image_service
        .update_session(&id, |s| {
            s.crop_draft = Some(DownloadCropDraft {
                cuts,
                excluded_sections: excluded,
                manual_kept_ranges: body["manual_kept_ranges"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter(|r| match (r["start"].as_f64(), r["end"].as_f64()) {
                        (Some(start), Some(end)) => {
                            start >= 0.0 && end > start && end <= s.stitched_height as f64
                        }
                        _ => false,
                    })
                    .cloned()
                    .collect(),
                blur_areas,
                blur_radius: body["blur_radius"].as_f64().unwrap_or(0.0),
                preview_zoom: body["preview_zoom"].as_f64().unwrap_or(0.20),
                step,
                finalize_mode: body["finalize_mode"].as_str().map(|v| v.to_string()),
                save_dir,
                project_name,
                project_path,
                last_edited_y: body["last_edited_y"].as_f64(),
                scroll_top: body["scroll_top"].as_f64(),
                updated_at: Some(chrono_like_now()),
            });
        })
        .await;

    match updated {
        Some(s) => Json(ApiResponse::success(
            serde_json::to_value(s).unwrap_or_default(),
        )),
        None => Json(ApiResponse::error("Session không tồn tại")),
    }
}

fn chrono_like_now() -> String {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    format!("{}", now)
}

async fn suggest_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    let session = state.image_service.get_or_create_session(&id, None).await;
    let mut files = session.downloaded_files.clone();
    let mut real_stitched_height = 0u32;
    for f in &mut files {
        if let Some((w, h)) =
            crate::image_workflow::probe_image_dimensions(std::path::Path::new(&f.path))
        {
            f.width = w;
            f.height = h;
        }
        real_stitched_height += f.height;
    }
    let stitched_height = if real_stitched_height > 0 {
        real_stitched_height
    } else {
        session.stitched_height
    };
    let hub = state.event_hub.clone();
    let sid = id.clone();

    println!(
        "[MK STUDIO CROP] ✨ Bắt đầu gợi ý Heuristic cho session '{}' ({} files, height={}px)",
        id,
        files.len(),
        stitched_height
    );

    let cancel_flag = state.image_service.reset_cancel_flag(&id).await;

    // Decode toàn bộ ảnh nặng — chạy ngoài async runtime để không đơ SSE/request khác
    let compute_result = tokio::task::spawn_blocking(move || {
        let progress = move |current: usize, total: usize| {
            hub.emit(
                "crop:suggest_progress",
                serde_json::json!({
                    "session_id": sid,
                    "current": current,
                    "total": total,
                    "message": format!("Đang phân tích ảnh {}/{}...", current, total),
                }),
            );
        };
        ImageWorkflowService::compute_heuristic_cuts_with_options(
            &files,
            stitched_height,
            Some(&progress),
            Some(&cancel_flag),
        )
    })
    .await;

    let (cuts, confidences, reasons, excluded_ranges) = match compute_result {
        Ok(Ok(result)) => result,
        Ok(Err(e)) => {
            return Json(ApiResponse::error(&format!("{}", e)));
        }
        Err(e) => {
            return Json(ApiResponse::error(&format!(
                "Phân tích heuristic thất bại: {}",
                e
            )));
        }
    };

    let sec_count = cuts.len() + 1;
    let excluded_sections =
        compute_excluded_sections(&cuts, &excluded_ranges, session.stitched_height);
    let result = serde_json::json!({
        "session_id": id,
        "cuts": cuts,
        "excluded_sections": excluded_sections,
        "excluded_ranges": excluded_ranges,
        "confidence_scores": confidences,
        "reasons": reasons,
        "unsure_indices": [],
        "source": "heuristic",
        "notes": "Phân tích theo ranh giới và chiều cao khung tranh",
        "stitched_height": session.stitched_height,
        "meta": {
            "min_section_px": 600,
            "max_section_px": 1200,
            "section_count": sec_count,
            "tier": "balanced"
        }
    });

    state
        .event_hub
        .emit("crop:heuristic_suggested", result.clone());

    Json(ApiResponse::success(result))
}

fn compute_excluded_sections(
    cuts: &[f64],
    excluded_ranges: &[Value],
    stitched_height: u32,
) -> Vec<usize> {
    let mut ranges = Vec::new();
    for v in excluded_ranges {
        let start = v["start"].as_u64().unwrap_or(0) as usize;
        let end = v["end"].as_u64().unwrap_or(0) as usize;
        if end > start {
            ranges.push((start, end));
        }
    }

    if ranges.is_empty() {
        return Vec::new();
    }

    let mut points = vec![0.0f64];
    points.extend_from_slice(cuts);
    points.push(stitched_height as f64);

    let mut excluded_sections = Vec::new();

    for i in 0..points.len() - 1 {
        let sec_start = points[i];
        let sec_end = points[i + 1];
        let sec_h = sec_end - sec_start;

        if sec_h <= 1.0 {
            continue;
        }

        for &(r_start, r_end) in &ranges {
            let r_start_f = r_start as f64;
            let r_end_f = r_end as f64;

            let overlap_start = sec_start.max(r_start_f);
            let overlap_end = sec_end.min(r_end_f);
            let overlap_h = (overlap_end - overlap_start).max(0.0);

            if overlap_h >= (sec_h * 0.5) || (sec_start >= r_start_f && sec_end <= r_end_f) {
                excluded_sections.push(i);
                break;
            }
        }
    }

    excluded_sections
}

async fn cancel_workflow_session(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    println!("[MK STUDIO HTTP] 🛑 Hủy/Dừng thao tác cho session '{}'", id);
    use std::io::Write;
    let _ = std::io::stdout().flush();
    // Kích hoạt cờ hủy để dừng sớm các worker Rayon/blocking đang chạy cho session
    state.image_service.trigger_cancel(&id).await;
    let updated = state
        .image_service
        .update_session(&id, |s| {
            s.status = "idle".to_string();
            s.error = Some("Đã hủy bởi người dùng".to_string());
        })
        .await;
    Json(ApiResponse::success(
        serde_json::to_value(updated).unwrap_or_default(),
    ))
}

fn is_fast_vision_model(model: &str) -> bool {
    let lower = model.to_ascii_lowercase();
    lower
        .split(|c: char| !c.is_ascii_alphanumeric())
        .any(|tok| matches!(tok, "flash" | "lite" | "mini" | "haiku" | "nano" | "fast"))
}

fn resolve_watermark_verify_targets(
    ai: &crate::models::AiSettings,
) -> Vec<crate::narration_v2::router::TierTarget> {
    let custom_tiers = !ai.watermark_verify.tiers.is_empty();
    let source_tiers = if custom_tiers {
        &ai.watermark_verify.tiers
    } else {
        &ai.narration_engine_v2.analyst.tiers
    };
    let mut targets = crate::narration_v2::router::resolve_tiers(
        source_tiers,
        &ai.providers,
        &ai.base_url,
        &ai.api_key,
        &ai.models.get_fallback_model(),
    )
    .into_iter()
    .filter(|t| !crate::narration_v2::analyst::is_known_non_vision_target(t))
    .collect::<Vec<_>>();

    // Nếu chưa cấu hình riêng cho watermark: đẩy model Vision nhẹ/nhanh (flash/lite/mini...)
    // lên đầu danh sách để không dùng model nặng (pro/opus) cho tác vụ phân loại credit/story.
    if !custom_tiers && targets.len() > 1 {
        let mut fast = Vec::with_capacity(targets.len());
        let mut heavy = Vec::with_capacity(targets.len());
        for t in targets {
            if is_fast_vision_model(&t.model) {
                fast.push(t);
            } else {
                heavy.push(t);
            }
        }
        fast.extend(heavy);
        targets = fast;
    }
    targets
}

fn build_ai_verify_config(
    state: &Arc<HttpState>,
    ai_verify: bool,
) -> Option<crate::watermark_service::AiVerifyConfig> {
    if !ai_verify {
        return None;
    }
    let settings = state.settings_manager.get_settings();
    let ai = &settings.ai;
    let targets = resolve_watermark_verify_targets(ai);
    if targets.is_empty() {
        log::warn!("[Watermark] ai_verify bật nhưng không có tier vision hợp lệ; dùng heuristic.");
        return None;
    }
    println!(
        "[MK STUDIO WATERMARK] 🤖 AI xác nhận vùng xoá qua {} tier (primary: {})",
        targets.len(),
        targets[0].model
    );
    Some(crate::watermark_service::AiVerifyConfig {
        targets,
        timeout_secs: ai.narration_engine_v2.analyst_timeout_secs.max(60),
    })
}

/// Quét vùng watermark nhưng KHÔNG sửa ảnh; trả box để preview + duyệt.
async fn detect_watermarks_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    body: Option<Json<Value>>,
) -> Json<ApiResponse<Value>> {
    let ai_verify = body
        .as_ref()
        .and_then(|b| b.get("ai_verify"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let force = body
        .as_ref()
        .and_then(|b| b.get("force"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let keep_old = body
        .as_ref()
        .and_then(|b| b.get("keep_old"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let Some(session) = state.image_service.get_session(&id).await else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };
    let files = session.downloaded_files.clone();
    if files.is_empty() {
        return Json(ApiResponse::error(
            "Phiên chưa có file ảnh nào để quét watermark.",
        ));
    }

    // Quét tiếp: bỏ qua các file đã OCR xong ở lần trước. Thư mục 15-20k ảnh chạy
    // nhiều giờ, nên tiến độ phải được lưu từng đợt — đóng app giữa chừng không
    // được phép quét lại từ đầu.
    // Quét thường: quét tiếp vào danh sách chính. Quét FORCE: dùng vùng đệm riêng
    // (rescan_*) — box/skipped đã duyệt không bị đụng cho tới khi quét xong toàn bộ.
    let base_scanned: &[String] = if force {
        &session.watermark_rescan_files
    } else {
        &session.watermark_scanned_files
    };
    let scanned_set: std::collections::HashSet<String> = base_scanned.iter().cloned().collect();
    let mut pending: Vec<crate::image_workflow::DownloadCropFile> = files
        .iter()
        .filter(|f| !scanned_set.contains(&f.path))
        .cloned()
        .collect();
    let mut marks: Vec<crate::image_workflow::WatermarkBoxMark> = if force {
        session.watermark_rescan_boxes.clone()
    } else {
        session.watermark_boxes.clone()
    };
    let mut scanned_files: Vec<String> = base_scanned.to_vec();
    // Phiên cũ (trước khi có danh sách quét dở): box chỉ được lưu khi quét XONG toàn bộ,
    // nên có box mà chưa có danh sách = đã quét đủ. Không quét lại 15-20k ảnh.
    if !force && scanned_files.is_empty() && !session.watermark_boxes.is_empty() {
        scanned_files = files.iter().map(|f| f.path.clone()).collect();
        pending.clear();
    }

    if pending.is_empty() {
        let Some(committed) = commit_watermark_scan(
            &state.image_service, &session, marks, scanned_files, force, true, keep_old,
        ).await else {
            return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
        };
        let mut response = watermark_review_response(&committed);
        response["is_cached"] = Value::Bool(true);
        return Json(ApiResponse::success(response));
    }

    println!(
        "[MK STUDIO WATERMARK] 🔍 Quét vùng logo/text (không xoá) trên {} file (còn {} chưa quét), session '{}'",
        files.len(),
        pending.len(),
        id
    );

    let ai = build_ai_verify_config(&state, ai_verify);
    let service = crate::watermark_service::WatermarkService::new();
    let total = files.len();
    let mut done = total - pending.len();
    let cancel_flag = state.image_service.reset_cancel_flag(&id).await;

    // Mỗi đợt 64 ảnh: khớp 1 lần chạy OCR worker (không spawn nhiều lần) và cập nhật % UI liên tục,
    // đồng thời lưu tiến độ từng đợt để gián đoạn vẫn giữ nguyên phần đã quét.
    const DETECT_BATCH: usize = 64;
    let mut start = 0usize;
    let mut committed = session.clone();
    while start < pending.len() {
        if cancel_flag.load(std::sync::atomic::Ordering::Relaxed) {
            let Some(saved) = commit_watermark_scan(
                &state.image_service, &session, marks, scanned_files, force, false, keep_old,
            ).await else {
                return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
            };
            return Json(ApiResponse {
                ok: false,
                data: Some(watermark_review_response(&saved)),
                error: Some(format!(
                    "Đã hủy quét ở ảnh {}/{} (đã lưu tiến độ).",
                    done, total
                )),
            });
        }
        let end = (start + DETECT_BATCH).min(pending.len());
        let chunk: Vec<_> = pending[start..end].to_vec();
        match service
            .detect_ad_boxes_with_cancel(&chunk, None, ai.as_ref(), Some(cancel_flag.clone()))
            .await
        {
            Ok(results) => {
                for (path, items) in &results {
                    let file = path.to_string_lossy().into_owned();
                    for item in items {
                        marks.push(crate::image_workflow::WatermarkBoxMark {
                            file: file.clone(),
                            box_2d: item.box_2d,
                            mask_boxes: item.masks.clone(),
                            polygon: item.polygon.clone(),
                            skipped: false,
                        });
                    }
                }
                scanned_files.extend(chunk.iter().map(|f| f.path.clone()));
                start = end;
                done += chunk.len();
                let finished = start >= pending.len();
                let Some(saved) = commit_watermark_scan(
                    &state.image_service, &session, marks.clone(), scanned_files.clone(),
                    force, finished, keep_old,
                ).await else {
                    return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
                };
                committed = saved;
                let percent = ((done as f32 / total as f32) * 100.0).round() as u32;
                state.event_hub.emit(
                    "crop:watermark_progress",
                    serde_json::json!({
                        "completed": done,
                        "total": total,
                        "percent": percent,
                        "is_source_cleaning": true,
                        "message": format!("Đang quét vùng logo: {}/{} ảnh ({}%)", done, total, percent),
                    }),
                );
            }
            Err(e) => {
                // Giữ nguyên phần đã quét; lần sau bấm quét sẽ chạy tiếp từ đây.
                let Some(saved) = commit_watermark_scan(
                    &state.image_service, &session, marks, scanned_files, force, false, keep_old,
                ).await else {
                    return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
                };
                log::warn!("[Watermark] Lỗi quét vùng logo: {}", e);
                return Json(ApiResponse {
                    ok: false,
                    data: Some(watermark_review_response(&saved)),
                    error: Some(format!(
                        "Quét vùng logo thất bại ở ảnh {}/{} (đã lưu tiến độ): {}",
                        done, total, e
                    )),
                });
            }
        }
    }

    let count = committed.watermark_boxes.len();
    println!("[MK STUDIO WATERMARK] 🔍 Phát hiện {count} vùng chờ duyệt.");
    Json(ApiResponse::success(watermark_review_response(&committed)))
}

/// Lưu danh sách box người dùng đã duyệt (kèm cờ skipped khi bấm X).
async fn set_watermark_boxes_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let marks = if let Some(review) = body.get("review") {
        Value::Array(vec![review.clone()])
    } else {
        body.get("boxes").cloned().unwrap_or(Value::Array(Vec::new()))
    };
    let parsed: Vec<WatermarkBoxMark> = match serde_json::from_value(marks) {
        Ok(v) => v,
        Err(e) => {
            return Json(ApiResponse::error(&format!(
                "Danh sách box không hợp lệ: {e}"
            )))
        }
    };
    let Some(session) = state.image_service.get_session(&id).await else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };
    if body.get("input_revision").and_then(Value::as_str)
        .is_some_and(|revision| revision != session.input_revision)
    {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    }
    let Some(committed) = state.image_service.update_session_if_inputs_match(&session, |s| {
        apply_watermark_reviews(s, &parsed);
    }).await else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };
    Json(ApiResponse::success(watermark_review_response(&committed)))
}

/// Inpaint các box chưa bị bỏ qua lên ảnh nguồn — gọi trước khi lưu/xuất.
async fn apply_watermarks_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    body: Option<Json<Value>>,
) -> Json<ApiResponse<Value>> {
    let Some(session) = state.image_service.get_session(&id).await else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };
    let files = session.downloaded_files.clone();
    if files.is_empty() {
        return Json(ApiResponse::error("Phiên chưa có file ảnh nào."));
    }
    if body.as_ref().and_then(|b| b.get("input_revision")).and_then(Value::as_str)
        .is_some_and(|revision| revision != session.input_revision)
    {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    }
    // Frontend có thể gửi danh sách đã lọc (bỏ vùng nằm trong khúc loại).
    let override_marks: Option<Vec<crate::image_workflow::WatermarkBoxMark>> =
        match body.as_ref().and_then(|b| b.get("boxes")) {
            None | Some(Value::Null) => None,
            Some(value) => match serde_json::from_value(value.clone()) {
                Ok(marks) => Some(marks),
                Err(e) => {
                    return Json(ApiResponse::error(&format!(
                        "Danh sách box không hợp lệ: {e}"
                    )))
                }
            },
        };
    let marks = override_marks.unwrap_or_else(|| session.watermark_boxes.clone());
    if !watermark_marks_match_inputs(&files, &marks) {
        return Json(ApiResponse::error("Vùng watermark không thuộc bộ ảnh hiện tại. Hãy nạp lại phiên."));
    }
    let mut grouped: std::collections::HashMap<String, Vec<[u32; 4]>> =
        std::collections::HashMap::new();
    for mark in marks.iter().filter(|m| !m.skipped) {
        let entry = grouped.entry(mark.file.clone()).or_default();
        if mark.mask_boxes.is_empty() {
            entry.push(mark.box_2d);
        } else {
            entry.extend(mark.mask_boxes.iter().copied());
        }
    }
    let results: Vec<(std::path::PathBuf, Vec<[u32; 4]>)> = grouped
        .into_iter()
        .map(|(file, boxes)| (std::path::PathBuf::from(file), boxes))
        .collect();
    if results.is_empty() {
        // Không còn vùng nào cần xoá (đã quét xong và người dùng bỏ qua hết / không có
        // watermark). Ghi cache để lần mở sau KHÔNG quét lại toàn bộ thư mục.
        // Chỉ coi là "đã xử lý xong bộ ảnh" khi lần quét đã đi hết danh sách file.
        // Quét dở (mới một phần) mà ghi cache sẽ khiến các ảnh còn lại không bao giờ
        // được quét lại.
        let scan_complete = session.watermarks_scanned
            || session.watermark_scanned_files.len() >= files.len()
            || (session.watermark_scanned_files.is_empty()
                && !session.watermark_boxes.is_empty());
        let mut manifest_saved = false;
        let updated = state
            .image_service
            .update_session_if_inputs_match(&session, |s| {
                if scan_complete {
                    let source_dir = std::path::Path::new(&files[0].path)
                        .parent()
                        .unwrap_or_else(|| std::path::Path::new("."));
                    manifest_saved = write_watermark_manifest(source_dir, &files).is_ok();
                    s.watermarks_scanned = true;
                }
                if manifest_saved {
                    s.watermarks_cleaned = true;
                }
                s.watermark_boxes.clear();
            })
            .await;
        let Some(updated) = updated else {
            return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
        };
        state.event_hub.emit(
            "crop:watermarks_cleaned",
            serde_json::json!({
                "session_id": id,
                "cleaned_files_count": 0,
                "cleaned_boxes_count": 0,
                "watermarks_scanned": updated.watermarks_scanned,
                "watermarks_cleaned": updated.watermarks_cleaned,
            }),
        );
        return Json(ApiResponse::success(serde_json::json!({
            "session_id": id,
            "cleaned_boxes_count": 0,
            "is_cached": manifest_saved,
        })));
    }
    println!(
        "[MK STUDIO WATERMARK] 🧹 Xoá {} vùng đã duyệt trên {} ảnh nguồn (session '{}')",
        results.iter().map(|(_, b)| b.len()).sum::<usize>(),
        results.len(),
        id
    );
    match crate::watermark_service::WatermarkService::apply_ad_boxes(
        &results,
        Some(&state.event_hub),
    )
    .await
    {
        Ok(count) => {
            let source_dir = std::path::Path::new(&files[0].path)
                .parent()
                .unwrap_or_else(|| std::path::Path::new("."))
                .to_path_buf();
            let scan_complete = session.watermarks_scanned
                || session.watermark_scanned_files.len() >= files.len()
                || (session.watermark_scanned_files.is_empty()
                    && !session.watermark_boxes.is_empty());
            let scanned_all: Vec<String> = files.iter().map(|f| f.path.clone()).collect();
            let updated = state
                .image_service
                .update_session_if_inputs_match(&session, |s| {
                    s.watermarks_cleaned = scan_complete
                        && write_watermark_manifest(&source_dir, &files).is_ok();
                    if scan_complete {
                        s.watermarks_scanned = true;
                        s.watermark_scanned_files = scanned_all;
                    }
                    s.watermark_boxes.clear();
                })
                .await;
            let Some(updated) = updated else {
                return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
            };
            let watermarks_scanned = updated.watermarks_scanned;
            let watermarks_cleaned = updated.watermarks_cleaned;
            state.event_hub.emit(
                "crop:watermarks_cleaned",
                serde_json::json!({
                    "session_id": id,
                    "cleaned_files_count": files.len(),
                    "cleaned_boxes_count": count,
                    "watermarks_scanned": watermarks_scanned,
                    "watermarks_cleaned": watermarks_cleaned,
                }),
            );
            Json(ApiResponse::success(serde_json::json!({
                "session_id": id,
                "cleaned_boxes_count": count,
                "watermarks_scanned": watermarks_scanned,
                "watermarks_cleaned": watermarks_cleaned,
            })))
        }
        Err(e) => {
            log::warn!("[Watermark] Lỗi xoá vùng đã duyệt: {}", e);
            Json(ApiResponse::error(&format!(
                "Xoá watermark thất bại: {}",
                e
            )))
        }
    }
}

async fn clean_watermarks_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    body: Option<Json<Value>>,
) -> Json<ApiResponse<Value>> {
    let force = body
        .as_ref()
        .and_then(|b| b.get("force"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let ai_verify = body
        .as_ref()
        .and_then(|b| b.get("ai_verify"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    let session = state.image_service.get_or_create_session(&id, None).await;
    let files = session.downloaded_files.clone();

    if files.is_empty() {
        return Json(ApiResponse::error(
            "Phiên chưa có file ảnh nào để xóa watermark.",
        ));
    }

    let source_dir = std::path::Path::new(&files[0].path)
        .parent()
        .unwrap_or_else(|| std::path::Path::new("."));
    let manifest_cached = watermark_manifest_is_cached(source_dir, &files);
    if force || !manifest_cached {
        // Cache hỏng, cũ hoặc force được yêu cầu: bỏ marker và session flag.
        let _ = std::fs::remove_file(source_dir.join(WATERMARK_MARKER));
        let _ = state
            .image_service
            .update_session(&id, |s| {
                s.watermarks_cleaned = false;
            })
            .await;
    } else if session.watermarks_cleaned || manifest_cached {
        println!("[MK STUDIO WATERMARK] ⚡ Session '{}' đã quét bộ ảnh hiện tại (cached). Bỏ qua quét lại.", id);
        return Json(ApiResponse::success(serde_json::json!({
            "session_id": id,
            "cleaned_files_count": files.len(),
            "status": "watermarks_cleaned",
            "is_cached": true
        })));
    }

    println!("[MK STUDIO WATERMARK] 🧹 Bắt đầu chạy ngầm xóa logo (100% offline) trên {} file ảnh gốc của session '{}' (force={})", files.len(), id, force);
    let wm_service = crate::watermark_service::WatermarkService::new();

    let ai_verify_cfg = build_ai_verify_config(&state, ai_verify);

    match wm_service
        .process_and_clean_files(&files, Some(&state.event_hub), ai_verify_cfg.as_ref())
        .await
    {
        Ok(cleaned_boxes_count) => {
            println!("[MK STUDIO WATERMARK] ✅ Đã hoàn tất xóa watermark: phát hiện và xử lý {} vùng chữ/logo!", cleaned_boxes_count);
            let manifest_saved = write_watermark_manifest(source_dir, &files).is_ok();
            // Chỉ báo đã sạch/cache khi toàn bộ lô xử lý xong và fingerprint ghi được.
            let scanned_all: Vec<String> = files.iter().map(|f| f.path.clone()).collect();
            let _ = state
                .image_service
                .update_session(&id, move |s| {
                    s.watermarks_cleaned = manifest_saved;
                    s.watermarks_scanned = true;
                    s.watermark_scanned_files = scanned_all;
                    s.watermark_boxes.clear();
                    s.watermark_rescan_boxes.clear();
                    s.watermark_rescan_files.clear();
                    s.updated_at = std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .unwrap_or_default()
                        .as_secs();
                })
                .await;
            if !manifest_saved {
                log::warn!("[Watermark] Không ghi được manifest cache; phiên sẽ quét lại lần sau.");
            }

            // Báo cho frontend qua event hub để reload lại session data
            state.event_hub.emit(
                "crop:watermarks_cleaned",
                serde_json::json!({
                    "session_id": id,
                    "cleaned_files_count": files.len(),
                    "cleaned_boxes_count": cleaned_boxes_count,
                    "watermarks_scanned": true,
                    "watermarks_cleaned": manifest_saved,
                }),
            );

            Json(ApiResponse::success(serde_json::json!({
                "session_id": id,
                "cleaned_files_count": files.len(),
                "cleaned_boxes_count": cleaned_boxes_count,
                "status": "watermarks_cleaned"
            })))
        }
        Err(e) => {
            log::warn!("[Watermark] Lỗi quét xóa logo ngầm: {}", e);
            Json(ApiResponse::error(&format!(
                "Xóa watermark thất bại: {}",
                e
            )))
        }
    }
}

async fn save_workflow_crop(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let cuts: Vec<f64> = body["cuts"]
        .as_array()
        .map(|arr| arr.iter().filter_map(|v| v.as_f64()).collect())
        .unwrap_or_default();
    let excluded: Vec<usize> = body["excluded_sections"]
        .as_array()
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_u64().map(|n| n as usize))
                .collect()
        })
        .unwrap_or_default();

    let remove_watermarks = body["remove_watermarks"]
        .as_bool()
        .or_else(|| body["auto_remove_watermarks"].as_bool())
        .unwrap_or(false);

    println!("[MK STUDIO CROP] ✂️ Bắt đầu Cắt & Lưu cho session '{}' ({} nhát cắt, {} khúc loại, remove_watermarks={})", id, cuts.len(), excluded.len(), remove_watermarks);

    // Chống race: chặn 2 request crop/finalize chạy đè frame của nhau
    let (session, prev_status) = match state
        .image_service
        .begin_exclusive_operation(&id, "cropping")
        .await
    {
        Ok((s, prev)) => (s, prev),
        Err(msg) => return Json(ApiResponse::error(&msg)),
    };

    let settings = state.settings_manager.get_settings();
    let ffmpeg_bin = settings.system.hardware.ffmpeg_bin.clone();

    // Ưu tiên save_dir từ request/session nếu người dùng đã chọn thư mục đích (vd: G:\My Drive\...)
    let out_dir = body["save_dir"]
        .as_str()
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .map(std::path::PathBuf::from)
        .or_else(|| {
            session
                .crop_draft
                .as_ref()
                .and_then(|d| d.save_dir.as_ref())
                .map(|s| s.trim())
                .filter(|s| !s.is_empty())
                .map(std::path::PathBuf::from)
        })
        .unwrap_or_else(|| std::path::PathBuf::from(&session.cropped_dir).join(&id));

    println!(
        "[MK STUDIO CROP] 📁 Thư mục lưu xuất: {}",
        out_dir.display()
    );
    use std::io::Write;
    let _ = std::io::stdout().flush();

    let files = session.downloaded_files.clone();

    let estimated_total_frames =
        ImageWorkflowService::estimate_cropped_frame_count(&files, &cuts, &excluded);
    let (tx, mut rx) = tokio::sync::mpsc::channel::<(usize, std::path::PathBuf)>(32);

    let wm_service_opt = if remove_watermarks {
        println!("[MK STUDIO WATERMARK] 🖼️ Tự động xóa logo được BẬT -> Khởi chạy pipeline xóa offline 100%");
        let _ = std::io::stdout().flush();
        Some(Arc::new(crate::watermark_service::WatermarkService::new()))
    } else {
        println!(
            "[MK STUDIO WATERMARK] ℹ️ Xóa logo TẮT (remove_watermarks=false). Không quét xóa logo."
        );
        let _ = std::io::stdout().flush();
        None
    };

    let event_hub = state.event_hub.clone();
    let wm_errors: Arc<std::sync::Mutex<Vec<String>>> =
        Arc::new(std::sync::Mutex::new(Vec::new()));

    // Pipeline xóa logo AI: Nhận từng frame vừa cắt xong, gom batch 4 ảnh gọi AI Vision quét
    // Chạy song song gối đầu (concurrency=2) để không bị nghẽn chờ từng request
    let wm_pipeline_task = {
        let wm_errors = Arc::clone(&wm_errors);
        tokio::spawn(async move {
        if let Some(wm_service) = wm_service_opt {
            let completed_counter = Arc::new(std::sync::atomic::AtomicUsize::new(0));
            let mut batch_buffer: Vec<(usize, std::path::PathBuf)> = Vec::with_capacity(8);
            let mut active_tasks = tokio::task::JoinSet::new();

            while let Some((idx, frame_path)) = rx.recv().await {
                batch_buffer.push((idx, frame_path));
                if batch_buffer.len() == 8 {
                    let chunk = std::mem::take(&mut batch_buffer);
                    let svc = wm_service.clone();
                    let counter = Arc::clone(&completed_counter);
                    let hub = event_hub.clone();
                    let errors = Arc::clone(&wm_errors);

                    // Nếu đang có 2 batch chạy song song, đợi 1 batch xong trước khi dispatch tiếp
                    while active_tasks.len() >= 4 {
                        let _ = active_tasks.join_next().await;
                    }

                    active_tasks.spawn(async move {
                        if let Err(error) = svc
                            .process_single_batch(
                                &chunk,
                                estimated_total_frames,
                                &counter,
                                Some(&hub),
                            )
                            .await
                        {
                            if let Ok(mut list) = errors.lock() {
                                list.push(error.to_string());
                            }
                        }
                    });
                }
            }

            if !batch_buffer.is_empty() {
                let chunk = batch_buffer;
                let svc = wm_service.clone();
                let counter = Arc::clone(&completed_counter);
                let hub = event_hub.clone();
                let errors = Arc::clone(&wm_errors);
                active_tasks.spawn(async move {
                    if let Err(error) = svc
                        .process_single_batch(&chunk, estimated_total_frames, &counter, Some(&hub))
                        .await
                    {
                        if let Ok(mut list) = errors.lock() {
                            list.push(error.to_string());
                        }
                    }
                });
            }

            // Chờ toàn bộ các tác vụ gối đầu hoàn tất
            while let Some(_) = active_tasks.join_next().await {}
        }
        })
    };

    // ffmpeg batch + stitching — đẩy sang blocking thread pool, báo callback từng frame vừa lưu xong
    let hub_slice = state.event_hub.clone();
    let sid_slice = id.clone();
    let total_slice = estimated_total_frames;
    let cancel_flag = state.image_service.reset_cancel_flag(&id).await;
    let crop_result = tokio::task::spawn_blocking(move || {
        let last_emitted_pct = std::sync::atomic::AtomicU32::new(0);
        let last_emitted_idx = std::sync::atomic::AtomicUsize::new(0);
        let cb = move |idx: usize, path: &std::path::Path| {
            let _ = tx.blocking_send((idx, path.to_path_buf()));
            let current = idx + 1;
            let pct = if total_slice > 0 {
                ((current as f32 / total_slice as f32) * 100.0).round().min(100.0) as u32
            } else {
                0
            };
            let last_pct = last_emitted_pct.load(std::sync::atomic::Ordering::Relaxed);
            let last_idx = last_emitted_idx.load(std::sync::atomic::Ordering::Relaxed);
            // Throttle: chỉ phát event khi đổi % hoặc cách nhau tối thiểu 25 frame hoặc frame đầu/cuối
            if current == 1 || current == total_slice || pct != last_pct || current.saturating_sub(last_idx) >= 25 {
                last_emitted_pct.store(pct, std::sync::atomic::Ordering::Relaxed);
                last_emitted_idx.store(current, std::sync::atomic::Ordering::Relaxed);
                hub_slice.emit(
                    "crop:slice_progress",
                    serde_json::json!({
                        "session_id": sid_slice,
                        "current": current,
                        "total": total_slice,
                        "percent": pct,
                        "message": format!("Đang trích xuất khung ảnh: {}/{} ({}%)", current, total_slice, pct),
                    }),
                );
            }
        };
        ImageWorkflowService::execute_crop_slices_with_options(&ffmpeg_bin, &files, &cuts, &excluded, &out_dir, Some(&cb), Some(&cancel_flag))
    })
    .await;

    // Đợi pipeline xóa logo xử lý nốt các batch còn lại
    let _ = wm_pipeline_task.await;
    let wm_error = wm_errors
        .lock()
        .ok()
        .and_then(|list| list.first().cloned());

    match crop_result {
        Ok(Ok(frames)) => {
            let cropped_files: Vec<DownloadCropFile> = frames
                .iter()
                .enumerate()
                .map(|(i, f)| {
                    let p_str = f.path.to_string_lossy().to_string();
                    let filename = f
                        .path
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .to_string();
                    DownloadCropFile {
                        index: i,
                        name: filename,
                        path: p_str.clone(),
                        asset_url: format!("/assets/{}", urlencoding::encode(&p_str)),
                        width: f.width,
                        height: f.height,
                    }
                })
                .collect();

            let count = cropped_files.len();
            let updated = state
                .image_service
                .update_session(&id, |s| {
                    s.cropped_files = cropped_files;
                    s.cropped_count = count;
                    s.status = "cropped".to_string();
                    s.error = wm_error.clone();
                })
                .await;

            if let Some(error) = wm_error {
                log::warn!("[Watermark] Xóa logo tự động sau khi cắt thất bại: {error}");
                return Json(ApiResponse::error(&format!(
                    "Đã cắt ảnh nhưng xóa logo tự động thất bại: {error}"
                )));
            }

            Json(ApiResponse::success(
                serde_json::to_value(updated.unwrap_or(session)).unwrap_or_default(),
            ))
        }
        Ok(Err(e)) => {
            // Trả trạng thái trước đó để phiên không kẹt "cropping" vĩnh viễn, kèm thông tin lỗi
            state
                .image_service
                .update_session(&id, |s| {
                    s.status = prev_status;
                    s.error = Some(e.to_string());
                })
                .await;
            Json(ApiResponse::error(&format!("Cắt ảnh thất bại: {}", e)))
        }
        Err(e) => {
            state
                .image_service
                .update_session(&id, |s| {
                    s.status = prev_status;
                    s.error = Some(format!("Lỗi hệ thống: {}", e));
                })
                .await;
            Json(ApiResponse::error(&format!("Cắt ảnh thất bại: {}", e)))
        }
    }
}

async fn finalize_workflow(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let target_mode = body["target_mode"].as_str().unwrap_or("save_only");
    let keep_session = body["keep_session"].as_bool().unwrap_or(false);
    let save_dir_opt = body["save_dir"]
        .as_str()
        .map(|s| s.trim())
        .filter(|s| !s.is_empty());
    let project_path_opt = body["project_path"]
        .as_str()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());

    // Chống race như crop/save
    let (session, prev_status) = match state
        .image_service
        .begin_exclusive_operation(&id, "finalizing")
        .await
    {
        Ok((s, prev)) => (s, prev),
        Err(msg) => return Json(ApiResponse::error(&msg)),
    };

    let target_dir = save_dir_opt
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from(&session.cropped_dir).join(&id));

    // Mode "Lưu ảnh thô": copy ảnh GỐC đã tải (không cắt) ra thư mục đích.
    // Trước đây rơi vào nhánh re-crop → xuất 1 file crop toàn ảnh thay vì ảnh gốc.
    if target_mode == "save_downloads_only" {
        if session.downloaded_files.is_empty() {
            state
                .image_service
                .update_session(&id, |s| {
                    s.status = prev_status;
                    s.error = Some("Phiên chưa có ảnh đã tải.".to_string());
                })
                .await;
            return Json(ApiResponse::error("Phiên chưa có ảnh đã tải để lưu."));
        }
        let raw_paths: Vec<String> = session
            .downloaded_files
            .iter()
            .map(|f| f.path.clone())
            .collect();
        let dest_dir = target_dir.clone();
        let copy_result = tokio::task::spawn_blocking(move || -> Result<usize, String> {
            std::fs::create_dir_all(&dest_dir)
                .map_err(|e| format!("Không tạo được thư mục đích: {}", e))?;
            let mut copied = 0usize;
            for src in &raw_paths {
                let src_path = std::path::Path::new(src);
                let Some(name) = src_path.file_name() else {
                    continue;
                };
                let dst_path = dest_dir.join(name);
                if src_path != dst_path {
                    std::fs::copy(src_path, &dst_path)
                        .map_err(|e| format!("Không copy được {}: {}", src, e))?;
                    let _ = std::fs::remove_file(src_path);
                }
                copied += 1;
            }
            Ok(copied)
        })
        .await;
        match copy_result {
            Ok(Ok(count)) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = "finalized".to_string();
                        s.downloaded_files.clear();
                        s.downloaded_count = 0;
                        s.stitched_height = 0;
                        s.stitched_width = 0;
                        s.error = None;
                    })
                    .await;
                return Json(ApiResponse::success(serde_json::json!({
                    "session_id": id,
                    "status": "finalized",
                    "saved_dir": target_dir.to_string_lossy().to_string(),
                    "cropped_count": count,
                })));
            }
            Ok(Err(e)) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(e.clone());
                    })
                    .await;
                return Json(ApiResponse::error(&e));
            }
            Err(e) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(format!("Lỗi hệ thống: {}", e));
                    })
                    .await;
                return Json(ApiResponse::error(&format!("Lưu ảnh thô thất bại: {}", e)));
            }
        }
    }

    // Cắt nếu chưa có file nào; nếu đã có thì dùng lại và COPY vào thư mục đích
    let cropped_paths: Vec<String> = if session.cropped_files.is_empty() {
        let cuts = session
            .crop_draft
            .as_ref()
            .map(|d| d.cuts.clone())
            .unwrap_or_default();
        let excluded = session
            .crop_draft
            .as_ref()
            .map(|d| d.excluded_sections.clone())
            .unwrap_or_default();
        let settings = state.settings_manager.get_settings();
        let ffmpeg_bin = settings.system.hardware.ffmpeg_bin.clone();
        let files = session.downloaded_files.clone();
        let crop_target = target_dir.clone();

        let recrop = tokio::task::spawn_blocking(move || {
            ImageWorkflowService::execute_crop_slices(
                &ffmpeg_bin,
                &files,
                &cuts,
                &excluded,
                &crop_target,
            )
        })
        .await;
        match recrop {
            Ok(Ok(frames)) => frames
                .into_iter()
                .map(|f| f.path.to_string_lossy().to_string())
                .collect(),
            Ok(Err(e)) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(e.to_string());
                    })
                    .await;
                return Json(ApiResponse::error(&format!("Cắt lại ảnh thất bại: {}", e)));
            }
            Err(e) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(format!("Lỗi hệ thống: {}", e));
                    })
                    .await;
                return Json(ApiResponse::error(&format!("Cắt lại ảnh thất bại: {}", e)));
            }
        }
    } else {
        let source_files: Vec<String> = session
            .cropped_files
            .iter()
            .map(|f| f.path.clone())
            .collect();
        let dest_dir = target_dir.clone();
        // Copy thật vào thư mục đích thay vì chỉ báo đường dẫn ảo
        match tokio::task::spawn_blocking(move || -> Result<Vec<String>, String> {
            std::fs::create_dir_all(&dest_dir)
                .map_err(|e| format!("Không tạo được thư mục đích: {}", e))?;
            let mut copied = Vec::with_capacity(source_files.len());
            for src in &source_files {
                let src_path = std::path::Path::new(src);
                let name = src_path
                    .file_name()
                    .ok_or_else(|| format!("Tên file không hợp lệ: {}", src))?;
                let dst_path = dest_dir.join(name);
                if src_path != dst_path {
                    std::fs::copy(src_path, &dst_path)
                        .map_err(|e| format!("Không copy được {}: {}", src, e))?;
                }
                copied.push(dst_path.to_string_lossy().to_string());
            }
            Ok(copied)
        })
        .await
        {
            Ok(Ok(copied)) => copied,
            Ok(Err(e)) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(e.clone());
                    })
                    .await;
                return Json(ApiResponse::error(&e));
            }
            Err(e) => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some(format!("Lỗi hệ thống: {}", e));
                    })
                    .await;
                return Json(ApiResponse::error(&format!("Copy ảnh thất bại: {}", e)));
            }
        }
    };

    // Mở project có sẵn nếu người dùng chọn mode này (trước đây bị bỏ qua project_path)
    if target_mode == "open_existing_project" {
        match project_path_opt {
            Some(pp) => {
                if let Err(e) = state
                    .project_manager
                    .load_project(std::path::Path::new(&pp))
                {
                    state
                        .image_service
                        .update_session(&id, |s| {
                            s.status = prev_status;
                            s.error = Some(e.to_string());
                        })
                        .await;
                    return Json(ApiResponse::error(&format!("Không mở được dự án: {}", e)));
                }
            }
            None => {
                state
                    .image_service
                    .update_session(&id, |s| {
                        s.status = prev_status;
                        s.error = Some("Thiếu project_path".to_string());
                    })
                    .await;
                return Json(ApiResponse::error("Chưa chọn file dự án để mở."));
            }
        }
    }

    // Nếu người dùng chọn import vào dự án
    if (target_mode == "append_current_project" || target_mode == "create_project")
        && !cropped_paths.is_empty()
    {
        if state.project_manager.get_current_project().is_none() {
            let p_name = body["project_name"].as_str().unwrap_or("Truyện mới");
            let _ = state.project_manager.new_project(p_name, None, None);
        }
        let new_scenes: Vec<Scene> = cropped_paths
            .iter()
            .enumerate()
            .map(|(idx, p_str)| Scene {
                id: format!("scene_{}_{}", id, idx),
                image_path: p_str.clone(),
                duration_sec: 3.0,
                zoom_center: [0.5, 0.5],
                base_zoom: 1.0,
                ..Default::default()
            })
            .collect();
        if let Err(e) = state.project_manager.add_scenes(0, new_scenes) {
            log::warn!("Không thêm được danh sách scenes vào project: {}", e);
        }
    }

    state
        .image_service
        .update_session(&id, |s| {
            s.status = "finalized".to_string();
            if target_mode != "save_only" && !keep_session {
                s.downloaded_files.clear();
                s.downloaded_count = 0;
                s.stitched_height = 0;
                s.stitched_width = 0;
            }
            s.error = None;
        })
        .await;

    Json(ApiResponse::success(serde_json::json!({
        "session_id": id,
        "status": "finalized",
        "saved_dir": target_dir.to_string_lossy().to_string(),
        "cropped_count": cropped_paths.len(),
    })))
}
async fn get_workflow_single_series(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    match state.story_db.get_download_series(&id) {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn update_workflow_series_link(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let source_url = body["source_url"].as_str().unwrap_or("").trim().to_string();
    if source_url.is_empty() {
        return Json(ApiResponse::error("Link truyện không được để trống"));
    }
    match state.story_db.update_download_series_link(&id, &source_url) {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn touch_workflow_series(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    let _ = state.story_db.touch_download_series(&id);
    match state.story_db.get_download_series(&id) {
        Ok(s) => Json(ApiResponse::success(s)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn delete_workflow_series(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Value>> {
    let _ = state.story_db.delete_download_series(&id);
    Json(ApiResponse::success(serde_json::json!(true)))
}

async fn list_workflow_series_chapters(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
) -> Json<ApiResponse<Vec<Value>>> {
    match state.story_db.list_download_chapters(&id) {
        Ok(chs) => Json(ApiResponse::success(chs)),
        Err(e) => Json(ApiResponse::error(&e.to_string())),
    }
}

async fn scraper_callback(
    State(state): State<Arc<HttpState>>,
    Json(payload): Json<ScraperCallbackPayload>,
) -> Json<ApiResponse<bool>> {
    let mut tasks = state.scraper_tasks.lock().await;
    if let Some(tx) = tasks.remove(&payload.task_id) {
        let _ = tx.send(payload);
        Json(ApiResponse::success(true))
    } else {
        Json(ApiResponse::error("Task ID không tồn tại hoặc đã hết hạn"))
    }
}

/// Đọc dimension thật của danh sách ảnh (header-only, chạy ngoài async runtime).
async fn probe_dims_many(paths: &[String]) -> Vec<(u32, u32)> {
    let owned = paths.to_vec();
    tokio::task::spawn_blocking(move || {
        owned
            .iter()
            .map(|p| {
                // Ảnh lỗi header/dung lượng lạ chỉ fallback kích thước, KHÔNG phá cả chapter
                crate::image_workflow::probe_image_dimensions_robust(std::path::Path::new(p))
                    .unwrap_or((FALLBACK_IMAGE_WIDTH, FALLBACK_IMAGE_HEIGHT))
            })
            .collect::<Vec<_>>()
    })
    .await
    .unwrap_or_else(|_| vec![(FALLBACK_IMAGE_WIDTH, FALLBACK_IMAGE_HEIGHT); paths.len()])
}

/// Số thứ tự file lớn nhất đã có trong thư mục đích, để đợt tải sau đánh số tiếp
/// thay vì ghi đè 0001.jpg của đợt trước (nguyên nhân "mất chapter" khi tải nhiều lượt).
fn max_existing_numeric_stem(dir: &std::path::Path) -> usize {
    std::fs::read_dir(dir)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|e| {
            let p = e.path();
            if !p.is_file() {
                return None;
            }
            p.file_stem()
                .and_then(|s| s.to_str())
                .and_then(|s| s.parse::<usize>().ok())
        })
        .max()
        .unwrap_or(0)
}

async fn download_workflow_chapter(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let source_url = body["source_url"].as_str().unwrap_or("").trim().to_string();
    let custom_save_dir = body["save_dir"]
        .as_str()
        .map(|s| s.trim())
        .filter(|s| !s.is_empty());
    let download_dir = custom_save_dir
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            dirs::download_dir()
                .map(|p| p.join("MK_Studio"))
                .unwrap_or_else(|| std::path::PathBuf::from("C:\\MK_Studio\\Downloads"))
        });
    let auto_next = body["auto_next"].as_u64().unwrap_or(0) as usize;
    let total_chapters_to_download = auto_next + 1;
    // Cookie happymh / gate fallback tăng số link — trước đây FE gửi nhưng BE bỏ qua
    let cookie_header = body["browser_cookie_header"]
        .as_str()
        .unwrap_or("")
        .trim()
        .to_string();
    let allow_url_increment = body["allow_url_increment"].as_bool().unwrap_or(true);

    // Guard chống chạy đè (giống crop/finalize): chặn 2 lần tải cùng lúc
    let (_claimed, prev_status) = match state
        .image_service
        .begin_exclusive_operation(&id, "downloading")
        .await
    {
        Ok(v) => v,
        Err(msg) => return Json(ApiResponse::error(&msg)),
    };

    let _ = state
        .image_service
        .update_session(&id, |s| {
            s.download_progress = Some(crate::image_workflow::DownloadProgressInfo {
                phase: Some("downloading".to_string()),
                chapter_current: Some(1),
                chapter_total: Some(total_chapters_to_download),
                image_current: Some(0),
                image_total: Some(0),
                message: Some(format!(
                    "Đang kết nối trang chap 1/{}...",
                    total_chapters_to_download
                )),
                percent: Some(5.0),
            });
        })
        .await;

    // Lấy thông tin session hiện có để tiếp tục đánh số và append danh sách file nếu tải tiếp
    let existing_session = state.image_service.get_session(&id).await;
    let is_finalized = existing_session
        .as_ref()
        .map(|s| s.status.as_str() == "finalized")
        .unwrap_or(false);
    let mut downloaded_files = if is_finalized {
        Vec::new()
    } else {
        existing_session
            .as_ref()
            .map(|s| s.downloaded_files.clone())
            .unwrap_or_default()
    };
    let mut stitched_height = if is_finalized {
        0
    } else {
        existing_session
            .as_ref()
            .map(|s| s.stitched_height)
            .unwrap_or(0)
    };
    let mut stitched_width = if is_finalized {
        0
    } else {
        existing_session
            .as_ref()
            .map(|s| s.stitched_width)
            .unwrap_or(0)
    };
    let mut current_url = source_url.to_string();
    let mut downloaded_chapter_count = if is_finalized {
        0
    } else {
        existing_session
            .as_ref()
            .map(|s| s.downloaded_count)
            .unwrap_or(0)
    };
    let mut final_next_url = None;
    let mut last_error_msg: Option<String> = None;

    // Đợt tải mới vào thư mục đã có ảnh: đánh số tiếp sau file lớn nhất, không ghi đè 0001.jpg cũ
    let file_base = if downloaded_files.is_empty() {
        max_existing_numeric_stem(&download_dir)
    } else {
        0
    };
    if file_base > 0 {
        log::info!(
            "[DownloadCrop] Thư mục đã có {} ảnh — đánh số tiếp từ {}",
            file_base,
            file_base + 1
        );
    }

    for ch_idx in 0..total_chapters_to_download {
        if current_url.is_empty() {
            break;
        }

        let cur_ch_num = ch_idx + 1;
        let pct = (cur_ch_num as f64 / total_chapters_to_download as f64) * 85.0 + 5.0;
        let _ = state
            .image_service
            .update_session(&id, |s| {
                s.download_progress = Some(crate::image_workflow::DownloadProgressInfo {
                    phase: Some("downloading".to_string()),
                    chapter_current: Some(cur_ch_num),
                    chapter_total: Some(total_chapters_to_download),
                    image_current: Some(downloaded_files.len()),
                    image_total: None,
                    message: Some(format!(
                        "Đang tải ảnh chap {}/{}...",
                        cur_ch_num, total_chapters_to_download
                    )),
                    percent: Some(pct),
                });
            })
            .await;

        let start_file_idx = file_base + downloaded_files.len();

        match state
            .image_service
            .fetch_chapter_images(
                &current_url,
                &download_dir,
                start_file_idx,
                if cookie_header.is_empty() {
                    None
                } else {
                    Some(cookie_header.as_str())
                },
                allow_url_increment,
                Some(state.scraper_tasks.clone()),
            )
            .await
        {
            Ok((paths, next_opt)) => {
                let ch_file_count = paths.len();
                if ch_file_count == 0 {
                    last_error_msg = Some(format!(
                        "Chap {} không có ảnh nào sau khi lọc (trang có thể đổi cấu trúc hoặc chặn truy cập)",
                        current_url
                    ));
                    break;
                }
                // Đọc kích thước thật; ảnh lỗi chỉ fallback kích thước, không phá cả chapter
                let dims = probe_dims_many(&paths).await;
                for (i, path_str) in paths.iter().enumerate() {
                    let (width, height) = dims
                        .get(i)
                        .copied()
                        .unwrap_or((FALLBACK_IMAGE_WIDTH, FALLBACK_IMAGE_HEIGHT));
                    let filename = std::path::Path::new(path_str)
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .to_string();
                    let asset_url = format!("/assets/{}", urlencoding::encode(path_str));
                    stitched_width = stitched_width.max(width);
                    downloaded_files.push(DownloadCropFile {
                        index: downloaded_files.len(),
                        name: filename,
                        path: path_str.clone(),
                        asset_url,
                        width,
                        height,
                    });
                    stitched_height += height;
                }

                downloaded_chapter_count += 1;
                final_next_url = next_opt.clone();

                if let Some(s_id) = body["series_id"].as_str() {
                    let ch_label = format!("Chap {}", ch_idx + 1);
                    let _ = state.story_db.add_download_chapter(
                        s_id,
                        &ch_label,
                        &current_url,
                        next_opt.as_deref(),
                        ch_file_count,
                    );
                }

                if let Some(next) = next_opt {
                    current_url = next;
                    // Nghỉ 2.5s tránh kích hoạt nginx rate-limit (HTTP 429) của web comic
                    tokio::time::sleep(std::time::Duration::from_millis(2500)).await;
                } else {
                    break;
                }
            }
            Err(e) => {
                log::warn!("Tải chap {cur_ch_num} thất bại từ {current_url}: {e}");
                last_error_msg = Some(e.to_string());
                // Một chap lỗi không được giết cả loạt: nhảy sang chap kế tiếp nếu suy ra được URL
                if cur_ch_num < total_chapters_to_download {
                    if let Some(next) = crate::image_workflow::increment_chapter_url(&current_url) {
                        log::warn!("Bỏ qua chap lỗi, thử tải tiếp: {}", next);
                        current_url = next;
                        tokio::time::sleep(std::time::Duration::from_millis(2500)).await;
                        continue;
                    }
                }
                break;
            }
        }
    }

    let count = downloaded_files.len();
    // Trước đây: tải 0 ảnh vẫn set "downloaded" + trả success → FE báo
    // "Đã tải xong 0 chap". Giờ báo lỗi rõ ràng.
    if count == 0 {
        let detail = last_error_msg.unwrap_or_else(|| {
            "Không tìm thấy ảnh nào từ trang hoặc trang chặn truy cập.".to_string()
        });
        let msg = format!(
            "Không tải được ảnh nào từ {}. Lỗi: {}. (Gợi ý: Thử thêm Cookie happymh nếu trang yêu cầu đăng nhập, hoặc kiểm tra lại đường link).",
            source_url, detail
        );
        state
            .image_service
            .update_session(&id, |s| {
                s.status = prev_status.clone();
                s.error = Some(msg.clone());
                s.download_progress = Some(crate::image_workflow::DownloadProgressInfo {
                    phase: Some("failed".to_string()),
                    chapter_current: Some(0),
                    chapter_total: Some(total_chapters_to_download),
                    image_current: Some(0),
                    image_total: Some(0),
                    message: Some("Tải thất bại.".to_string()),
                    percent: Some(0.0),
                });
            })
            .await;
        return Json(ApiResponse::error(&msg));
    }
    let updated = state
        .image_service
        .update_session(&id, |s| {
            s.status = "downloaded".to_string();
            s.download_dir = download_dir.to_string_lossy().to_string();
            s.downloaded_files = downloaded_files.clone();
            s.downloaded_count = downloaded_chapter_count;
            s.stitched_width = stitched_width;
            s.stitched_height = stitched_height;
            s.next_url = final_next_url.clone();
            s.download_progress = Some(crate::image_workflow::DownloadProgressInfo {
                phase: Some("completed".to_string()),
                chapter_current: Some(downloaded_chapter_count),
                chapter_total: Some(total_chapters_to_download),
                image_current: Some(count),
                image_total: Some(count),
                message: Some(format!("Đã tải thành công {} ảnh.", count)),
                percent: Some(100.0),
            });
        })
        .await;

    let session = updated.unwrap_or_else(|| {
        let mut s = default_session(&id, Some("start_screen"));
        s.status = "downloaded".to_string();
        s.download_dir = download_dir.to_string_lossy().to_string();
        s.downloaded_files = downloaded_files.clone();
        s.downloaded_count = downloaded_chapter_count;
        s.stitched_width = stitched_width;
        s.stitched_height = stitched_height;
        s.next_url = final_next_url.clone();
        s
    });

    let mut res = serde_json::to_value(&session).unwrap_or_default();
    if let Some(obj) = res.as_object_mut() {
        obj.insert(
            "file_size_bytes".to_string(),
            serde_json::json!(count * 350000),
        );
    }

    Json(ApiResponse::success(res))
}

async fn load_workflow_from_dir(
    State(state): State<Arc<HttpState>>,
    AxPath(id): AxPath<String>,
    Json(body): Json<Value>,
) -> Json<ApiResponse<Value>> {
    let Some(original_session) = state.image_service.get_session(&id).await else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };
    let source_dir = body["source_dir"].as_str().unwrap_or("").trim().to_string();
    let scan_source_dir = source_dir.clone();
    let hub = state.event_hub.clone();
    let sid = id.clone();

    // Scan + probe dimension trong blocking pool; dùng Rayon song song và emit SSE progress
    let scan = tokio::task::spawn_blocking(
        move || -> Result<(Vec<DownloadCropFile>, u32, u32), String> {
            let dir_path = std::path::Path::new(&scan_source_dir);
            if !dir_path.exists() || !dir_path.is_dir() {
                return Err(format!("Thư mục không tồn tại: {}", scan_source_dir));
            }
            let entries = std::fs::read_dir(dir_path)
                .map_err(|e| format!("Không đọc được thư mục {}: {}", scan_source_dir, e))?;
            let mut paths: Vec<std::path::PathBuf> = entries
                .filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| p.is_file())
                .filter(|p| {
                    let ext = p
                        .extension()
                        .and_then(|s| s.to_str())
                        .unwrap_or("")
                        .to_lowercase();
                    ext == "jpg" || ext == "jpeg" || ext == "png" || ext == "webp"
                })
                .collect();
            paths.sort_by(|a, b| {
                let num_a = a
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .and_then(|s| s.parse::<u64>().ok());
                let num_b = b
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .and_then(|s| s.parse::<u64>().ok());
                match (num_a, num_b) {
                    (Some(na), Some(nb)) => na.cmp(&nb),
                    _ => a.cmp(b),
                }
            });
            if paths.is_empty() {
                return Err(format!(
                    "Thư mục không có file ảnh nào (jpg, jpeg, png, webp): {}",
                    scan_source_dir
                ));
            }

            use rayon::prelude::*;
            use std::sync::atomic::{AtomicUsize, Ordering};

            let total = paths.len();
            let counter = AtomicUsize::new(0);

            // Báo tiến độ ban đầu
            hub.emit(
                "crop:load_progress",
                serde_json::json!({
                    "session_id": sid,
                    "current": 0,
                    "total": total,
                    "percent": 0,
                    "message": format!("Bắt đầu quét {} ảnh...", total),
                }),
            );

            // Probe kích thước ảnh song song bằng Rayon
            let probed_items: Result<Vec<(usize, u32, u32, String, String, String)>, String> =
                paths
                    .par_iter()
                    .enumerate()
                    .map(|(i, p)| {
                        let (width, height) =
                            crate::image_workflow::probe_image_dimensions_robust(p).map_err(
                                |e| format!("Không đọc được kích thước ảnh {}: {}", p.display(), e),
                            )?;
                        let filename = p
                            .file_name()
                            .unwrap_or_default()
                            .to_string_lossy()
                            .to_string();
                        let path_str = p.to_string_lossy().to_string();
                        let asset_url = format!("/assets/{}", urlencoding::encode(&path_str));

                        let done = counter.fetch_add(1, Ordering::SeqCst) + 1;
                        // Phát tiến độ mỗi 10 ảnh hoặc khi hoàn thành
                        if done % 10 == 0 || done == total {
                            let pct = ((done as f32 / total as f32) * 100.0).round() as u32;
                            hub.emit(
                        "crop:load_progress",
                        serde_json::json!({
                            "session_id": sid,
                            "current": done,
                            "total": total,
                            "percent": pct,
                            "message": format!("Đang nạp ảnh: {}/{} ({}%)", done, total, pct),
                        }),
                    );
                        }

                        Ok((i, width, height, filename, path_str, asset_url))
                    })
                    .collect();

            let mut files = Vec::with_capacity(total);
            let mut stitched_width = 0u32;
            let mut stitched_height = 0u32;

            for (i, width, height, filename, path_str, asset_url) in probed_items? {
                stitched_width = stitched_width.max(width);
                stitched_height += height;
                files.push(DownloadCropFile {
                    index: i,
                    name: filename,
                    path: path_str,
                    asset_url,
                    width,
                    height,
                });
            }

            // Đảm bảo sắp xếp đúng thứ tự index
            files.sort_by_key(|f| f.index);

            Ok((files, stitched_width, stitched_height))
        },
    )
    .await;

    let (downloaded_files, stitched_width, stitched_height) = match scan {
        Ok(Ok(result)) => result,
        Ok(Err(e)) => return Json(ApiResponse::error(&e)),
        Err(e) => return Json(ApiResponse::error(&format!("Lỗi hệ thống: {}", e))),
    };

    let count = downloaded_files.len();
    let source_path = std::path::Path::new(&source_dir);
    let has_clean_marker = watermark_manifest_is_cached(source_path, &downloaded_files);
    let updated = state
        .image_service
        .update_session_if_inputs_match(&original_session, |s| {
            s.status = "downloaded".to_string();
            s.source_dir = Some(source_dir.clone());
            s.download_dir = source_dir.clone();
            s.downloaded_files = downloaded_files.clone();
            s.invalidate_watermark_inputs();
            s.downloaded_count = count;
            s.stitched_width = stitched_width;
            s.stitched_height = stitched_height;
            s.watermarks_cleaned = has_clean_marker;
            s.watermarks_scanned = has_clean_marker || s.watermarks_scanned;
            s.disk_file_count = Some(count);
            s.files_stale = false;
            if !has_clean_marker {
                let _ = std::fs::remove_file(source_path.join(WATERMARK_MARKER));
            }
        })
        .await;

    let Some(session) = updated else {
        return Json(ApiResponse::error(WATERMARK_INPUTS_CHANGED));
    };

    let mut res = serde_json::to_value(&session).unwrap_or_default();
    if let Some(obj) = res.as_object_mut() {
        obj.insert(
            "file_size_bytes".to_string(),
            serde_json::json!(count * 350000),
        );
    }

    state.event_hub.emit(
        "crop:load_completed",
        serde_json::json!({
            "session_id": id,
            "total": count,
            "message": format!("Đã nạp xong {} ảnh từ thư mục", count),
        }),
    );

    Json(ApiResponse::success(res))
}

#[cfg(test)]
mod watermark_ai_tests {
    use super::*;
    use crate::models::{AiSettings, NarrationCallSiteV2, NarrationTier};

    #[test]
    fn default_ai_settings_prioritizes_fast_vision_model_for_watermark() {
        let ai = AiSettings::default();
        let targets = resolve_watermark_verify_targets(&ai);
        assert!(targets.len() >= 2);
        assert_eq!(targets[0].model, "gemini-3.8-flash");
        assert_eq!(targets[1].model, "gemini-3.1-pro");
    }

    #[test]
    fn custom_watermark_verify_tiers_override_analyst_tiers() {
        let mut ai = AiSettings::default();
        ai.watermark_verify = NarrationCallSiteV2 {
            tiers: vec![NarrationTier {
                provider_id: "server_hub_cloud".to_string(),
                model: "gemini-3.1-flash-lite".to_string(),
            }],
        };
        let targets = resolve_watermark_verify_targets(&ai);
        assert_eq!(targets.len(), 1);
        assert_eq!(targets[0].model, "gemini-3.1-flash-lite");
    }
}
