use mk_studio_lib::models::{AiProvider, NarrationEngineV2};
use mk_studio_lib::narration_v2::context_pack::StoryPromptContext;
use mk_studio_lib::narration_v2::types::FrameRef;
use mk_studio_lib::narration_v2::TwoCallNarrationEngine;
use std::path::Path;

#[tokio::test]
async fn test_real_project_narration_e2e() {
    let appdata = std::env::var("APPDATA").unwrap_or_default();
    let settings_path = format!("{}/mk-studio-v2/settings.json", appdata);
    if !Path::new(&settings_path).exists() {
        println!("Settings not found, skipping");
        return;
    }

    let settings_str = std::fs::read_to_string(&settings_path).unwrap();
    let settings: serde_json::Value = serde_json::from_str(&settings_str).unwrap();

    let ai_cfg = &settings["ai"];
    let providers: Vec<AiProvider> = serde_json::from_value(ai_cfg["providers"].clone()).unwrap_or_default();
    let v2_cfg: NarrationEngineV2 = serde_json::from_value(ai_cfg["narration_engine_v2"].clone()).unwrap_or_default();

    println!("Providers: {}", providers.len());
    for p in &providers {
        println!("Provider: {} ({}) enabled={}", p.name, p.base_url, p.enabled);
    }

    let engine = TwoCallNarrationEngine::new(
        String::new(),
        String::new(),
        "gemini-3.7-flash".to_string(),
        v2_cfg,
        providers,
    );

    let proj_path = std::env::var("MK_STUDIO_TEST_PROJECT")
        .unwrap_or_else(|_| "G:/My Drive/1.Manhua/5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!/project/full Nghịch Đồ Này Mới Không Phải Là Thánh Tử! 1-200.mk".to_string());
    if !Path::new(&proj_path).exists() {
        println!("Project file not found, skipping");
        return;
    }

    let proj_str = std::fs::read_to_string(proj_path).unwrap();
    let proj: serde_json::Value = serde_json::from_str(&proj_str).unwrap();
    let scenes = proj["chapters"][0]["scenes"].as_array().unwrap();

    // Lấy 10 frames đầu để test 2 batch (mỗi batch 5 frames)
    let frames: Vec<FrameRef> = scenes
        .iter()
        .take(3)
        .enumerate()
        .map(|(idx, s)| FrameRef {
            index: idx,
            image_path: s["image_path"].as_str().unwrap().to_string(),
        })
        .collect();

    println!("Testing {} frames with real AI engine...", frames.len());

    let prompt_ctx = StoryPromptContext {
        story_summary: "Tóm tắt: Nhân vật chính đang đột nhập môn phái.".to_string(),
        bible_digest: "Nhân vật chính: Sở Hưu (đệ tử ma đạo). Sư phụ: Thánh nữ.".to_string(),
        ..Default::default()
    };

    let results = engine
        .run(
            &frames,
            "test_story",
            0,
            &prompt_ctx,
            vec![],
            None,
            None,
            None,
            None,
        )
        .await;

    match results {
        Ok(res) => {
            println!("=== NARRATION RUN THÀNH CÔNG: {} frames ===", res.len());
            for r in &res {
                println!("Frame {}: {}", r.frame_index + 1, r.narration_text);
                let cleaned = mk_studio_lib::tts::TtsService::preprocess_text_for_tts(&r.narration_text);
                assert!(!cleaned.is_empty(), "Lời dẫn sau khi làm sạch không được rỗng");
                assert!(!cleaned.contains("**"), "Lời dẫn không được chứa markdown");
                assert!(!cleaned.contains("..."), "Lời dẫn không được chứa dấu ba chấm thô");
            }
            assert_eq!(res.len(), frames.len());
        }
        Err(e) => {
            panic!("Narration run thất bại: {}", e);
        }
    }
}
