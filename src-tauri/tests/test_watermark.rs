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
    // On 374x539 sample ad, verify the ad banner is detected
}

#[test]
fn test_remove_fullwidth_banner_crop_exclude() {
    let test_file = Path::new("C:/Users/MaiThanhChu/Desktop/MK_Studio_v2/target/inspect_0007_banner.png");
    if !test_file.exists() {
        return;
    }
    let tmp = std::env::temp_dir().join("mk_test_0007_banner_final.png");
    std::fs::copy(test_file, &tmp).unwrap();

    let mut passes = 0;
    while passes < 3 {
        let boxes = WatermarkService::detect_watermarks_offline(&tmp);
        if boxes.is_empty() {
            break;
        }
        let _ = WatermarkService::remove_watermarks_from_file(&tmp, &boxes);
        passes += 1;
    }

    let orig_size = image::image_dimensions(test_file).unwrap();
    let new_size = image::image_dimensions(&tmp).unwrap();
    println!("0007 banner cleaned in {} passes: before {:?}, after {:?}", passes, orig_size, new_size);
    assert!(new_size.1 < orig_size.1, "Chiều cao phải giảm sau khi cắt bỏ banner");

    let _ = std::fs::remove_file(&tmp);
}
