use crate::models::SystemCapabilities;
use std::process::Command;

pub struct SystemProbe;

impl SystemProbe {
    pub fn probe_system(ffmpeg_bin: &str) -> SystemCapabilities {
        let logical_cores = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(4);

        let ram_gb = Self::probe_ram_gb();

        let (ffmpeg_found, ffmpeg_version, encoders) = Self::probe_ffmpeg(ffmpeg_bin);

        SystemCapabilities {
            cpu_logical_cores: logical_cores,
            ram_gb,
            available_encoders: encoders,
            ffmpeg_found,
            ffmpeg_version,
        }
    }

    fn probe_ram_gb() -> f32 {
        #[cfg(target_os = "windows")]
        {
            unsafe {
                use std::mem;
                #[repr(C)]
                struct MEMORYSTATUSEX {
                    dw_length: u32,
                    dw_memory_load: u32,
                    ull_total_phys: u64,
                    ull_avail_phys: u64,
                    ull_total_page_file: u64,
                    ull_avail_page_file: u64,
                    ull_total_virtual: u64,
                    ull_avail_virtual: u64,
                    ull_avail_extended_virtual: u64,
                }

                extern "system" {
                    fn GlobalMemoryStatusEx(lp_memory_status: *mut MEMORYSTATUSEX) -> i32;
                }

                let mut stat: MEMORYSTATUSEX = mem::zeroed();
                stat.dw_length = mem::size_of::<MEMORYSTATUSEX>() as u32;
                if GlobalMemoryStatusEx(&mut stat) != 0 {
                    return (stat.ull_total_phys as f32) / (1024.0 * 1024.0 * 1024.0);
                }
            }
            16.0
        }
        #[cfg(not(target_os = "windows"))]
        {
            16.0
        }
    }

    fn probe_ffmpeg(ffmpeg_bin: &str) -> (bool, String, Vec<String>) {
        let version_output = Command::new(ffmpeg_bin)
            .arg("-version")
            .output();

        match version_output {
            Ok(out) if out.status.success() => {
                let text = String::from_utf8_lossy(&out.stdout);
                let version = text
                    .lines()
                    .next()
                    .unwrap_or("unknown")
                    .to_string();

                let mut encoders = Vec::new();
                if let Ok(enc_out) = Command::new(ffmpeg_bin)
                    .args(["-hide_banner", "-encoders"])
                    .output()
                {
                    let enc_text = String::from_utf8_lossy(&enc_out.stdout);
                    if enc_text.contains("h264_nvenc") {
                        encoders.push("h264_nvenc (NVIDIA NVENC)".to_string());
                    }
                    if enc_text.contains("h264_qsv") {
                        encoders.push("h264_qsv (Intel QuickSync)".to_string());
                    }
                    if enc_text.contains("h264_amf") {
                        encoders.push("h264_amf (AMD AMF)".to_string());
                    }
                }
                encoders.push("libx264 (CPU)".to_string());

                (true, version, encoders)
            }
            _ => (false, String::new(), vec!["libx264 (CPU)".to_string()]),
        }
    }

    pub fn detect_best_encoder(ffmpeg_bin: &str, preferred: &str) -> String {
        if preferred != "auto" && Self::encoder_available(ffmpeg_bin, preferred) {
            return preferred.to_string();
        }

        let fallback_order = ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"];
        for enc in &fallback_order {
            if Self::encoder_available(ffmpeg_bin, enc) {
                return enc.to_string();
            }
        }

        "libx264".to_string()
    }

    fn encoder_available(ffmpeg_bin: &str, encoder: &str) -> bool {
        if encoder == "libx264" {
            return true;
        }

        if let Ok(status) = Command::new(ffmpeg_bin)
            .args([
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=s=64x64:d=0.04",
                "-c:v",
                encoder,
                "-f",
                "null",
                "-",
            ])
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
        {
            status.success()
        } else {
            false
        }
    }
}
