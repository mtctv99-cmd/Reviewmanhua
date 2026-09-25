use mk_studio_lib::ai_vision_crop_service::AiVisionCropService;
use mk_studio_lib::image_workflow::{DownloadCropFile, ImageWorkflowService};

#[test]
fn test_crop_pipeline_synthetic_images() {
    let temp_dir = std::env::temp_dir().join(format!("test_crop_pipeline_{}", uuid::Uuid::new_v4()));
    let out_dir = temp_dir.join("output_slices");
    std::fs::create_dir_all(&temp_dir).unwrap();
    std::fs::create_dir_all(&out_dir).unwrap();

    // Tạo 3 ảnh strip tổng hợp:
    // Ảnh 1: 800x600 (nửa trên đỏ, nửa dưới trắng)
    // Ảnh 2: 800x800 (nền trắng tinh = dead space)
    // Ảnh 3: 800x600 (nửa trên xanh dương, nửa dưới vàng)
    let p1 = temp_dir.join("0001.jpg");
    let mut img1 = image::RgbImage::new(800, 600);
    for y in 0..300 {
        for x in 0..800 {
            img1.put_pixel(x, y, image::Rgb([255, 0, 0]));
        }
    }
    for y in 300..600 {
        for x in 0..800 {
            img1.put_pixel(x, y, image::Rgb([255, 255, 255]));
        }
    }
    img1.save_with_format(&p1, image::ImageFormat::Jpeg).unwrap();

    let p2 = temp_dir.join("0002.jpg");
    let mut img2 = image::RgbImage::new(800, 800);
    for y in 0..800 {
        for x in 0..800 {
            img2.put_pixel(x, y, image::Rgb([255, 255, 255]));
        }
    }
    img2.save_with_format(&p2, image::ImageFormat::Jpeg).unwrap();

    let p3 = temp_dir.join("0003.jpg");
    let mut img3 = image::RgbImage::new(800, 600);
    for y in 0..300 {
        for x in 0..800 {
            img3.put_pixel(x, y, image::Rgb([0, 0, 255]));
        }
    }
    for y in 300..600 {
        for x in 0..800 {
            img3.put_pixel(x, y, image::Rgb([255, 255, 0]));
        }
    }
    img3.save_with_format(&p3, image::ImageFormat::Jpeg).unwrap();

    let files = vec![
        DownloadCropFile {
            index: 0,
            name: "0001.jpg".to_string(),
            path: p1.to_string_lossy().to_string(),
            asset_url: String::new(),
            width: 800,
            height: 600,
        },
        DownloadCropFile {
            index: 1,
            name: "0002.jpg".to_string(),
            path: p2.to_string_lossy().to_string(),
            asset_url: String::new(),
            width: 800,
            height: 800,
        },
        DownloadCropFile {
            index: 2,
            name: "0003.jpg".to_string(),
            path: p3.to_string_lossy().to_string(),
            asset_url: String::new(),
            width: 800,
            height: 600,
        },
    ];

    let total_h = 600 + 800 + 600; // 2000px

    // 1. Kiểm thử phát hiện dead spaces và gutters
    let (dead_zones, is_dead_row) =
        AiVisionCropService::detect_dead_spaces_and_whiskers(&files, total_h);

    assert_eq!(is_dead_row.len(), total_h as usize);
    // Vùng trắng từ Y=300 đến Y=1400 (300px cuối ảnh 1 + 800px ảnh 2) phải được phát hiện
    assert!(!dead_zones.is_empty(), "Phải phát hiện được dead zone màu trắng");
    println!("Dead zones detected: {:?}", dead_zones);

    // 2. Kiểm thử cắt lát bằng execute_crop_slices_with_callback
    // Cắt tại Y=400 (trong ảnh 1), Y=1000 (trong ảnh 2), Y=1600 (trong ảnh 3)
    let cuts = vec![400.0, 1000.0, 1600.0];
    let excluded_sections = vec![1]; // Loại bỏ đoạn từ 400 đến 1000

    let callback = |idx: usize, path: &std::path::Path| {
        println!("Frame ready: idx={}, path={:?}", idx, path);
    };

    let result = ImageWorkflowService::execute_crop_slices_with_callback(
        "ffmpeg",
        &files,
        &cuts,
        &excluded_sections,
        &out_dir,
        Some(&callback),
    );

    assert!(result.is_ok(), "Quá trình cắt slice phải thành công");
    let frames = result.unwrap();

    // 4 sections tổng cộng (0..400, 400..1000, 1000..1600, 1600..2000), bỏ section 1 -> còn 3 frames
    assert_eq!(frames.len(), 3, "Số frame thu được phải là 3 (đã bỏ 1 section)");

    for (i, f) in frames.iter().enumerate() {
        assert!(f.path.exists(), "File frame phải tồn tại trên ổ cứng");
        let dims = image::image_dimensions(&f.path).expect("File frame phải đọc được dimension");
        assert_eq!(dims.0, 800, "Chiều rộng phải khớp");
        println!("Frame {:02}: {}x{}px at {:?}", i + 1, dims.0, dims.1, f.path);
    }

    // Dọn dẹp
    let _ = std::fs::remove_dir_all(&temp_dir);
}
