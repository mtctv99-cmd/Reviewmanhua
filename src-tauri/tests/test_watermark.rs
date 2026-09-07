use mk_studio_lib::watermark_service::WatermarkService;
use std::path::Path;

#[test]
fn test_inpaint_watermark() {
    let test_file = Path::new("C:/Users/MaiThanhChu/Downloads/test/image/test_clean_0005.jpg");
    if !test_file.exists() {
        return;
    }
    // Box logo của 0005.jpg: [ymin, xmin, ymax, xmax] = [888, 19, 975, 245]
    let boxes = vec![[888u32, 19u32, 975u32, 245u32]];
    let res = WatermarkService::remove_watermarks_from_file(test_file, &boxes);
    assert!(res.is_ok(), "Xóa watermark thành công");
}
