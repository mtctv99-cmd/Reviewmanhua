use mk_studio_lib::ffmpeg_locator::FfmpegLocator;
use std::path::Path;

#[test]
fn test_detect_working_encoder() {
    let candidates = [
        "bin/ffmpeg.exe",
        "../bin/ffmpeg.exe",
        "src-tauri/bin/ffmpeg.exe",
        "bin/ffmpeg",
        "../bin/ffmpeg",
    ];

    let ffmpeg_bin = candidates
        .iter()
        .map(Path::new)
        .find(|p| p.exists())
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(FfmpegLocator::locate_ffmpeg);

    if !Path::new(&ffmpeg_bin).exists() {
        println!("ffmpeg not found, skipping");
        return;
    }

    println!("Testing with ffmpeg: {}", ffmpeg_bin);
    let detected = FfmpegLocator::detect_best_encoder(&ffmpeg_bin, "auto");
    println!("Detected encoder: {}", detected);

    // Encoder được phát hiện phải thực sự chạy được trên máy (exit code 0)
    let status = std::process::Command::new(&ffmpeg_bin)
        .args([
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=s=64x64:d=0.04",
            "-c:v",
            &detected,
            "-f",
            "null",
            "-",
        ])
        .status()
        .expect("Thực thi ffmpeg thất bại");

    assert!(
        status.success(),
        "Encoder '{}' được chọn nhưng không chạy được!",
        detected
    );
    assert_ne!(
        detected, "h264_nvenc",
        "h264_nvenc không nên được chọn vì driver không tương thích!"
    );
}
