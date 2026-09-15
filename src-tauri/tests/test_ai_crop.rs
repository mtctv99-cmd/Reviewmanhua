use mk_studio_lib::ai_vision_crop_service::AiVisionCropService;
use mk_studio_lib::image_workflow::DownloadCropFile;
use mk_studio_lib::narration_v2::router::TierTarget;
use std::path::Path;

#[tokio::test]
async fn test_ai_crop_batch_evaluation() {
    // 1. Thử nạp từ session 29bd92ffc21a4ee0b6f72c120a8c8819 (30 ảnh thật từ Manhua)
    let session_file = Path::new("C:/Users/MaiThanhChu/AppData/Roaming/mk-studio-v2/data/tool_sessions/download_crop/session_29bd92ffc21a4ee0b6f72c120a8c8819/session.json");
    
    let mut files: Vec<DownloadCropFile> = Vec::new();
    let mut stitched_height = 0u32;

    if session_file.exists() {
        if let Ok(content) = std::fs::read_to_string(session_file) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&content) {
                if let Some(arr) = v["downloaded_files"].as_array() {
                    // Lấy 30 ảnh đầu tiên
                    for (idx, item) in arr.iter().take(30).enumerate() {
                        let path_str = item["path"].as_str().unwrap_or_default();
                        let p = Path::new(path_str);
                        if p.exists() {
                            let w = item["width"].as_u64().unwrap_or(900) as u32;
                            let h = item["height"].as_u64().unwrap_or(700) as u32;
                            files.push(DownloadCropFile {
                                index: idx,
                                name: item["name"].as_str().unwrap_or_default().to_string(),
                                path: path_str.to_string(),
                                asset_url: String::new(),
                                width: w,
                                height: h,
                            });
                            stitched_height += h;
                        }
                    }
                }
            }
        }
    }

    // Fallback nếu không có file G drive
    if files.is_empty() {
        let folder = Path::new("C:/Users/MaiThanhChu/Downloads/test/image");
        if folder.exists() {
            let entries = std::fs::read_dir(folder).unwrap();
            let mut file_paths = Vec::new();
            for entry in entries.flatten() {
                let p = entry.path();
                if let Some(ext) = p.extension() {
                    let ext_str = ext.to_string_lossy().to_lowercase();
                    if ext_str == "webp" || ext_str == "jpg" || ext_str == "png" {
                        file_paths.push(p);
                    }
                }
            }
            file_paths.sort();
            for (idx, p) in file_paths.iter().take(20).enumerate() {
                if let Ok(img) = image::open(p) {
                    let (w, h) = (img.width(), img.height());
                    files.push(DownloadCropFile {
                        index: idx,
                        name: p.file_name().unwrap_or_default().to_string_lossy().to_string(),
                        path: p.to_string_lossy().to_string(),
                        asset_url: String::new(),
                        width: w,
                        height: h,
                    });
                    stitched_height += h;
                }
            }
        }
    }

    println!("\n========================================================");
    println!(" BẮT ĐẦU TEST AI VISION CROP TRÊN {} ẢNH THỰC TẾ", files.len());
    println!(" Tổng chiều cao dải ảnh: {} px", stitched_height);
    println!("========================================================");

    for (i, f) in files.iter().enumerate() {
        println!("  Ảnh {:02}: {:<12} ({}x{}px) -> lũy kế Y: {}px", i + 1, f.name, f.width, f.height, files.iter().take(i + 1).map(|x| x.height).sum::<u32>());
    }

    let targets = vec![
        TierTarget {
            label: "primary/gemini-1.5-flash".to_string(),
            base_url: "https://gemini.maika.sbs/v1".to_string(),
            api_key: "dummy".to_string(),
            model: "gemini-1.5-flash".to_string(),
        },
        TierTarget {
            label: "fallback/gemini-3.7-flash".to_string(),
            base_url: "https://gemini.maika.sbs/v1".to_string(),
            api_key: "dummy".to_string(),
            model: "gemini-3.7-flash".to_string(),
        },
    ];

    let service = AiVisionCropService::new_with_targets(targets);
    let start_time = std::time::Instant::now();
    let result = service.analyze_comic_strips_ai_vision(&files, stitched_height, None, "test_eval_30").await;
    let elapsed = start_time.elapsed();

    match result {
        Ok((cuts, confs, reasons, excls)) => {
            println!("\n========================================================");
            println!(" KẾT QUẢ PHÂN TÍCH AI VISION (Thời gian: {:.1}s)", elapsed.as_secs_f64());
            println!("========================================================");
            println!("Số đường cắt tìm được: {}", cuts.len());
            for i in 0..cuts.len() {
                println!("  [Dao {:02}] Y = {:>5.0}px | Độ tin cậy: {:>4.0}% | Lý do: {}", i + 1, cuts[i], confs[i] * 100.0, reasons[i]);
            }

            println!("\nSố vùng loại trừ (đánh dấu bỏ): {}", excls.len());
            for (i, ex) in excls.iter().enumerate() {
                let s = ex["start"].as_u64().unwrap_or(0);
                let e = ex["end"].as_u64().unwrap_or(0);
                println!("  [Vùng bỏ {:02}] Từ {:>5}px -> {:>5}px (Dài {:>4}px)", i + 1, s, e, e - s);
            }

            // Tính toán từng khúc (Storyboard Frame) sinh ra
            println!("\n========================================================");
            println!(" DANH SÁCH STORYBOARD FRAMES TẠO THÀNH:");
            println!("========================================================");
            let mut points = vec![0.0f64];
            points.extend_from_slice(&cuts);
            points.push(stitched_height as f64);

            let mut valid_count = 0;
            let mut excluded_count = 0;
            let mut max_frame_h = 0.0f64;

            for i in 0..points.len() - 1 {
                let start_y = points[i];
                let end_y = points[i + 1];
                let frame_h = end_y - start_y;

                // Kiểm tra xem khúc này có bị loại trừ không (được backend đánh dấu trong excls)
                let is_excluded = excls.iter().any(|ex| {
                    let es = ex["start"].as_f64().unwrap_or(0.0);
                    let ee = ex["end"].as_f64().unwrap_or(0.0);
                    start_y >= es - 5.0 && end_y <= ee + 5.0
                });

                let status_label = if is_excluded {
                    excluded_count += 1;
                    "❌ [LOẠI BỎ] (Quá ngắn hoặc khoảng trống)"
                } else if frame_h <= 1800.0 {
                    valid_count += 1;
                    max_frame_h = max_frame_h.max(frame_h);
                    "✅ [HOÀN HẢO 16:9]"
                } else if frame_h <= 2200.0 {
                    valid_count += 1;
                    max_frame_h = max_frame_h.max(frame_h);
                    "⚠️  [HƠI DÀI NHƯNG ĐẠT CHUẨN]"
                } else {
                    valid_count += 1;
                    max_frame_h = max_frame_h.max(frame_h);
                    "🚨 [QUÁ DÀI - CẦN CHIA TIẾP]"
                };

                println!("  Frame {:02}: {:>5.0}px -> {:>5.0}px (Cao {:>4.0}px) -> {}", i + 1, start_y, end_y, frame_h, status_label);
            }

            println!("\n--- ĐÁNH GIÁ CHẤT LƯỢNG CỦA AI ---");
            println!("  Tổng số Frame thu được: {}", points.len() - 1);
            println!("  Số Frame hợp lệ (giữ lại làm video): {}", valid_count);
            println!("  Số khúc bị loại bỏ: {}", excluded_count);
            println!("  Chiều cao Frame lớn nhất: {:.0}px", max_frame_h);
            assert!(max_frame_h <= 2600.0, "Không có frame nào vượt quá ngưỡng an toàn cực đại");
        }
        Err(e) => {
            panic!("LỖI PHÂN TÍCH AI: {:?}", e);
        }
    }
}
