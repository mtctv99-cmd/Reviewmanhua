use super::{context_pack::cap_text, opencode_workspace};
use super::router::{resolve_tiers, TierTarget};
use super::types::{FrameRef, FrameResult, OcrItem};
use crate::models::{AiSettings, Project};
use crate::settings::ProjectManager;
use crate::story_db::StoryDb;
use anyhow::{anyhow, ensure, Context, Result};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    path::{Path, PathBuf},
    process::Stdio,
    sync::Arc,
    time::Duration,
};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};

const REQUEST_TIMEOUT: Duration = Duration::from_secs(1200);
pub(crate) const REQUEST_HEARTBEAT_INTERVAL: Duration = Duration::from_secs(30);
const ATTEMPTS_PER_TIER: usize = 2;
const MAX_PREVIEW_BUFFER: usize = 1024 * 1024;

pub enum Preview<'a> {
    Frame { index: usize, text: &'a str },
    Reset(&'a [FrameRef]),
}

type PreviewCallback<'a> = &'a (dyn for<'event> Fn(Preview<'event>) + Send + Sync);

struct ResetPreview<'a> {
    frames: &'a [FrameRef],
    callback: Option<PreviewCallback<'a>>,
}

impl Drop for ResetPreview<'_> {
    fn drop(&mut self) {
        if let Some(callback) = self.callback {
            callback(Preview::Reset(self.frames));
        }
    }
}

fn frame_record(line: &str, index: usize) -> Option<String> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct FrameRecord {
        frame: String,
        text: String,
    }
    let record: FrameRecord = serde_json::from_str(line).ok()?;
    let expected = format!("F{}", index + 1);
    if record.frame != expected || record.text.contains(NO_IMAGE_SENTINEL) {
        return None;
    }
    Some(record.text)
}

fn decode_json_lines(
    reply: &str,
    frames: &[FrameRef],
) -> Result<(Vec<FrameResult>, Option<String>)> {
    let mut lines = reply.lines().filter(|line| !line.trim().is_empty());
    let results = frames.iter().map(|frame| {
        let text = lines.next().and_then(|line| frame_record(line, frame.index))
            .with_context(|| format!("Thiếu hoặc sai thứ tự F{}", frame.index + 1))?;
        Ok(FrameResult {
            frame_index: frame.index,
            narration_text: text,
            ..Default::default()
        })
    }).collect::<Result<Vec<_>>>()?;
    let memory = if let Some(line) = lines.next() {
        #[derive(serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        struct MemoryRecord {
            _memory: String,
        }
        let record: MemoryRecord = serde_json::from_str(line)
            .context("Dòng cuối phải chứa chuỗi _memory")?;
        ensure!(lines.next().is_none(), "OpenCode trả thêm dòng ngoài lưới");
        Some(record._memory.trim().to_owned())
    } else {
        None
    };
    Ok((results, memory.filter(|text: &String| !text.is_empty())))
}

type RequestResult = Result<(Option<String>, Result<String>)>;

#[derive(Debug)]
struct RequestCancelled;

impl std::fmt::Display for RequestCancelled {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Đã dừng Narra")
    }
}

impl std::error::Error for RequestCancelled {}

pub(crate) fn is_cancelled(error: &anyhow::Error) -> bool {
    error.is::<RequestCancelled>()
}

fn usable_session_id(id: &str) -> bool {
    !id.trim().is_empty()
}

fn check_cancelled(cancel: Option<&(dyn Fn() -> bool + Send + Sync)>) -> Result<()> {
    if cancel.is_some_and(|check| check()) {
        return Err(RequestCancelled.into());
    }
    Ok(())
}

// Transport/process failures use the same bounded retry path as CLI/output failures.
// A cancelled request must escape that path even if the caller's flag changes later.
fn retryable_response(
    result: RequestResult,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
) -> RequestResult {
    check_cancelled(cancel)?;
    match result {
        Err(err) if err.is::<RequestCancelled>() => Err(err),
        Err(err) => Ok((None, Err(err))),
        pair => pair,
    }
}

async fn await_request<T>(
    exchange: impl std::future::Future<Output = Result<T>>,
    timeout: Duration,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
    on_heartbeat: Option<&(dyn Fn() + Send + Sync)>,
    heartbeat_interval: Duration,
) -> Result<T> {
    check_cancelled(cancel)?;
    let bounded = tokio::time::timeout(timeout, exchange);
    tokio::pin!(bounded);
    let mut cancellation = tokio::time::interval(Duration::from_millis(250));
    cancellation.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut heartbeat = tokio::time::interval_at(
        tokio::time::Instant::now() + heartbeat_interval,
        heartbeat_interval,
    );
    heartbeat.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    if let Some(progress) = on_heartbeat {
        progress();
    }
    loop {
        tokio::select! {
            biased;
            _ = cancellation.tick() => check_cancelled(cancel)?,
            result = &mut bounded => {
                return result.context("OpenCode hết thời gian chờ")?
                    .context("Không chạy được OpenCode CLI");
            }
            _ = heartbeat.tick(), if on_heartbeat.is_some() => {
                if let Some(progress) = on_heartbeat {
                    progress();
                }
            }
        }
    }
}

fn narration_targets(settings: &AiSettings) -> Vec<TierTarget> {
    use crate::models::OpenCodeModelSource;
    let source = settings.narration_engine_v2.opencode_model_source;
    if source != OpenCodeModelSource::App {
        return vec![TierTarget {
            provider_id: if source == OpenCodeModelSource::Codex { "codex" } else { "opencode" }.into(),
            label: if source == OpenCodeModelSource::Codex { "Codex CLI" } else { "OpenCode" }.into(),
            base_url: String::new(),
            api_key: String::new(),
            model: String::new(),
        }];
    }
    resolve_tiers(
        &settings.narration_engine_v2.analyst.tiers,
        &settings.providers,
        &settings.base_url,
        &settings.api_key,
        &settings.models.main_model,
    )
}

const NO_IMAGE_SENTINEL: &str = "Không thấy ảnh đính kèm";
const MEMORY_MD_FILENAME: &str = "STORY_MEMORY.md";
fn decode_frame_text_and_memory(
    reply: &str,
    frames: &[FrameRef],
) -> Result<(Vec<FrameResult>, Option<String>)> {
    let reply = reply.trim();
    if reply.contains(NO_IMAGE_SENTINEL) {
        anyhow::bail!("OpenCode không thấy ảnh đính kèm cho lượt này");
    }
    if reply.lines().any(|line| {
        serde_json::from_str::<Value>(line)
            .ok()
            .and_then(|record| record.get("frame").cloned())
            .is_some()
    }) {
        return decode_json_lines(reply, frames);
    }
    let mut answer: serde_json::Map<String, Value> =
        super::json_parse::parse_json_object(reply)
            .and_then(|value| value.as_object().cloned())
            .context("OpenCode cần trả một đối tượng JSON F → text")?;
    let memory_update = answer
        .remove("_memory")
        .or_else(|| answer.remove("memory"))
        .and_then(|value| value.as_str().map(|s| s.trim().to_string()))
        .filter(|s| !s.is_empty());
    let results = frames
        .iter()
        .map(|frame| {
            let key = format!("F{}", frame.index + 1);
            let value = answer
                .remove(&key)
                .with_context(|| format!("Thiếu {key}"))?;
            let text = value
                .as_str()
                .with_context(|| format!("{key} phải là chuỗi"))?;
            Ok(FrameResult {
                frame_index: frame.index,
                narration_text: text.to_owned(),
                ..Default::default()
            })
        })
        .collect::<Result<Vec<_>>>()?;
    if let Some(key) = answer.keys().next() {
        anyhow::bail!("Khung {key} không thuộc lượt này");
    }
    Ok((results, memory_update))
}

#[cfg(test)]
fn decode_frame_text(reply: &str, frames: &[FrameRef]) -> Result<Vec<FrameResult>> {
    decode_frame_text_and_memory(reply, frames).map(|(results, _)| results)
}

static BUNDLED_RUNTIME: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();

pub(crate) fn set_bundled_runtime(resource_dir: PathBuf) {
    match BUNDLED_RUNTIME.set(resource_dir.join("bin").join(if cfg!(windows) { "opencode.exe" } else { "opencode" })) {
        Ok(()) => {}
        Err(_) => log::warn!("OpenCode runtime path already set"),
    }
}

fn executable() -> Result<PathBuf> {
    if let Some(path) = BUNDLED_RUNTIME.get().filter(|path| path.is_file()) {
        return Ok(path.clone());
    }
    #[cfg(debug_assertions)]
    {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("bin").join(if cfg!(windows) { "opencode.exe" } else { "opencode" });
        if path.is_file() {
            return Ok(path);
        }
    }
    anyhow::bail!("Thiếu OpenCode đi kèm. Hãy cài lại MK Studio.")
}

pub(crate) async fn runtime_version() -> Result<String> {
    let mut cmd = crate::process_util::tokio_cmd(executable()?);
    cmd.arg("--version").kill_on_drop(true);
    let output = tokio::time::timeout(Duration::from_secs(10), cmd.output())
        .await
        .context("OpenCode không phản hồi")??;
    let version = String::from_utf8(output.stdout)?;
    let version = version.trim();
    ensure!(
        output.status.success() && version.starts_with("opencode v2."),
        "OpenCode đi kèm không chạy được hoặc sai phiên bản."
    );
    Ok(version.to_owned())
}

async fn listen_for_previews(
    mut response: reqwest::Response,
    frames: &[FrameRef],
    previous_session: Option<&str>,
    preview: PreviewCallback<'_>,
) -> Result<()> {
    let mut sse = Vec::new();
    let mut text = String::new();
    let mut started_session = None::<String>;
    let mut active_part = None::<(String, u64)>;
    let mut next_frame = 0;
    while let Some(chunk) = response.chunk().await? {
        ensure!(sse.len().saturating_add(chunk.len()) <= MAX_PREVIEW_BUFFER, "Sự kiện preview quá lớn");
        sse.extend_from_slice(&chunk);
        let mut consumed = 0;
        for line in sse.split_inclusive(|byte| *byte == b'\n') {
            if !line.ends_with(b"\n") {
                break;
            }
            consumed += line.len();
            let Some(payload) = line.strip_prefix(b"data:") else {
                continue;
            };
            let Ok(event) = serde_json::from_slice::<Value>(payload) else {
                continue;
            };
            let data = &event["data"];
            let sid = data["sessionID"].as_str().filter(|id| usable_session_id(id));
            match event["type"].as_str() {
                Some("session.execution.started") if started_session.is_none() => {
                    started_session = sid.filter(|candidate| Some(*candidate) != previous_session)
                        .map(str::to_owned);
                }
                Some("session.text.delta") if sid.is_some() && sid == started_session.as_deref() => {
                    let Some(part) = data["assistantMessageID"].as_str()
                        .zip(data["ordinal"].as_u64()) else {
                        continue;
                    };
                    if active_part.as_ref().is_none_or(|(id, ordinal)| id != part.0 || *ordinal != part.1) {
                        // Deltas from distinct tool-turn messages/parts are not
                        // fragments of the same record.
                        if !text.trim().is_empty() {
                            return Ok(());
                        }
                        text.clear();
                        active_part = Some((part.0.to_owned(), part.1));
                    }
                    let Some(delta) = data["delta"].as_str() else {
                        continue;
                    };
                    ensure!(text.len().saturating_add(delta.len()) <= MAX_PREVIEW_BUFFER, "Dòng preview quá lớn");
                    text.push_str(delta);
                    while let Some(end) = text.find('\n') {
                        let line = text[..end].trim();
                        if !line.is_empty() {
                            let frame = &frames[next_frame];
                            let Some(value) = frame_record(line, frame.index) else {
                                // Only the confirmed prefix is useful as preview. The final
                                // answer will still go through the full decoder and retry path.
                                return Ok(());
                            };
                            preview(Preview::Frame { index: frame.index, text: &value });
                            next_frame += 1;
                            if next_frame == frames.len() {
                                return Ok(());
                            }
                        }
                        text.drain(..=end);
                    }
                }
                _ => {}
            }
        }
        sse.drain(..consumed);
    }
    Ok(())
}

async fn request_codex(
    dir: &Path,
    attachments: &[PathBuf],
    prompt: &str,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
    on_heartbeat: Option<&(dyn Fn() + Send + Sync)>,
) -> RequestResult {
    // ponytail: each batch is stateless; STORY_MEMORY.md carries continuity.
    let exe = std::env::var_os("MK_STUDIO_CODEX_PATH").map(PathBuf::from).unwrap_or_else(|| {
        #[cfg(all(windows, target_arch = "x86_64"))]
        if let Some(path) = std::env::var_os("APPDATA").map(PathBuf::from).map(|root| root.join(
            "npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe",
        )).filter(|path| path.is_file()) {
            return path;
        }
        PathBuf::from(if cfg!(windows) { "codex.exe" } else { "codex" })
    });
    let mut cmd = crate::process_util::tokio_cmd(exe);
    cmd.current_dir(dir).kill_on_drop(true)
        .args(["--ask-for-approval", "never", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never"]);
    for image in attachments.iter().filter(|path| path.extension().is_some_and(|ext| ext == "jpg")) {
        cmd.arg("--image").arg(image);
    }
    cmd.arg("-")
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    let output = await_request(async {
        let mut child = cmd.spawn().context("Không chạy được Codex CLI. Kiểm tra cài đặt Codex hoặc MK_STUDIO_CODEX_PATH.")?;
        let mut stdin = child.stdin.take().context("Codex không có stdin")?;
        stdin.write_all(prompt.as_bytes()).await?;
        stdin.write_all(b"

").await?;
        stdin.write_all(opencode_workspace::SKILL.as_bytes()).await?;
        drop(stdin);
        Ok(child.wait_with_output().await?)
    }, REQUEST_TIMEOUT, cancel, on_heartbeat, REQUEST_HEARTBEAT_INTERVAL).await?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let reason = stderr.lines().rev().find(|line| line.contains("ERROR:") || line.contains("Error:")).unwrap_or("xem cấu hình và đăng nhập Codex CLI");
        anyhow::bail!("Codex CLI thất bại ({}): {reason}", output.status);
    }
    Ok((None, Ok(String::from_utf8(output.stdout)?)))
}

async fn request(
    dir: &Path,
    attachments: &[PathBuf],
    config: &Value,
    provider: &TierTarget,
    session: Option<&str>,
    prompt: &str,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
    on_heartbeat: Option<&(dyn Fn() + Send + Sync)>,
    frames: &[FrameRef],
    on_preview: Option<PreviewCallback<'_>>,
) -> RequestResult {
    check_cancelled(cancel)?;
    if provider.provider_id == "codex" && provider.model.is_empty() {
        return request_codex(dir, attachments, prompt, cancel, on_heartbeat).await;
    }
    let session = session.filter(|id| usable_session_id(id));
    let mut cmd = crate::process_util::tokio_cmd(executable()?);
    cmd.current_dir(dir)
        .env("OPENCODE_CONFIG_CONTENT", config.to_string())
        .env("OPENCODE_DISABLE_PROJECT_CONFIG", "1")
        .kill_on_drop(true)
        .args(["run", "--format", "json"]);
    if let Some(model) = config["model"].as_str() {
        cmd.args(["--model", model]);
    }
    for attachment in attachments {
        cmd.arg("--file").arg(attachment);
    }
    if let Some(id) = session {
        cmd.args(["--session", id, "--fork"]);
    } else {
        cmd.args(["--title", "MK Studio Narra"]);
    }
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let exchange = async {
        // CLI JSON stdout only publishes finished text. Its private server also
        // exposes token deltas while the same CLI still validates final output.
        let mut server = None;
        let mut server_stdout = None;
        let mut events = None;
        if on_preview.is_some() {
            let password = uuid::Uuid::new_v4().simple().to_string();
            let mut serve = crate::process_util::tokio_cmd(executable()?);
            serve.current_dir(dir)
                .env("OPENCODE_CONFIG_CONTENT", config.to_string())
                .env("OPENCODE_DISABLE_PROJECT_CONFIG", "1")
                .env("OPENCODE_PASSWORD", &password)
                .args(["serve", "--hostname", "127.0.0.1", "--port", "0"])
                .kill_on_drop(true)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null());
            let mut process = serve.spawn()?;
            let mut stdout = BufReader::new(process.stdout.take().context("OpenCode server không có stdout")?).lines();
            let port = tokio::time::timeout(Duration::from_secs(15), async {
                while let Some(line) = stdout.next_line().await? {
                    if let Some((_, port)) = line.split_once("http://127.0.0.1:") {
                        if let Ok(port) = port.trim().parse::<u16>() {
                            if port != 0 {
                                return Ok(port);
                            }
                        }
                    }
                }
                Err(anyhow!("OpenCode không mở được máy chủ preview"))
            }).await.context("OpenCode khởi động preview quá lâu")??;
            let url = format!("http://127.0.0.1:{port}");
            let http = reqwest::Client::builder()
                .no_proxy()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(5))
                .build()?;
            let response = tokio::time::timeout(Duration::from_secs(10), http
                .get(format!("{url}/api/event"))
                .basic_auth("opencode", Some(&password))
                .header("accept", "text/event-stream")
                .send()).await.context("OpenCode không mở được luồng preview")??
                .error_for_status()?;
            cmd.arg("--server").arg(url).env("OPENCODE_PASSWORD", password);
            server = Some(process);
            server_stdout = Some(stdout);
            events = Some(response);
        } else {
            cmd.arg("--standalone");
        }
        let process = async {
            let mut child = cmd.spawn()?;
            let mut stdin = child.stdin.take().context("OpenCode không có stdin")?;
            stdin.write_all(prompt.as_bytes()).await?;
            drop(stdin);
            Ok::<_, anyhow::Error>(child.wait_with_output().await?)
        };
        tokio::pin!(process);
        let output = if let (Some(events), Some(callback)) = (events, on_preview) {
            tokio::select! {
                result = &mut process => result,
                result = listen_for_previews(events, frames, session, callback) => {
                    if let Err(error) = result {
                        log::warn!("Mất luồng preview OpenCode, vẫn kiểm tra kết quả cuối: {error:#}");
                    }
                    process.await
                }
            }
        } else {
            process.await
        };
        if let Some(mut server) = server {
            let _ = server.kill().await;
        }
        drop(server_stdout);
        output
    };
    // Heartbeats live inside this bounded wait; timeout/cancellation drops both the
    // timers and the kill_on_drop child, without leaving a background task alive.
    let output = await_request(
        exchange,
        REQUEST_TIMEOUT,
        cancel,
        on_heartbeat,
        REQUEST_HEARTBEAT_INTERVAL,
    )
    .await?;
    let candidate = parse_response(output, provider, None)?;
    ensure!(
        session.is_none() || candidate.0.as_deref() != session,
        "OpenCode không tạo session thử riêng"
    );
    Ok(candidate)
}

fn parse_response(
    output: std::process::Output,
    provider: &TierTarget,
    session: Option<&str>,
) -> RequestResult {
    let session = session.filter(|id| usable_session_id(id));
    let mut id = None;
    let mut body = String::new();
    let mut error = None;
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        let Ok(event) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if let Some(next) = event["sessionID"].as_str().filter(|id| usable_session_id(id)) {
            ensure!(
                session.or(id.as_deref()).is_none_or(|old| old == next),
                "OpenCode trả sai session"
            );
            id = Some(next.to_string());
        }
        match event["type"].as_str() {
            Some("text") => body.push_str(event["part"]["text"].as_str().unwrap_or("")),
            Some("error") => {
                error = Some(
                    event["error"]["message"]
                        .as_str()
                        .unwrap_or("Lỗi OpenCode")
                        .to_string(),
                )
            }
            _ => {}
        }
    }
    let result = if let Some(error) = error {
        let error = if provider.api_key.is_empty() {
            error
        } else {
            error.replace(&provider.api_key, "[đã ẩn]")
        };
        Err(anyhow!("{error}"))
    } else if !output.status.success() || body.trim().is_empty() {
        Err(anyhow!("OpenCode không trả lời (exit {})", output.status))
    } else {
        Ok(body)
    };
    Ok((id, result))
}

fn locked_bubbles(scene: &crate::models::Scene, path: &Path) -> Result<Option<Vec<OcrItem>>> {
    let Some(verified) = scene
        .pipeline_state
        .as_ref()
        .and_then(|state| state.verified_bubbles.as_ref())
    else {
        return Ok(None);
    };
    let actual = format!("{:x}", Sha256::digest(std::fs::read(path)?));
    ensure!(
        actual.eq_ignore_ascii_case(&verified.image_sha256),
        "Ảnh đã đổi so với bản đối chiếu bong bóng: {}",
        path.display()
    );
    ensure!(
        verified
            .bubbles
            .iter()
            .all(|item| !item.text.trim().is_empty()
                && matches!(item.kind.as_str(), "dialogue" | "inner_thought" | "caption")
                && item.translated_vi.is_empty()
                && item.speaker_id.is_empty()),
        "Bản đối chiếu bong bóng có dữ liệu không hợp lệ"
    );
    Ok(Some(verified.bubbles.clone()))
}

pub(crate) fn sheet_size(settings: &AiSettings) -> usize {
    settings.narration_engine_v2.opencode_sheet_size.clamp(4, 6)
}

fn review_patches(reply: &str, results: &[FrameResult]) -> Result<Vec<FrameResult>> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Review {
        patches: Vec<Patch>,
    }
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Patch {
        frame: String,
        text: String,
    }
    let review: Review = serde_json::from_str(reply.trim()).context("Sai định dạng bản rà lời kể")?;
    let mut seen = std::collections::HashSet::new();
    let mut changes = Vec::new();
    for patch in review.patches {
        let original = results.iter().find(|result| patch.frame == format!("F{}", result.frame_index + 1))
            .with_context(|| format!("{} không thuộc nhóm rà", patch.frame))?;
        ensure!(seen.insert(original.frame_index), "Lặp mã {} trong bản rà", patch.frame);
        let text = patch.text.trim();
        ensure!(!text.is_empty() && !text.contains(NO_IMAGE_SENTINEL), "Lời sửa {} không hợp lệ", patch.frame);
        if text != original.narration_text.trim() {
            let mut result = original.clone();
            result.narration_text = text.to_owned();
            changes.push(result);
        }
    }
    changes.sort_by_key(|result| result.frame_index);
    Ok(changes)
}

fn grid_end(frames: &[FrameRef], start: usize, capacity: usize) -> usize {
    let end = (start + capacity).min(frames.len());
    frames[start..end]
        .windows(2)
        .position(|pair| pair[0].index + 1 != pair[1].index)
        .map_or(end, |gap| start + gap + 1)
}

struct RunDirectory(PathBuf);

impl Drop for RunDirectory {
    fn drop(&mut self) {
        // Created under the app-owned workspace with a random name; model tools
        // only have read permission in this directory.
        if let Err(error) = std::fs::remove_dir_all(&self.0) {
            log::warn!("Không dọn được thư mục tạm Narra: {error}");
        }
    }
}

fn request_permissions(run_root: &str, folder: &str) -> Value {
    // OpenCode matches read rules relative to its workspace, but gates external paths separately.
    json!([
        {"action":"*", "resource":"*", "effect":"deny"},
        {"action":"external_directory", "resource":format!("{run_root}/**"), "effect":"allow"},
        {"action":"read", "resource":format!("**/{folder}/**"), "effect":"allow"}
    ])
}

#[path = "chapter_memory.rs"]
mod chapter_memory;

pub(crate) const CONTEXT_REWRITE_REQUIRED: &str =
    "Ngữ cảnh chương đã đổi. Hãy chọn Chạy mới từ lời kể và bắt đầu ở khung đầu tiên.";

pub(crate) fn requires_context_rewrite(project: &Project, database: Option<&StoryDb>) -> Result<bool> {
    let Some(id) = project.story_id.as_deref().map(str::trim).filter(|id| !id.is_empty()) else {
        return Ok(false);
    };
    let database = database.context("Thiếu kho Story Art")?;
    chapter_memory::requires_context_rewrite(project, database, id)
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RunMode {
    StartFromChapterHead,
    Resume,
    TargetedRepair,
}

pub(crate) fn pending_resume_index(project: &Project, database: Option<&StoryDb>) -> Result<Option<usize>> {
    let story = match project.story_id.as_deref().map(str::trim).filter(|id| !id.is_empty()) {
        Some(id) => Some((database.context("Thiếu kho Story Art")?, id)),
        None => None,
    };
    chapter_memory::pending_resume(project, story)
}

fn is_ordered_tail(frames: &[FrameRef], first: usize, total: usize) -> bool {
    total.checked_sub(first) == Some(frames.len())
        && frames.iter().zip(first..total).all(|(frame, index)| frame.index == index)
}

pub async fn run(
    manager: &Arc<ProjectManager>,
    project: &Project,
    frames: &[FrameRef],
    mode: RunMode,
    story_db: Option<&StoryDb>,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
    on_batch: &(dyn Fn(&[FrameResult], bool) -> Result<()> + Send + Sync),
    on_step: Option<&(dyn Fn(usize, usize) + Send + Sync)>,
    on_preview: Option<PreviewCallback<'_>>,
    settings: &(dyn Fn() -> AiSettings + Send + Sync),
) -> Result<()> {
    if frames.is_empty() {
        return Ok(());
    }
    let repair = mode == RunMode::TargetedRepair;
    let story = match project.story_id.as_deref().map(str::trim).filter(|value| !value.is_empty()) {
        Some(id) => Some((story_db.context("Thiếu kho Story Art")?, id)),
        None => None,
    };
    let story_lock = story.map(|(db, id)| db.narration_lock(id));
    let _story_guard = if let Some(lock) = story_lock.as_ref() {
        Some(
            lock.try_lock()
                .context("Story Art đang chạy Narra trong project khác")?,
        )
    } else {
        None
    };
    let _process_guard = story
        .map(|(db, id)| db.try_process_lock(id))
        .transpose()?
        .flatten();
    let context_rewrite = requires_context_rewrite(project, story_db)?;
    let total = project.chapters.iter().map(|chapter| chapter.scenes.len()).sum::<usize>();
    let first = frames[0].index;
    let ordered_tail = is_ordered_tail(frames, first, total);
    match mode {
        RunMode::StartFromChapterHead => anyhow::ensure!(
            first == 0 && ordered_tail,
            "Chạy mới cần bắt đầu từ F1 và xử lý đủ chương"
        ),
        RunMode::Resume => {
            if let Some(next) = chapter_memory::pending_resume(project, story)? {
                anyhow::ensure!(
                    first == next && ordered_tail,
                    "Mốc chạy tiếp đã thay đổi. Hãy thử lại từ F{}",
                    next + 1
                );
            } else {
                anyhow::ensure!(!context_rewrite, "{CONTEXT_REWRITE_REQUIRED}");
            }
        }
        RunMode::TargetedRepair => {
            anyhow::ensure!(!context_rewrite, "{CONTEXT_REWRITE_REQUIRED}");
            anyhow::ensure!(
                chapter_memory::pending_resume(project, story)?.is_none(),
                "Hãy hoàn tất lượt tạo lời đang dở trước khi sửa khung riêng"
            );
        }
    }
    let mut checkpoint = chapter_memory::Checkpoint::open(project, story, first, repair.then_some(frames))?;
    let tracked = !repair && ordered_tail;
    check_cancelled(cancel)?;
    if tracked {
        checkpoint.begin()?;
    }
    if settings().narration_engine_v2.opencode_model_source != crate::models::OpenCodeModelSource::Codex {
        runtime_version().await?;
    }
    let dir = if let Some((_, story_id)) = story {
        let story_hash = format!("{:x}", Sha256::digest(story_id.as_bytes()));
        crate::app_paths::app_data_dir()?
            .join("opencode-narra")
            .join("stories")
            .join(story_hash)
    } else {
        checkpoint.dir.clone()
    };
    std::fs::create_dir_all(&dir)?;
    let folder = format!("run-{}", uuid::Uuid::new_v4());
    let run_root = dir.join(&folder);
    std::fs::create_dir(&run_root)?;
    let run_directory = RunDirectory(run_root);
    let run_root = &run_directory.0;
    let absolute_root = std::path::absolute(run_root)?;
    let tool_root = absolute_root.to_string_lossy();
    // OpenCode's Windows path tools use forward slashes, even when the CLI runs elsewhere.
    let tool_root = if cfg!(windows) { tool_root.replace('\\', "/") } else { tool_root.into_owned() };
    let scenes: Vec<_> = project.chapters.iter().flat_map(|chapter| &chapter.scenes).collect();
    let project_path = manager.get_current_path();
    let project_base = project_path.as_deref().and_then(Path::parent);
    let frame_paths: Vec<_> = scenes
        .iter()
        .enumerate()
        .map(|(index, scene)| {
            let path = frames
                .binary_search_by_key(&index, |frame| frame.index)
                .ok()
                .map(|position| PathBuf::from(&frames[position].image_path))
                .unwrap_or_else(|| {
                    let path = PathBuf::from(&scene.image_path);
                    if path.is_relative() {
                        project_base.map_or_else(|| path.clone(), |base| base.join(&path))
                    } else {
                        path
                    }
                });
            (index + 1, path)
        })
        .collect();
    let workspace = run_root.clone();
    tokio::task::spawn_blocking(move || opencode_workspace::prepare(&workspace, &frame_paths))
        .await??;

    // Rewriting an already-started chapter or repairing old frames must not
    // see (or replace) the Story's forward session.
    let historical_rewrite = !context_rewrite && checkpoint.isolated_session();
    let story_session = story.filter(|_| tracked && !historical_rewrite);
    let mut session = checkpoint.session().filter(|id| usable_session_id(id)).map(str::to_owned);
    let mut start = 0usize;
    // Preview immediately, but publish only reviewed text to the checkpoint and TTS.
    let mut pending = Vec::new();
    let _reset_preview = ResetPreview { frames, callback: on_preview };
    let mut running = checkpoint.running.clone();
    let mut recent_lines = checkpoint.recent.clone();
    while start < frames.len() {
        check_cancelled(cancel)?;
        let live = settings();
        let end = grid_end(frames, start, sheet_size(&live));
        let batch = &frames[start..end];
        let heartbeat = || {
            if let Some(progress) = on_step {
                progress(batch[0].index, batch[batch.len() - 1].index);
            }
        };
        heartbeat();
        let on_heartbeat = on_step.map(|_| &heartbeat as &(dyn Fn() + Send + Sync));

        let mut verified_ocr = serde_json::Map::new();
        for frame in batch {
            let scene = scenes.get(frame.index).context("Frame không có trong project")?;
            if let Some(bubbles) = locked_bubbles(scene, Path::new(&frame.image_path))? {
                verified_ocr.insert(
                    format!("F{}", frame.index + 1),
                    json!(bubbles.iter().map(|bubble| &bubble.text).collect::<Vec<_>>()),
                );
            }
        }
        std::fs::write(run_root.join("verified_ocr.json"), serde_json::to_vec(&verified_ocr)?)?;
        let mut memory = cap_text(&running, 2400);
        let recent = cap_text(&recent_lines.join("\n"), 700);
        if !recent.is_empty() {
            memory.push_str("\n\nLời đã kể gần nhất (chỉ để nối mạch, không kể lại)\n");
            memory.push_str(&recent);
        }
        std::fs::write(run_root.join(MEMORY_MD_FILENAME), memory)?;
        let numbers = batch.iter().map(|frame| frame.index + 1).collect::<Vec<_>>();
        let workspace = run_root.clone();
        let grid = tokio::task::spawn_blocking(move || opencode_workspace::prepare_batch(&workspace, &numbers))
            .await??;
        // The bundled CLI cannot attach a directory. Expose its mapping by
        // path, then attach the skill and exactly one new image.
        let attachments = [run_root.join("SKILL.md"), grid.clone()];
        let prompt = format!(
            "Áp dụng mục Lượt viết một lưới trong SKILL.md; không chạy mục rà. Thư mục lượt này là {folder}/. \
             Lưới đính kèm xếp các frame F{} đến F{} từ trái sang phải, trên xuống dưới; \
             Dưới đây đã có toàn bộ bảng cell, bộ nhớ và OCR; không cần mở lại các file này. \
             Nếu cần soi ảnh gốc, dùng đường dẫn tuyệt đối {tool_root}/<image>, thay <image> bằng trường image; không dùng đường dẫn tương đối. \
             Trả JSON Lines thuần: mỗi dòng là một đối tượng có hai trường frame và text; \
             dòng cuối chứa _memory. Không mở đầu, không Markdown, không xuất kế hoạch.\n\n\
             batch.json: {}\nSTORY_MEMORY.md: {}\nverified_ocr.json: {}",
            batch[0].index + 1,
            batch[batch.len() - 1].index + 1,
            std::fs::read_to_string(run_root.join("batch.json"))?,
            std::fs::read_to_string(run_root.join(MEMORY_MD_FILENAME))?,
            Value::Object(verified_ocr),
        );
        let mut error = anyhow!("Chưa có tier Narra hợp lệ trong Settings");
        let mut completed = None;
        let targets = narration_targets(&live);
        for (tier_index, provider) in targets.iter().enumerate() {
            // ponytail: schema `provider` số ít + `options` đã được thử và hoạt động;
            // tắt reasoning để body trả về chỉ còn JSON, không dính token suy luận.
            // ponytail: only XingchiAPI requires Responses; add a provider protocol setting if more need it.
            let npm = if reqwest::Url::parse(&provider.base_url).ok().is_some_and(|url| {
                url.scheme() == "https" && url.host_str() == Some("api.xingchiapi.com")
            }) {
                "@ai-sdk/openai"
            } else {
                "@ai-sdk/openai-compatible"
            };
            let (provider_id, model_id, model_options) = if npm == "@ai-sdk/openai" {
                ("openai", provider.model.as_str(), json!({"store": false}))
            } else {
                ("mknarra", "selected", json!({"reasoning":{"effort":"none"}}))
            };
            let config = if provider.model.is_empty() {
                json!({"permissions":request_permissions(&tool_root, &folder)})
            } else {
                json!({
                    "model":format!("{provider_id}/{model_id}"),
                    "permissions":request_permissions(&tool_root, &folder),
                    "provider":{(provider_id):{"npm":npm,"name":provider.label,
                        "options":{"baseURL":provider.base_url,"apiKey":provider.api_key},
                        "models":{(model_id):{"name":provider.model,"id":provider.model,
                            "options":model_options}}}}
                })
            };
            let mut checked = Err(anyhow!("Chưa có phản hồi từ OpenCode"));
            let mut retry_reason = None;
            let mut resume_session = session.as_deref();
            for attempt in 0..ATTEMPTS_PER_TIER {
                check_cancelled(cancel)?;
                if let Some(callback) = on_preview {
                    callback(Preview::Reset(batch));
                }
                log::info!(
                    "Narra OpenCode call: sheet {}-{} tier {} attempt {} model {}",
                    batch[0].index + 1,
                    batch[batch.len() - 1].index + 1,
                    tier_index,
                    attempt,
                    provider.model
                );
                let mut turn_prompt = prompt.clone();
                if attempt > 0 {
                    let reason = retry_reason
                        .as_deref()
                        .unwrap_or("Lượt trước chưa nhận được phản hồi dùng được từ OpenCode.");
                    turn_prompt.push_str(&format!("\nLỗi lượt trước: {reason}\nTrả lại toàn bộ JSON Lines theo thứ tự mã frame trong batch.json."));
                }
                let request_result = request(
                    &dir,
                    &attachments,
                    &config,
                    provider,
                    resume_session,
                    &turn_prompt,
                    cancel,
                    on_heartbeat,
                    batch,
                    on_preview,
                )
                .await;
                let (returned, response) = retryable_response(request_result, cancel)?;
                // An unsuccessful fresh/forked attempt does not replace the last
                // accepted ID. If the CLI could not open it (or hit a request size
                // limit), let the retry reconstruct context from the accepted notes.
                if response.is_err()
                    && (returned.is_none()
                        || response.as_ref().err().is_some_and(|error| {
                            format!("{error:#}").to_lowercase().contains("request body too large")
                        }))
                {
                    resume_session = None;
                }
                checked = response.and_then(|answer| {
                    let (results, memory) = decode_frame_text_and_memory(&answer, batch)?;
                    let candidate = returned.filter(|id| usable_session_id(id));
                    ensure!(candidate.is_some() || provider.provider_id == "codex", "OpenCode không trả session ID");
                    Ok((results, memory, candidate))
                });
                retry_reason = checked.as_ref().err().map(|error| format!("{error:#}"));
                if checked.is_ok() || attempt + 1 == ATTEMPTS_PER_TIER {
                    break;
                }
                log::warn!(
                    "Sheet {}-{}: phản hồi chưa dùng được ({}), thử lại cùng tier",
                    batch[0].index + 1,
                    batch[batch.len() - 1].index + 1,
                    retry_reason.as_deref().unwrap_or("không rõ lỗi")
                );
            }
            match checked {
                Ok((mut results, memory_update, candidate)) => {
                    for frame in &mut results {
                        frame.writer_provider = provider.provider_id.clone();
                        frame.writer_model = provider.model.clone();
                    }
                    completed = Some((results, memory_update, candidate, provider, config));
                    break;
                }
                Err(err) => error = err,
            }
        }
        let (results, memory_update, candidate, provider, config) = completed.with_context(|| {
            format!("Sheet khung {}-{} chưa qua kiểm tra: {error:#}", batch[0].index + 1, batch[batch.len() - 1].index + 1)
        })?;
        check_cancelled(cancel)?;
        if let Some(callback) = on_preview {
            for result in &results {
                callback(Preview::Frame { index: result.frame_index, text: &result.narration_text });
            }
        }
        if let Some(memory) = &memory_update {
            running.clone_from(memory);
        }
        recent_lines.extend(results.iter().filter(|result| !result.narration_text.trim().is_empty())
            .map(|result| result.narration_text.clone()));
        recent_lines.drain(..recent_lines.len().saturating_sub(6));
        session.clone_from(&candidate);
        pending.push((batch, results, memory_update, candidate, grid));
        start = end;
        if end < frames.len() {
            continue;
        }

        let group: Vec<_> = pending.iter().flat_map(|(_, results, _, _, _)| results.iter().cloned()).collect();
        let attachments = opencode_workspace::prepare_review(run_root, pending.iter().map(|(_, results, _, _, grid)| (grid.as_path(), results.as_slice())))?;
        let prompt = format!("Áp dụng mục Lượt rà cuối trong SKILL.md. Tất cả lưới đã viết xong. Dữ liệu review.json ở dưới; đừng mở thư mục {folder}/. Đối chiếu từng lưới theo review.json, dùng preview đính kèm nếu có; không đọc chữ mờ từ preview. Để xác minh chữ khó đọc, đoạn nhiều chữ hoặc người nói chưa rõ, mở đường dẫn tuyệt đối {tool_root}/<image>, thay <image> bằng trường image; không dùng đường dẫn tương đối. Rà cả chỗ nối giữa lưới. Trả duy nhất JSON patches.\n\nreview.json: {}", std::fs::read_to_string(run_root.join("review.json"))?);
        log::info!("Rà cuối {} lưới: F{}–F{}", pending.len(), group[0].frame_index + 1, group[group.len() - 1].frame_index + 1);
        let review = tokio::time::timeout(Duration::from_secs(300), request(
            &dir, &attachments, &config, provider, None, &prompt, cancel, on_heartbeat, &[], None,
        )).await.unwrap_or_else(|_| Err(anyhow!("Lượt rà lời kể hết thời gian chờ")));
        let (_, reply) = retryable_response(review, cancel)?;
        let changes = reply.and_then(|answer| review_patches(&answer, &group))
            .context("Rà cuối lời kể thất bại; chưa chuyển sang TTS")?;
        log::info!("Rà cuối hợp lệ: {} frame được sửa", changes.len());
        for updated in changes {
            if let Some(result) = pending.iter_mut().flat_map(|(_, results, _, _, _)| results.iter_mut())
                .find(|result| result.frame_index == updated.frame_index) {
                *result = updated;
            }
        }
        for (sheet, results, memory, candidate, _) in pending.drain(..) {
            check_cancelled(cancel)?;
            on_batch(&results, true)?;
            checkpoint.save_with_session(project, story, sheet, &results, memory.as_deref(), candidate.as_deref().filter(|_| tracked))?;
            if let (Some((db, story_id)), Some(candidate)) = (story_session, candidate.as_deref()) {
                db.save_opencode_session(story_id, candidate)?;
            }
            if let Some(callback) = on_preview {
                callback(Preview::Reset(sheet));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn review_only_updates_valid_distinct_frames_in_the_window() {
        let original = [FrameResult { frame_index: 12, narration_text: "Cũ.".into(), writer_model: "model".into(), ..Default::default() }];
        let fixed = review_patches(r#"{"patches":[{"frame":"F13","text":"Mới."}]}"#, &original).unwrap();
        assert_eq!((fixed[0].frame_index, fixed[0].narration_text.as_str(), fixed[0].writer_model.as_str()), (12, "Mới.", "model"));
        for invalid in [
            r#"{"patches":[{"frame":"F14","text":"Mới."}]}"#,
            r#"{"patches":[{"frame":"F13","text":""}]}"#,
            r#"{"patches":[{"frame":"F13","text":"Một."},{"frame":"F13","text":"Hai."}]}"#,
        ] {
            assert!(review_patches(invalid, &original).is_err());
        }
        assert_eq!(original[0].narration_text, "Cũ.");
    }
    use crate::models::{AiProvider, NarrationTier};
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

    #[test]
    fn json_lines_reject_partial_duplicate_and_out_of_order_grid() {
        let frames = [12, 13].map(|index| FrameRef { index, image_path: String::new() });
        let first = r#"{"frame":"F13","text":"Linh đến nơi."}"#;
        let second = r#"{"frame":"F14","text":""}"#;
        let memory = r#"{"_memory":"Linh đã tới nơi."}"#;
        let reply = format!("{first}\n{second}\n{memory}");
        let (results, notes) = decode_frame_text_and_memory(&reply, &frames).unwrap();
        assert_eq!(results[0].narration_text, "Linh đến nơi.");
        assert_eq!(results[1].narration_text, "");
        assert_eq!(notes.as_deref(), Some("Linh đã tới nơi."));
        for reply in [
            first.to_owned(),
            format!("{first}\n{first}"),
            format!("{second}\n{first}"),
            format!("{first}\n{second}\n{memory}\n{memory}"),
        ] {
            assert!(decode_frame_text_and_memory(&reply, &frames).is_err(), "{reply}");
        }
    }

    #[tokio::test]
    async fn preview_consumes_completed_lines_before_rest_of_grid() {
        use tokio::io::AsyncReadExt;
        let frames = [12, 13].map(|index| FrameRef { index, image_path: String::new() });
        let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", socket.local_addr().unwrap());
        let event = |kind: &str, sid: &str, delta: &str| {
            format!("data: {}\r\n\r\n", json!({
                "type": kind, "data": {
                    "sessionID": sid, "assistantMessageID": "message", "ordinal": 0, "delta": delta
                }
            }))
        };
        let (release, resume) = tokio::sync::oneshot::channel::<()>();
        let server = tokio::spawn(async move {
            let (mut stream, _) = socket.accept().await.unwrap();
            let mut request = [0; 2048];
            stream.read(&mut request).await.unwrap();
            stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n").await.unwrap();
            for line in [
                event("session.execution.started", "previous", ""),
                event("session.text.delta", "previous", "{\"frame\":\"F13\",\"text\":\"Cũ\"}\n"),
                event("session.execution.started", "candidate", ""),
                event("session.text.delta", "candidate", "{\"frame\":\"F13\",\"text\":\"Linh "),
                event("session.text.delta", "candidate", "đến nơi.\"}\n"),
            ] {
                stream.write_all(line.as_bytes()).await.unwrap();
            }
            resume.await.unwrap();
            stream.write_all(event("session.text.delta", "candidate", "{\"frame\":\"F14\",\"text\":\"\"}\n").as_bytes()).await.unwrap();
        });
        let (previews, mut observed) = tokio::sync::mpsc::unbounded_channel();
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let response = client.get(url).send().await.unwrap();
        let listen = tokio::spawn(async move {
            listen_for_previews(response, &frames, Some("previous"), &|event| {
                if let Preview::Frame { index, text } = event {
                    previews.send((index, text.to_owned())).unwrap();
                }
            }).await.unwrap();
        });
        let first = tokio::time::timeout(Duration::from_secs(5), observed.recv()).await.unwrap();
        assert_eq!(first, Some((12, "Linh đến nơi.".to_owned())));
        assert!(observed.try_recv().is_err());
        release.send(()).unwrap();
        listen.await.unwrap();
        assert_eq!(observed.recv().await, Some((13, String::new())));
        server.await.unwrap();
    }

    #[test]
    fn tracked_resume_requires_the_complete_ordered_tail_from_the_accepted_cursor() {
        let refs = |indices: &[usize]| {
            indices.iter().map(|index| FrameRef {
                index: *index,
                image_path: format!("frame-{index}.jpg"),
            }).collect::<Vec<_>>()
        };
        assert!(is_ordered_tail(&refs(&[12, 13, 14]), 12, 15));
        assert!(!is_ordered_tail(&refs(&[13, 14]), 12, 15));
        assert!(!is_ordered_tail(&refs(&[12, 14]), 12, 15));
        assert!(!is_ordered_tail(&refs(&[12, 14, 13]), 12, 15));
        assert!(!is_ordered_tail(&refs(&[12, 13]), 12, 15));
        assert!(is_ordered_tail(&refs(&[0, 1]), 0, 2));
    }

    fn test_settings() -> AiSettings {
        let mut settings = AiSettings {
            base_url: "https://primary.test/v1".into(),
            api_key: "primary-test-key".into(),
            providers: vec![AiProvider {
                id: "custom".into(),
                name: "Custom".into(),
                base_url: "https://custom.test/v1".into(),
                api_key: "custom-test-key".into(),
                enabled: true,
            }],
            ..Default::default()
        };
        settings.models.main_model = "primary-model".into();
        settings.narration_engine_v2.opencode_model_source = crate::models::OpenCodeModelSource::App;
        settings.narration_engine_v2.analyst.tiers.clear();
        settings
    }

    fn assert_primary(target: &TierTarget, model: &str) {
        assert_eq!(target.provider_id, "");
        assert_eq!(target.base_url, "https://primary.test/v1");
        assert_eq!(target.api_key, "primary-test-key");
        assert_eq!(target.model, model);
    }

    #[test]
    fn default_model_source_ignores_app_tiers() {
        let targets = narration_targets(&AiSettings::default());
        assert_eq!(targets.len(), 1);
        assert_eq!(targets[0].provider_id, "opencode");
        assert!(targets[0].model.is_empty());
        assert!(targets[0].api_key.is_empty());
        let mut settings = AiSettings::default();
        settings.narration_engine_v2.opencode_model_source = crate::models::OpenCodeModelSource::Codex;
        let targets = narration_targets(&settings);
        assert_eq!(targets.len(), 1);
        assert_eq!(targets[0].provider_id, "codex");
        assert!(targets[0].model.is_empty());
    }

    #[test]
    fn empty_tiers_use_main_settings() {
        let targets = narration_targets(&test_settings());
        assert_eq!(targets.len(), 1);
        assert_primary(&targets[0], "primary-model");
    }

    #[test]
    fn primary_id_uses_main_credentials_and_default_model_when_blank() {
        for (model, expected) in [("tier-model", "tier-model"), ("  ", "primary-model")] {
            let mut settings = test_settings();
            settings.narration_engine_v2.analyst.tiers = vec![NarrationTier {
                provider_id: String::new(),
                model: model.into(),
            }];
            let targets = narration_targets(&settings);
            assert_eq!(targets.len(), 1);
            assert_primary(&targets[0], expected);
        }
    }

    #[test]
    fn all_invalid_tiers_recover_main_settings() {
        let mut settings = test_settings();
        settings.providers[0].enabled = false;
        settings.providers.push(AiProvider {
            id: "blank-url".into(),
            base_url: "  ".into(),
            ..Default::default()
        });
        settings.narration_engine_v2.analyst.tiers = ["missing", "custom", "blank-url"]
            .map(|id| NarrationTier {
                provider_id: id.into(),
                model: "invalid-tier-model".into(),
            })
            .to_vec();
        let targets = narration_targets(&settings);
        assert_eq!(targets.len(), 1);
        assert_primary(&targets[0], "primary-model");
    }

    #[test]
    fn custom_tiers_preserve_order_credentials_and_models() {
        let mut settings = test_settings();
        settings.narration_engine_v2.analyst.tiers = ["custom-first", "  "]
            .map(|model| NarrationTier {
                provider_id: "custom".into(),
                model: model.into(),
            })
            .to_vec();
        let targets = narration_targets(&settings);
        assert_eq!(targets.len(), 2);
        for (target, model) in targets.iter().zip(["custom-first", "primary-model"]) {
            assert_eq!(target.provider_id, "custom");
            assert_eq!(target.base_url, "https://custom.test/v1");
            assert_eq!(target.api_key, "custom-test-key");
            assert_eq!(target.model, model);
        }
    }

    #[test]
    fn process_and_timeout_errors_are_retryable_without_inventing_a_session() {
        for error in [
            anyhow!("mock deadline").context("OpenCode hết thời gian chờ"),
            anyhow!(std::io::Error::other("mock process failure"))
                .context("Không chạy được OpenCode CLI"),
        ] {
            let detail = format!("{error:#}");
            let (session, response) = retryable_response(Err(error), None).unwrap();
            assert!(session.is_none());
            assert_eq!(format!("{:#}", response.unwrap_err()), detail);
        }
        let (session, response) = retryable_response(
            Ok((Some("existing-session".into()), Err(anyhow!("CLI error")))),
            None,
        )
        .unwrap();
        assert_eq!(session.as_deref(), Some("existing-session"));
        assert_eq!(response.unwrap_err().to_string(), "CLI error");
    }

    #[test]
    fn cancellation_stays_terminal_even_after_the_flag_is_cleared() {
        let cancelled = || true;
        let error = retryable_response(Err(anyhow!("process error")), Some(&cancelled))
            .unwrap_err();
        assert!(is_cancelled(&error));
        let error = error.context("Narra request");
        let error = retryable_response(Err(error), None).unwrap_err();
        assert!(is_cancelled(&error));
    }

    fn mock_output(stdout: String, success: bool) -> std::process::Output {
        #[cfg(windows)]
        use std::os::windows::process::ExitStatusExt;
        #[cfg(unix)]
        use std::os::unix::process::ExitStatusExt;
        std::process::Output {
            status: std::process::ExitStatus::from_raw(if success { 0 } else { 1 }),
            stdout: stdout.into_bytes(),
            stderr: Vec::new(),
        }
    }

    #[test]
    fn blank_pre_session_errors_allow_a_valid_session_on_the_next_attempt() {
        let target = narration_targets(&test_settings()).remove(0);
        for blank in ["", "  "] {
            assert!(!usable_session_id(blank));
            let output = mock_output(
                json!({"type":"error", "sessionID":blank,
                    "error":{"message":"attachment unavailable"}}).to_string(),
                false,
            );
            let (id, response) = parse_response(output, &target, Some(blank)).unwrap();
            assert!(id.is_none());
            assert_eq!(response.unwrap_err().to_string(), "attachment unavailable");
            let events = format!("{}\n{}\n",
                json!({"type":"step_start", "sessionID":"valid-session"}),
                json!({"type":"text", "sessionID":"valid-session",
                    "part":{"text":"{\"F1\":\"Đã kể.\"}"}}),
            );
            let (id, response) = parse_response(
                mock_output(events, true), &target, Some(blank),
            ).unwrap();
            assert_eq!(id.as_deref(), Some("valid-session"));
            assert_eq!(response.unwrap(), r#"{"F1":"Đã kể."}"#);
        }
        let wrong = json!({"type":"text", "sessionID":"wrong-session"}).to_string();
        assert!(parse_response(mock_output(wrong, true), &target, Some("valid-session")).is_err());
    }

    #[tokio::test]
    async fn bounded_request_heartbeats_stop_after_completion() {
        let beats = AtomicUsize::new(0);
        let (sender, receiver) = tokio::sync::oneshot::channel();
        let sender = std::sync::Mutex::new(Some(sender));
        let on_heartbeat = || {
            if beats.fetch_add(1, Ordering::SeqCst) + 1 == 3 {
                sender.lock().unwrap().take().unwrap().send(()).unwrap();
            }
        };
        await_request(
            async { receiver.await.map_err(anyhow::Error::from) },
            Duration::from_secs(2),
            None,
            Some(&on_heartbeat),
            Duration::from_millis(5),
        ).await.unwrap();
        let completed = beats.load(Ordering::SeqCst);
        assert!(completed >= 3);
        tokio::time::sleep(Duration::from_millis(20)).await;
        assert_eq!(beats.load(Ordering::SeqCst), completed);
    }

    #[tokio::test]
    async fn stalled_request_times_out_and_drops_its_exchange() {
        struct Dropped<'a>(&'a AtomicBool);
        impl Drop for Dropped<'_> {
            fn drop(&mut self) {
                self.0.store(true, Ordering::SeqCst);
            }
        }
        let dropped = AtomicBool::new(false);
        let guard = Dropped(&dropped);
        let beats = AtomicUsize::new(0);
        let heartbeat = || { beats.fetch_add(1, Ordering::SeqCst); };
        let result = await_request(
            async move {
                let _guard = guard;
                std::future::pending::<Result<()>>().await
            },
            Duration::from_millis(25),
            None,
            Some(&heartbeat),
            Duration::from_millis(5),
        ).await;
        assert!(dropped.load(Ordering::SeqCst));
        let (_, response) = retryable_response(result.map(|()| (None, Ok(String::new()))), None).unwrap();
        assert!(response.unwrap_err().to_string().contains("hết thời gian chờ"));
        let stopped = beats.load(Ordering::SeqCst);
        assert!(stopped > 0);
        tokio::time::sleep(Duration::from_millis(20)).await;
        assert_eq!(beats.load(Ordering::SeqCst), stopped);
    }

    #[tokio::test]
    async fn request_cancellation_stops_without_waiting_for_timeout() {
        let cancelled = AtomicBool::new(false);
        let check = || cancelled.load(Ordering::SeqCst);
        let heartbeat = || cancelled.store(true, Ordering::SeqCst);
        let error = await_request(
            std::future::pending::<Result<()>>(),
            Duration::from_secs(2),
            Some(&check),
            Some(&heartbeat),
            Duration::from_millis(5),
        ).await.unwrap_err();
        assert!(is_cancelled(&error));
    }

    #[test]
    fn each_request_has_one_grid_of_at_most_twelve_ordered_frames() {
        let frames = (0..27)
            .filter(|index| *index != 14)
            .map(|index| FrameRef { index, image_path: String::new() })
            .collect::<Vec<_>>();
        assert_eq!(grid_end(&frames, 0, 12), 12);
        assert_eq!(grid_end(&frames, 12, 12), 14);
        assert_eq!(grid_end(&frames, 14, 12), frames.len());
    }

    #[test]
    fn runtime_permission_limits_model_to_the_current_run_directory() {
        let rules = request_permissions("C:/test data/run-test", "run-test");
        assert_eq!(rules, json!([
            {"action":"*","resource":"*","effect":"deny"},
            {"action":"external_directory","resource":"C:/test data/run-test/**","effect":"allow"},
            {"action":"read","resource":"**/run-test/**","effect":"allow"}
        ]));
    }

    #[test]
    fn frame_text_preserves_frame_order_and_accepts_silence() {
        let frames = [24, 25].map(|index| FrameRef {
            index,
            image_path: String::new(),
        });
        let result = decode_frame_text(r#"{"F26":"","F25":"Linh chạy tới."}"#, &frames).unwrap();
        assert_eq!(result[0].frame_index, 24);
        assert_eq!(result[0].narration_text, "Linh chạy tới.");
        assert_eq!(result[1].frame_index, 25);
        assert!(result[1].narration_text.is_empty());

        for (reply, error) in [
            (r#"{"F25":""}"#, "Thiếu F26"),
            (r#"{"F25":{},"F26":""}"#, "F25 phải là chuỗi"),
            (
                r#"{"F25":"","F26":"","F27":""}"#,
                "Khung F27 không thuộc lượt này",
            ),
        ] {
            assert_eq!(
                decode_frame_text(reply, &frames).unwrap_err().to_string(),
                error
            );
        }
    }

    #[test]
    fn sentinel_stops_and_fenced_json_still_parses() {
        let frames = [24].map(|index| FrameRef {
            index,
            image_path: String::new(),
        });
        let err = decode_frame_text(NO_IMAGE_SENTINEL, &frames)
            .unwrap_err()
            .to_string();
        assert!(err.contains("không thấy ảnh"), "{err}");

        let fenced = r#"```json
{"F25":"Linh chạy tới."}
```"#;
        let parsed = decode_frame_text(fenced, &frames).unwrap();
        assert_eq!(parsed[0].narration_text, "Linh chạy tới.");
    }

    #[test]
    fn decode_extracts_optional_memory_markdown() {
        let frames = [0].map(|index| FrameRef {
            index,
            image_path: String::new(),
        });
        let (parsed, mem) = decode_frame_text_and_memory(
            r#"{"F1":"Cố Trường Ca bước vào điện.","_memory":"- Cố Trường Ca: nam chính tóc đen"}"#,
            &frames,
        )
        .unwrap();
        assert_eq!(parsed[0].narration_text, "Cố Trường Ca bước vào điện.");
        assert_eq!(mem.as_deref(), Some("- Cố Trường Ca: nam chính tóc đen"));
    }
}
