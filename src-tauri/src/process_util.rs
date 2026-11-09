use std::collections::{HashMap, HashSet};
use std::ffi::OsStr;
use std::process::Command;
use std::sync::Mutex;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
#[cfg(windows)]
const BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x0000_4000;

/// Tạo std::process::Command có cờ ẩn hoàn toàn cửa sổ Console (CMD) trên Windows
pub fn std_cmd<S: AsRef<OsStr>>(program: S) -> Command {
    #[allow(unused_mut)]
    let mut cmd = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

/// Tạo std::process::Command chạy ngầm với độ ưu tiên thấp (Below Normal)
/// và giới hạn số luồng CPU của các thư viện tính toán (ONNX, OpenCV, OpenMP, MKL)
/// giúp tránh nghẽn CPU (100%), không gây giật lag giao diện người dùng.
pub fn std_cmd_background<S: AsRef<OsStr>>(program: S) -> Command {
    #[allow(unused_mut)]
    let mut cmd = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS);
    }
    cmd.env("OMP_NUM_THREADS", "2")
        .env("ONNXRUNTIME_NUM_THREADS", "2")
        .env("OPENBLAS_NUM_THREADS", "2")
        .env("MKL_NUM_THREADS", "2")
        .env("VECLIB_MAXIMUM_THREADS", "2")
        .env("NUMEXPR_NUM_THREADS", "2")
        .env("OPENCV_FORBID_OPENCL", "1")
        .env("OPENCV_THREAD_COUNT", "2");
    cmd
}

/// Tạo tokio::process::Command có cờ ẩn hoàn toàn cửa sổ Console (CMD) trên Windows
pub fn tokio_cmd<S: AsRef<OsStr>>(program: S) -> tokio::process::Command {
    #[allow(unused_mut)]
    let mut cmd = tokio::process::Command::new(program);
    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

/// Diệt toàn bộ cây tiến trình (process tree) theo PID
pub fn kill_process_tree(pid: u32) {
    if pid == 0 {
        return;
    }
    #[cfg(windows)]
    {
        let _ = std_cmd("taskkill")
            .args(["/F", "/T", "/PID", &pid.to_string()])
            .spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std_cmd("kill").args(["-9", &format!("-{}", pid)]).spawn();
    }
}

/// Quản lý tập trung các tiến trình con FFmpeg/FFprobe gắn với từng Job ID.
/// Cho phép hủy tức thì khi user bấm Cancel hoặc khi app đóng cửa sổ.
#[derive(Debug, Default)]
pub struct ProcessRegistry {
    job_pids: Mutex<HashMap<String, HashSet<u32>>>,
}

impl ProcessRegistry {
    pub fn new() -> Self {
        Self {
            job_pids: Mutex::new(HashMap::new()),
        }
    }

    pub fn register(&self, job_id: &str, pid: u32) {
        if let Ok(mut map) = self.job_pids.lock() {
            map.entry(job_id.to_string())
                .or_insert_with(HashSet::new)
                .insert(pid);
        }
    }

    pub fn unregister(&self, job_id: &str, pid: u32) {
        if let Ok(mut map) = self.job_pids.lock() {
            if let Some(set) = map.get_mut(job_id) {
                set.remove(&pid);
                if set.is_empty() {
                    map.remove(job_id);
                }
            }
        }
    }

    pub fn clear_job(&self, job_id: &str) {
        if let Ok(mut map) = self.job_pids.lock() {
            map.remove(job_id);
        }
    }

    pub fn kill_job_processes(&self, job_id: &str) {
        let pids = if let Ok(mut map) = self.job_pids.lock() {
            map.remove(job_id)
        } else {
            None
        };

        if let Some(pids) = pids {
            for pid in pids {
                log::info!(
                    "ProcessRegistry: Diệt cây tiến trình cho job '{}': PID {}",
                    job_id,
                    pid
                );
                kill_process_tree(pid);
            }
        }
    }

    pub fn kill_all(&self) {
        let all_pids = if let Ok(mut map) = self.job_pids.lock() {
            let mut list = Vec::new();
            for (_job_id, pids) in map.drain() {
                list.extend(pids);
            }
            list
        } else {
            Vec::new()
        };

        for pid in all_pids {
            log::info!(
                "ProcessRegistry: Diệt tiến trình khi thoát app: PID {}",
                pid
            );
            kill_process_tree(pid);
        }
    }
}
