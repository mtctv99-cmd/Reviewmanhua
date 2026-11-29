use super::context_pack::cap_text;
use super::types::{FrameRef, FrameResult, OcrItem};
use crate::models::{AiProvider, AiSettings, Project};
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
use tokio::io::AsyncWriteExt;

const NARRATION_SKILL: &str = include_str!("comic_narration_skill.md");
const NO_IMAGE_SENTINEL: &str = "Không thấy ảnh đính kèm";
const OUTPUT_CONTRACT: &str = r#"Trả đúng một JSON. Mỗi mã F được yêu cầu xuất hiện đúng một lần, giá trị luôn là chuỗi lời kể sẵn để đọc. Dùng chuỗi rỗng cho khung chỉ cần hiện hình. Nếu bạn không thấy ảnh của sheet nào, trả đúng chuỗi "Không thấy ảnh đính kèm". Câu dưới đây CHỈ là mẫu định dạng với key giả F101/F102 — tuyệt đối không chép nội dung mẫu vào lời kể:
{"F101":"Nội dung lời kể của khung này.","F102":""}"#;

fn decode_frame_text(reply: &str, frames: &[FrameRef]) -> Result<Vec<FrameResult>> {
    let reply = reply.trim();
    if reply.contains(NO_IMAGE_SENTINEL) {
        anyhow::bail!("OpenCode không thấy ảnh đính kèm cho lượt này");
    }
    let mut answer: serde_json::Map<String, Value> =
        super::json_parse::parse_json_object(reply)
            .and_then(|value| value.as_object().cloned())
            .context("OpenCode cần trả một đối tượng JSON F → text")?;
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
    Ok(results)
}

static BUNDLED_RUNTIME: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();

pub(crate) fn set_bundled_runtime(resource_dir: PathBuf) {
    match BUNDLED_RUNTIME.set(resource_dir.join("bin/opencode.exe")) {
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
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("bin/opencode.exe");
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

async fn request(
    dir: &Path,
    attachments: &[PathBuf],
    config: &Value,
    provider: &AiProvider,
    session: Option<&str>,
    prompt: &str,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
) -> Result<(Option<String>, Result<String>)> {
    let mut cmd = crate::process_util::tokio_cmd(executable()?);
    cmd.current_dir(dir)
        .env("OPENCODE_CONFIG_CONTENT", config.to_string())
        .env("OPENCODE_DISABLE_PROJECT_CONFIG", "1")
        .kill_on_drop(true)
        .args([
            "run",
            "--standalone",
            "--model",
            "mknarra/selected",
            "--format",
            "json",
        ]);
    for attachment in attachments {
        cmd.arg("--file").arg(attachment);
    }
    if let Some(id) = session {
        cmd.args(["--session", id]);
    } else {
        cmd.args(["--title", "MK Studio Narra"]);
    }
    cmd.stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let exchange = async {
        let mut child = cmd.spawn()?;
        let mut stdin = child.stdin.take().context("OpenCode không có stdin")?;
        stdin.write_all(prompt.as_bytes()).await?;
        drop(stdin);
        Ok::<_, anyhow::Error>(child.wait_with_output().await?)
    };
    let until_cancelled = async {
        loop {
            tokio::time::sleep(Duration::from_millis(250)).await;
            if cancel.is_some_and(|check| check()) {
                break;
            }
        }
    };
    let output = tokio::select! {
        // ponytail: 480s không đủ cho sheet 12 frame với prompt 4 khối; hub vẫn trả lời
        // nhưng OpenCode reasoning chậm. Nâng ngưỡng, giữ cancel/kill_on_drop để dừng sớm.
        result = tokio::time::timeout(Duration::from_secs(1200), exchange) => result.context("OpenCode hết thời gian chờ")?.context("Không chạy được OpenCode CLI")?,
        _ = until_cancelled => anyhow::bail!("Đã dừng Narra"),
    };
    let mut id = None;
    let mut body = String::new();
    let mut error = None;
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        let Ok(event) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if let Some(next) = event["sessionID"].as_str() {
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
    settings.narration_engine_v2.opencode_sheet_size.clamp(1, 12)
}

pub async fn run(
    manager: &Arc<ProjectManager>,
    project: &Project,
    frames: &[FrameRef],
    story_db: Option<&StoryDb>,
    cancel: Option<&(dyn Fn() -> bool + Send + Sync)>,
    on_batch: &(dyn Fn(&[FrameResult], bool) -> Result<()> + Send + Sync),
    on_step: Option<&(dyn Fn(usize, usize) + Send + Sync)>,
    settings: &(dyn Fn() -> AiSettings + Send + Sync),
) -> Result<()> {
    if frames.is_empty() {
        return Ok(());
    }
    let project_hash = format!("{:x}", Sha256::digest(project.project_id.as_bytes()));
    let dir = dirs::config_dir()
        .context("Thiếu thư mục cấu hình")?
        .join("mk-studio-v2/opencode-narra")
        .join(&project_hash);
    std::fs::create_dir_all(&dir)?;
    runtime_version().await?;
    let story = match project.story_id.as_deref() {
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
    let mut session = match story {
        Some((db, id)) => db.opencode_session(id)?,
        None => project.opencode_session_id.clone(),
    };
    let mut last_narration = String::new();
    let mut start = 0usize;
    while start < frames.len() {
        ensure!(!cancel.is_some_and(|check| check()), "Đã dừng Narra");
        let live = settings();
        // ponytail: mỗi call gồm 2 sheet; số ô mỗi sheet lấy từ setting, mặc định 6.
        let count = sheet_size(&live);
        let mut end = (start + 2 * count).min(frames.len());
        if let Some(gap) = frames[start..end]
            .windows(2)
            .position(|p| p[0].index + 1 != p[1].index)
        {
            end = start + gap + 1;
        }
        let batch = &frames[start..end];
        if let Some(progress) = on_step {
            progress(batch[0].index, batch[batch.len() - 1].index);
        }
        let paths: Vec<_> = batch
            .iter()
            .map(|frame| PathBuf::from(&frame.image_path))
            .collect();
        let scenes: Vec<_> = project
            .chapters
            .iter()
            .flat_map(|chapter| &chapter.scenes)
            .collect();
        let locks = batch
            .iter()
            .zip(&paths)
            .map(|(frame, path)| {
                locked_bubbles(
                    scenes
                        .get(frame.index)
                        .context("Frame không có trong project")?,
                    path,
                )
            })
            .collect::<Result<Vec<_>>>()?;
        let mut attachments = Vec::with_capacity(2);
        let mut ranges = Vec::with_capacity(2);
        for (sheet_index, sheet_paths) in paths.chunks(count).enumerate() {
            let first = sheet_index * count;
            let last = first + sheet_paths.len() - 1;
            let tag = format!("narra_{}_{}", &project_hash[..16], batch[first].index);
            let sheet_paths = sheet_paths.to_vec();
            attachments.push(
                tokio::task::spawn_blocking(move || {
                    super::vision_sheet::build_indexed_sheet(&sheet_paths, &tag)
                })
                .await??,
            );
            let keys = batch[first..=last]
                .iter()
                .map(|frame| format!("F{}", frame.index + 1))
                .collect::<Vec<_>>()
                .join(", ");
            ranges.push(format!(
                "Sheet {}: ô 1 đến {} lần lượt tương ứng {keys}.",
                sheet_index + 1,
                last - first + 1
            ));
        }
        let mut prompt = format!(
            "{NARRATION_SKILL}\n{OUTPUT_CONTRACT}\nKể tiếp từ các sheet vừa gửi.\n{}",
            ranges.join("\n")
        );
        for (frame, verified) in batch.iter().zip(&locks) {
            if let Some(bubbles) = verified {
                let lines: Vec<_> = bubbles.iter().map(|bubble| bubble.text.as_str()).collect();
                use std::fmt::Write as _;
                writeln!(
                    prompt,
                    "\nF{} có chữ đã đối chiếu, dùng làm nguồn: {}",
                    frame.index + 1,
                    json!(lines)
                )?;
            }
        }
        let mut error = anyhow!("Chưa có tier Narra hợp lệ trong Settings");
        let mut completed = None;
        for (tier_index, tier) in live.narration_engine_v2.analyst.tiers.iter().enumerate() {
            let Some(provider) = live
                .providers
                .iter()
                .find(|p| p.enabled && p.id == tier.provider_id && !p.base_url.trim().is_empty())
            else {
                continue;
            };
            if tier.model.trim().is_empty() {
                continue;
            }
            // ponytail: schema `provider` số ít + `options` đã được thử và hoạt động;
            // tắt reasoning để body trả về chỉ còn JSON, không dính token suy luận.
            let config = json!({
                "model":"mknarra/selected",
                "provider":{"mknarra":{"npm":"@ai-sdk/openai-compatible","name":provider.name,
                    "options":{"baseURL":provider.base_url,"apiKey":provider.api_key},
                    "models":{"selected":{"name":tier.model,"id":tier.model,
                        "options":{"reasoning":{"effort":"none"}}}}}}
            });
            let mut checked = Err(anyhow!("Chưa có phản hồi từ OpenCode"));
            let mut retry_reason = None;
            let mut include_seed = false;
            for attempt in 0..2 {
                log::info!(
                    "Narra OpenCode call: sheet {}-{} tier {} attempt {} model {}",
                    batch[0].index + 1,
                    batch[batch.len() - 1].index + 1,
                    tier_index,
                    attempt,
                    tier.model
                );
                let reminder;
                let turn_prompt = if attempt == 0 {
                    &prompt
                } else {
                    let reason = retry_reason
                        .as_deref()
                        .unwrap_or("Lượt trước chưa nhận được phản hồi dùng được từ OpenCode.");
                    let mut built = format!("{prompt}");
                    if include_seed && !last_narration.is_empty() {
                        built.push_str(&format!(
                            "\nĐã kể gần nhất (để nối mạch, không kể lại): {}",
                            cap_text(&last_narration, 700)
                        ));
                    }
                    built.push_str(&format!("\nLỗi lượt trước: {reason}\nTrả lại toàn bộ JSON F → text cho đúng các khung của lượt này."));
                    reminder = built;
                    &reminder
                };
                let request_result = request(
                    &dir,
                    &attachments,
                    &config,
                    provider,
                    session.as_deref(),
                    turn_prompt,
                    cancel,
                )
                .await;
                let (returned, response) = match request_result {
                    Ok(pair) => pair,
                    Err(err) => {
                        if err.to_string().contains("request body too large") {
                            if let Some((db, story_id)) = story {
                                db.clear_opencode_session(story_id)?;
                            } else {
                                manager.commit_job_update(project, |current| {
                                    current.opencode_session_id = None;
                                    Ok(())
                                })?;
                            }
                            session = None;
                            include_seed = true;
                            retry_reason = Some(err.to_string());
                            log::warn!(
                                "Sheet {}-{}: payload vượt giới hạn provider, reset session rồi thử lại",
                                batch[0].index + 1,
                                batch[batch.len() - 1].index + 1
                            );
                            continue;
                        }
                        return Err(err);
                    }
                };
                if session.is_none() {
                    if let Some(id) = returned {
                        match story {
                            Some((db, story_id)) => db.save_opencode_session(story_id, &id)?,
                            None => manager.commit_job_update(project, |current| {
                                current.opencode_session_id = Some(id.clone());
                                Ok(())
                            })?,
                        }
                        session = Some(id);
                    }
                }
                if let Err(err) = &response {
                    if err.to_string().contains("request body too large") {
                        if let Some((db, story_id)) = story {
                            db.clear_opencode_session(story_id)?;
                        } else {
                            manager.commit_job_update(project, |current| {
                                current.opencode_session_id = None;
                                Ok(())
                            })?;
                        }
                        session = None;
                        include_seed = true;
                        retry_reason = Some(err.to_string());
                        log::warn!(
                            "Sheet {}-{}: payload vượt giới hạn provider, reset session rồi thử lại",
                            batch[0].index + 1,
                            batch[batch.len() - 1].index + 1
                        );
                        continue;
                    }
                }
                checked = response.and_then(|answer| decode_frame_text(&answer, batch));
                retry_reason = checked.as_ref().err().map(|error| format!("{error:#}"));
                if checked.is_ok() || attempt == 1 {
                    break;
                }
                log::warn!(
                    "Sheet {}-{}: JSON không hợp lệ ({}), thử lại cùng tier",
                    batch[0].index + 1,
                    batch[batch.len() - 1].index + 1,
                    retry_reason.as_deref().unwrap_or("không rõ lỗi")
                );
            }
            match checked {
                Ok(mut results) => {
                    ensure!(session.is_some(), "OpenCode không trả session ID");
                    for frame in &mut results {
                        frame.writer_provider = provider.id.clone();
                        frame.writer_model = tier.model.clone();
                    }
                    completed = Some(results);
                    break;
                }
                Err(err) => error = err,
            }
        }
        let results = completed.with_context(|| {
            format!(
                "Sheet khung {}-{} chưa qua kiểm tra: {error:#}",
                batch[0].index + 1,
                batch[batch.len() - 1].index + 1
            )
        })?;
        if let Some(frame) = results
            .iter()
            .rev()
            .find(|frame| !frame.narration_text.trim().is_empty())
        {
            last_narration = frame.narration_text.clone();
        }
        for sheet in results.chunks(count) {
            on_batch(sheet, true)?;
        }
        start = end;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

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
}
