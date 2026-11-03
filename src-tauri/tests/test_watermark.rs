use mk_studio_lib::watermark_service::WatermarkService;
use std::path::Path;

#[test]
fn test_inpaint_0081_banner() {
    let test_file =
        Path::new("C:/Users/MaiThanhChu/Desktop/MK_Studio_v2/target/inspect_0081_f358.png");
    if !test_file.exists() {
        return;
    }
    let tmp = Path::new("C:/Users/MaiThanhChu/Desktop/MK_Studio_v2/target/rust_inpaint_0081.png");
    let _ = std::fs::copy(test_file, tmp);

    let boxes = WatermarkService::detect_watermarks_offline(tmp);
    println!("Detected boxes for inspect_0081_f358.png: {:?}", boxes);
    let _ = WatermarkService::remove_watermarks_from_file(tmp, &boxes);
}

#[test]
fn test_detect_0112_banner() {
    let p = Path::new(
        "G:/My Drive/1.Manhua/3.Ta Trời Sinh Là Nhân Vật Phản Diện/rawimage/340-390/0112.jpg",
    );
    if !p.exists() {
        return;
    }
    let boxes = WatermarkService::detect_watermarks_offline(p);
    println!("Detected boxes for 0112.jpg: {:?}", boxes);
    // Phải phát hiện được banner ở khoảng y=1240..1460 (norm ~ 100..120)
    assert!(
        boxes.iter().any(|b| b[0] >= 90 && b[0] <= 130),
        "Phải bắt được banner quảng cáo trên 0112.jpg"
    );
}

#[test]
fn test_remove_fullwidth_banner_inpaint_preserves_dimensions() {
    let test_file =
        Path::new("C:/Users/MaiThanhChu/Desktop/MK_Studio_v2/target/inspect_0007_banner.png");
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
    println!(
        "0007 banner inpaint: before {:?}, after {:?}",
        orig_size, new_size
    );
    assert_eq!(
        new_size, orig_size,
        "Kích thước ảnh phải được giữ nguyên tuyệt đối, không cắt xén chiều cao"
    );

    let _ = std::fs::remove_file(&tmp);
}
