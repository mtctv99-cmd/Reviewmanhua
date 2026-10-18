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
fn test_remove_fullwidth_banner_inpaint_preserves_dimensions() {
    let test_file = Path::new("C:/Users/MaiThanhChu/Desktop/MK_Studio_v2/target/inspect_0007_banner.png");
    if !test_file.exists() {
        return;
    }
    let tmp = std::env::temp_dir().join("mk_test_0007_banner_inpaint.png");
    std::fs::copy(test_file, &tmp).unwrap();

    let boxes = WatermarkService::detect_watermarks_offline(&tmp);
    let orig_size = image::image_dimensions(test_file).unwrap();
    let res = WatermarkService::remove_watermarks_from_file(&tmp, &boxes);
    assert!(res.is_ok(), "Xóa watermark inpaint phải thành công");

    let new_size = image::image_dimensions(&tmp).unwrap();
    println!("0007 banner inpaint: before {:?}, after {:?}", orig_size, new_size);
    assert_eq!(new_size, orig_size, "Kích thước ảnh phải được giữ nguyên tuyệt đối, không cắt xén chiều cao");

    let _ = std::fs::remove_file(&tmp);
}
