use mk_studio_lib::ai_vision_crop_service::AiVisionCropService;
use mk_studio_lib::image_workflow::DownloadCropFile;
use mk_studio_lib::narration_v2::router::TierTarget;
use std::path::Path;

#[tokio::test]
async fn test_ai_crop_batch_evaluation() {
    // AI Vision cần provider hợp lệ; không gọi API ngoài trong bộ test mặc định.
    if std::env::var("MK_STUDIO_RUN_AI_CROP_TEST").as_deref() != Ok("1") {
        println!("MK_STUDIO_RUN_AI_CROP_TEST=1 chưa bật; bỏ qua kiểm thử API AI Vision");
        return;
    }

    let manifest_dir = std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR chưa được đặt");
    let fixture = Path::new(&manifest_dir).join("assets/crop/crop_reference_guide.jpg");
    if !fixture.is_file() {
        println!("Không tìm thấy fixture {:?}; bỏ qua", fixture);
        return;
    }

    let img = image::open(&fixture).expect("Không đọc được fixture ảnh crop");
    let stitched_height = img.height();
    let files = vec![DownloadCropFile {
        index: 0,
        name: fixture.file_name().unwrap_or_default().to_string_lossy().to_string(),
        path: fixture.to_string_lossy().to_string(),
        asset_url: String::new(),
        width: img.width(),
        height: img.height(),
    }];

    let api_key = std::env::var("MK_STUDIO_AI_CROP_API_KEY")
        .expect("Đặt MK_STUDIO_AI_CROP_API_KEY để bật kiểm thử AI Vision");
    let base_url = std::env::var("MK_STUDIO_AI_CROP_BASE_URL")
        .expect("Đặt MK_STUDIO_AI_CROP_BASE_URL để bật kiểm thử AI Vision");
    let model = std::env::var("MK_STUDIO_AI_CROP_MODEL")
        .expect("Đặt MK_STUDIO_AI_CROP_MODEL để bật kiểm thử AI Vision");
    let fallback_model = std::env::var("MK_STUDIO_AI_CROP_FALLBACK_MODEL").unwrap_or_else(|_| model.clone());
    let targets = vec![
        TierTarget {
            provider_id: String::new(),
            label: format!("primary/{model}"),
            base_url: base_url.clone(),
            api_key: api_key.clone(),
            model,
        },
        TierTarget {
            provider_id: String::new(),
            label: format!("fallback/{fallback_model}"),
            base_url,
            api_key,
            model: fallback_model,
        },
    ];

    let service = AiVisionCropService::new_with_targets(targets);
    let started = std::time::Instant::now();
    let result = service
        .analyze_comic_strips_ai_vision(&files, stitched_height, None, "test_eval_fixture")
        .await;

    match result {
        Ok((cuts, confidences, reasons, exclusions)) => {
            println!(
                "Fixture analyzed in {:.1}s; cuts={}, exclusions={}",
                started.elapsed().as_secs_f64(),
                cuts.len(),
                exclusions.len()
            );
            assert_eq!(cuts.len(), confidences.len());
            assert_eq!(cuts.len(), reasons.len());
        }
        Err(error) => panic!("LỖI PHÂN TÍCH AI: {:?}", error),
    }
}
