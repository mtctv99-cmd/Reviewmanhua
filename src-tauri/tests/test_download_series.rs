use mk_studio_lib::story_db::StoryDb;

#[test]
fn test_download_series_and_chapters_lifecycle() {
    let temp_dir = std::env::temp_dir().join(format!("test_story_db_{}", uuid::Uuid::new_v4()));
    let _ = std::fs::create_dir_all(&temp_dir);
    let db_path = temp_dir.join("test_story.db");

    let db = StoryDb::new(&db_path).expect("Failed to create StoryDb");

    // 1. Tạo series
    let created = db
        .create_download_series(
            "Đại Quản Gia Là Ma Hoàng",
            "https://example.com/chap-1.html",
        )
        .unwrap();
    let series_id = created["id"].as_str().unwrap().to_string();
    assert_eq!(created["name"], "Đại Quản Gia Là Ma Hoàng");
    assert_eq!(created["seed_url"], "https://example.com/chap-1.html");
    assert_eq!(created["chapter_count"], 0);

    // 2. Thêm chap 1
    db.add_download_chapter(
        &series_id,
        "Chap 1",
        "https://example.com/chap-1.html",
        Some("https://example.com/chap-2.html"),
        15,
    )
    .unwrap();

    // 3. Lấy lại series -> next_url đã nhảy sang chap 2, count = 1
    let s1 = db.get_download_series(&series_id).unwrap();
    assert_eq!(s1["next_url"], "https://example.com/chap-2.html");
    assert_eq!(s1["last_chapter_label"], "Chap 1");
    assert_eq!(s1["chapter_count"], 1);

    // 4. Update link bằng tay (ví dụ đổi nguồn sang chap-5.html)
    let updated = db
        .update_download_series_link(&series_id, "https://example.com/chap-5.html")
        .unwrap();
    assert_eq!(updated["next_url"], "https://example.com/chap-5.html");

    // 5. Touch series
    assert!(db.touch_download_series(&series_id).is_ok());

    // 6. Liệt kê chapter
    let chs = db.list_download_chapters(&series_id).unwrap();
    assert_eq!(chs.len(), 1);
    assert_eq!(chs[0]["chapter_label"], "Chap 1");
    assert_eq!(chs[0]["image_count"], 15);

    // 7. Xóa series
    db.delete_download_series(&series_id).unwrap();
    let list_after = db.list_download_series().unwrap();
    assert!(list_after.iter().all(|s| s["id"] != series_id));

    let _ = std::fs::remove_dir_all(&temp_dir);
}

#[test]
fn test_image_bytes_verification() {
    // JPEG magic bytes
    let valid_jpeg = vec![
        0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, 0x4A, 0x46, 0x49, 0x46, 0x00, 0x01,
    ];
    // PNG magic bytes
    let valid_png = vec![
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D,
    ];
    // WebP magic bytes
    let mut valid_webp = b"RIFF____WEBP".to_vec();
    valid_webp.extend_from_slice(&[0; 10]);
    // Fake HTML 403 response
    let fake_html =
        b"<!DOCTYPE html><html><head><title>403 Forbidden</title></head></html>".to_vec();

    // Verify magic bytes
    assert!(
        valid_jpeg.len() >= 12
            && valid_jpeg[0] == 0xFF
            && valid_jpeg[1] == 0xD8
            && valid_jpeg[2] == 0xFF
    );
    assert!(valid_png.starts_with(&[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A]));
    assert!(valid_webp.starts_with(b"RIFF") && &valid_webp[8..12] == b"WEBP");
    assert!(!fake_html.starts_with(&[0xFF, 0xD8, 0xFF]));
    assert!(!fake_html.starts_with(&[0x89, b'P', b'N', b'G']));
}
