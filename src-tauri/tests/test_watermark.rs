use mk_studio_lib::watermark_service::WatermarkService;
use std::path::Path;

#[test]
fn test_detect_mid_page_ad_banner() {
    let test_file = Path::new("C:/Users/MaiThanhChu/.zcode/cli/image-cache/sess_955dbb89-40e6-4c99-bb52-92c059eaecbf/image-9cc8a36e2e1525e152f5775976b4e42f.png");
    if !test_file.exists() {
        return;
    }
    let boxes = WatermarkService::detect_watermarks_offline(test_file);
    println!("Detected offline boxes for sample ad: {:?}", boxes);
    assert!(!boxes.is_empty(), "Phải phát hiện được banner quảng cáo giữa trang");
}

#[test]
fn test_remove_fullwidth_banner_crop_exclude() {
    let test_file = Path::new("C:/Users/MaiThanhChu/.zcode/cli/image-cache/sess_955dbb89-40e6-4c99-bb52-92c059eaecbf/image-9cc8a36e2e1525e152f5775976b4e42f.png");
    if !test_file.exists() {
        return;
    }
    let tmp = std::env::temp_dir().join("mk_test_ad_crop_exclude.png");
    std::fs::copy(test_file, &tmp).unwrap();

    let boxes = WatermarkService::detect_watermarks_offline(&tmp);
    assert!(!boxes.is_empty());

    let orig_size = image::image_dimensions(&tmp).unwrap();
    let res = WatermarkService::remove_watermarks_from_file(&tmp, &boxes);
    assert!(res.is_ok(), "Xóa banner phải thành công");

    let new_size = image::image_dimensions(&tmp).unwrap();
    assert!(new_size.1 < orig_size.1, "Chiều cao phải giảm sau crop-exclude");

    let _ = std::fs::remove_file(&tmp);
}

#[test]
fn test_scan_clean_manga_van_co() {
    let dir = Path::new("G:/My Drive/1.Manhua/14.Vạn Cổ Tối Cường Tông/image/250-300");
    if !dir.exists() {
        return;
    }
    for name in &["0001.jpg", "0002.jpg", "0003.jpg"] {
        let p = dir.join(name);
        if p.exists() {
            let boxes = WatermarkService::detect_watermarks_offline(&p);
            let mid_banners: Vec<_> = boxes.iter().filter(|b| b[0] > 100 && b[2] < 900).collect();
            assert!(mid_banners.is_empty(), "Không được nhận nhầm tranh manga thành banner quảng cáo trên {}", name);
        }
    }
}
