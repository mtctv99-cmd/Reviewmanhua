//! HTTP provider + engine + real SQLite + durable callbacks. The mock controls
//! evidence, making memory learning/rewind assertions deterministic.
use super::*;
use crate::models::{AiProvider, NarrationEngineV2, NarrationTier};
use crate::narration_v2::context_pack::StoryPromptContext;
use crate::story_db::StoryDb;
use std::sync::{Arc, Mutex};

#[tokio::test]
async fn live_story_memory_reaches_next_batch_fallback_chapter_and_rewind() {
    use axum::{routing::post, Json, Router};
    let observed = Arc::new(Mutex::new(Vec::<(String, usize, String)>::new()));
    let seen = observed.clone();
    let app=Router::new().route("/chat/completions",post(move|Json(body):Json<serde_json::Value>|{
        let seen=seen.clone();async move{
            let model=body["model"].as_str().unwrap().to_string();let messages=body["messages"].to_string();
            // Không còn trạm Writer riêng: fallback dùng cùng model Vision.
            let vision=messages.contains("=== PHÂN TÍCH");
            let fid:usize=if vision && messages.contains("CONTACT SHEET") { regex::Regex::new(r"F(\d+)").unwrap().captures_iter(&messages).last().and_then(|c| c[1].parse().ok()).unwrap_or(0) } else if vision { let tail=messages.split("Frame ").last().unwrap(); tail.chars().take_while(|c|c.is_ascii_digit()).collect::<String>().parse().unwrap() } else { let tail=messages.split("### FRAME ").last().unwrap(); tail.chars().take_while(|c|c.is_ascii_digit()).collect::<String>().parse().unwrap() };
            seen.lock().unwrap().push((model.clone(),fid,messages.clone()));
            let content=if vision {
                serde_json::json!({"frames":[{"frame_index":fid,"visual_event":"Cao Dương trao túi cho bạn rồi rời đi","location":"sân trường","characters":[{"id":"boy","name":"Cao Dương","confidence":0.95,"appearance":"áo xanh cổ trắng mang túi vải đỏ"}],"ocr":[{"text":"Cao Dương","translated_vi":"Cao Dương","type":"dialogue","speaker_id":"boy"}]}],"arc":{},"memory_updates":[{"kind":"fact","key":"chiếc túi","value":"trao túi","source_frame":fid,"source_quote":"trao túi","confidence":0.95}]})
            }else if model=="broken" {serde_json::json!({"frames":[]})}
            else {serde_json::json!({"frames":[{"frame_index":fid,"beats":[{"k":"p","t":"Cao Dương trao túi rồi rời đi."},{"k":"q","i":0}]}]})};
            Json(serde_json::json!({"choices":[{"message":{"content":content.to_string()}}]}))
        }
    }));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let root = std::env::temp_dir().join(format!("story-memory-e2e-{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(&root).unwrap();
    let image = root.join("frame.png");
    image::RgbImage::new(16, 16).save(&image).unwrap();
    let db = Arc::new(StoryDb::new(&root.join("story.db")).unwrap());
    let story = db.create_story("E2E").unwrap();
    db.add_story_memory(
        &story.id,
        "Không tự gọi người tóc đen là main",
        "general",
        &[],
    )
    .unwrap();
    let mut cfg = NarrationEngineV2::default();
    cfg.batch_size = 1;
    cfg.vision_sheet = false;
    cfg.analyst.tiers = vec![NarrationTier {
        provider_id: "mock".into(),
        model: "vision".into(),
    }];
    let providers = vec![AiProvider {
        id: "mock".into(),
        name: "Mock".into(),
        base_url: url.clone(),
        api_key: "test".into(),
        enabled: true,
    }];
    let frames = (0..2)
        .map(|index| FrameRef {
            index,
            image_path: image.to_string_lossy().into(),
        })
        .collect::<Vec<_>>();
    let create = |pid: &str| {
        TwoCallNarrationEngine::new(
            "test".into(),
            url.clone(),
            "writer".into(),
            cfg.clone(),
            providers.clone(),
        )
        .without_qc()
        .with_story_store(Some(db.clone()), Some(&story.id), pid)
        .with_source_images(vec![image.to_string_lossy().into()])
    };
    let saved = Arc::new(Mutex::new(Vec::<FrameResult>::new()));
    let saved_callback = saved.clone();
    let done = move |results: &[FrameResult], _tts_ready: bool| {
        saved_callback.lock().unwrap().extend_from_slice(results);
        Ok(())
    };
    let results = create("A")
        .run(
            &frames,
            &story.id,
            1,
            &StoryPromptContext::default(),
            vec![],
            None,
            Some(&done),
            None,
            None,
            None,
        )
        .await
        .unwrap();
    assert_eq!(results.len(), 2);
    assert_eq!(saved.lock().unwrap().len(), 2);
    assert_eq!(results[1].writer_model, "vision");
    assert!(results[1].memory_revision > 0);
    let snapshot = db
        .story_memory_snapshot(&story.id, Some("A"), None)
        .unwrap();
    assert!(snapshot.entities.iter().any(|e| e.name == "Cao Dương"));
    assert!(snapshot.facts.iter().any(|f| f.key == "chiếc túi"));
    assert!(!snapshot.facts.iter().any(|f| f.key == "father"));
    assert!(snapshot.session_revisions.values().any(|r| *r > 0));
    let messages = observed.lock().unwrap().clone();
    let second = messages
        .iter()
        .find(|(_, i, text)| *i == 1 && text.contains("TRI THỨC CÓ NGUỒN"))
        .unwrap();
    assert!(second.2.contains("Không tự gọi người tóc đen"));
    assert!(second.2.contains("TRI THỨC CÓ NGUỒN"));
    assert!(second.2.contains("chiếc túi"));
    db.set_project_predecessor(&story.id, "B", Some("A"))
        .unwrap();
    let chapter = create("B")
        .run(
            &frames[..1],
            &story.id,
            2,
            &StoryPromptContext::default(),
            vec![],
            None,
            None,
            None,
            None,
            None,
        )
        .await
        .unwrap();
    assert!(chapter[0].memory_revision > 0);
    // User confirmation stays authoritative even when subsequent Vision differs.
    let entity = snapshot
        .entities
        .iter()
        .find(|e| e.name == "Cao Dương")
        .unwrap();
    db.review_story_memory(
        &story.id,
        &serde_json::json!({"kind":"entity","key":entity.id,"value":"Cao Dương chuẩn"}),
    )
    .unwrap();
    assert!(db
        .story_memory_snapshot(&story.id, Some("A"), None)
        .unwrap()
        .entities
        .iter()
        .any(|e| e.name == "Cao Dương chuẩn" && e.user_locked));
    // Rewind without future learned facts in the prompt, keeping user facts.
    observed.lock().unwrap().clear();
    create("A")
        .run(
            &frames[..1],
            &story.id,
            1,
            &StoryPromptContext::default(),
            vec![],
            None,
            None,
            None,
            None,
            None,
        )
        .await
        .unwrap();
    let first_vision = observed
        .lock()
        .unwrap()
        .iter()
        .find(|(m, _, _)| m == "vision")
        .unwrap()
        .2
        .clone();
    assert!(!first_vision.contains("chiếc túi ="));
    assert!(first_vision.contains("Không tự gọi người tóc đen"));
    server.abort();
}
