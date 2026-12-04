#![cfg(feature = "legacy-narra-bench")]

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
    let providers: Vec<AiProvider> =
        serde_json::from_value(ai_cfg["providers"].clone()).unwrap_or_default();
    if !providers
        .iter()
        .any(|p| p.id == "server_hub_cloud" && p.enabled)
    {
        println!("server_hub_cloud provider not configured, skipping");
        return;
    }

    println!("Providers: {}", providers.len());
    for p in &providers {
        println!(
            "Provider: {} ({}) enabled={}",
            p.name, p.base_url, p.enabled
        );
    }

    let v2_cfg: NarrationEngineV2 =
        serde_json::from_value(ai_cfg["narration_engine_v2"].clone()).unwrap_or_default();

    let engine = TwoCallNarrationEngine::new(
        String::new(),
        String::new(),
        "gemini-3.8-flash".to_string(),
        v2_cfg,
        providers,
    );

    let candidates = [
        std::env::var("MK_STUDIO_TEST_PROJECT").unwrap_or_default(),
        "G:/My Drive/1.Manhua/6. Bắt Đầu Thức Tỉnh Quái Thú Chi Vương/pro/6. Bắt Đầu Thức Tỉnh Quái Thú Chi Vương.mk".to_string(),
        "G:/My Drive/1.Manhua/2. Chuyển chức! Pháp sư tử linh!/2. Chuyển chức! Pháp sư tử linh!.mk".to_string(),
    ];

    let mut valid_proj_path = None;
    for cand in &candidates {
        if !cand.is_empty() && Path::new(cand).exists() {
            valid_proj_path = Some(cand.clone());
            break;
        }
    }

    let base_dir = std::env::var("CARGO_MANIFEST_DIR")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|_| std::path::PathBuf::from("."));
    let root_dir = base_dir.parent().unwrap_or(&base_dir);
    let test_dir = root_dir.join("test_output/narration_e2e");
    let _ = std::fs::create_dir_all(&test_dir);

    let frames: Vec<FrameRef> = if let Some(ref proj_path) = valid_proj_path {
        println!("Using project for narration e2e test: {}", proj_path);
        let proj_str = std::fs::read_to_string(proj_path).unwrap();
        let proj: serde_json::Value = serde_json::from_str(&proj_str).unwrap();
        let scenes = proj["chapters"][0]["scenes"].as_array().unwrap();

        scenes
            .iter()
            .take(2)
            .enumerate()
            .map(|(idx, s)| FrameRef {
                index: idx,
                image_path: s["image_path"].as_str().unwrap().to_string(),
            })
            .collect()
    } else {
        println!(
            "No candidate project file found, creating synthetic comic frames for e2e test..."
        );
        let mut syn_frames = Vec::new();
        for i in 0..2usize {
            let p = test_dir.join(format!("syn_comic_frame_{}.jpg", i));
            let img = image::RgbImage::from_fn(800, 1200, |x, y| {
                let r = ((x / 3 + (i as u32) * 40) % 256) as u8;
                let g = ((y / 3 + (i as u32) * 60) % 256) as u8;
                image::Rgb([r, g, 200])
            });
            img.save(&p).unwrap();
            syn_frames.push(FrameRef {
                index: i,
                image_path: p.to_string_lossy().to_string(),
            });
        }
        syn_frames
    };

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
            None,
        )
        .await;

    match results {
        Ok(res) => {
            println!("=== NARRATION RUN THÀNH CÔNG: {} frames ===", res.len());
            for r in &res {
                println!("Frame {}: {}", r.frame_index + 1, r.narration_text);
                let cleaned =
                    mk_studio_lib::tts::TtsService::preprocess_text_for_tts(&r.narration_text);
                assert!(
                    !cleaned.is_empty(),
                    "Lời dẫn sau khi làm sạch không được rỗng"
                );
                assert!(!cleaned.contains("**"), "Lời dẫn không được chứa markdown");
                assert!(
                    !cleaned.contains("..."),
                    "Lời dẫn không được chứa dấu ba chấm thô"
                );
            }
            assert_eq!(res.len(), frames.len());
        }
        Err(e) => {
            panic!("Narration run thất bại: {}", e);
        }
    }
}
