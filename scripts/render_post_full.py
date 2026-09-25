import subprocess
import os
import sys
import time
import re
import ctypes
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Ngăn Windows Sleep / Standby trong lúc đang render hậu kỳ video 43 tiếng
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040

def prevent_sleep():
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
        )
        print("Đã bật cờ chống Sleep Windows (SetThreadExecutionState).")
    except Exception as e:
        print(f"Không thể đặt cờ chống sleep: {e}")

def allow_sleep():
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        print("Đã giải phóng cờ chống Sleep Windows.")
    except Exception as e:
        print(f"Lỗi giải phóng cờ chống sleep: {e}")

def format_sec(secs):
    secs = int(secs)
    h = secs // 3600
    m = (secs % 3600) // 60
    s = secs % 60
    return f"{h:02d}:{m:02d}:{s:02d}"

def main():
    base_dir = Path(r"C:\Users\MaiThanhChu\Desktop\MK_Studio_v2")
    ffmpeg_bin = base_dir / "bin" / "ffmpeg.exe"
    
    input_mp4 = Path(r"G:\My Drive\1.Manhua\2. Chuyển chức! Pháp sư tử linh!\render\2. Chuyển chức! Pháp sư tử linh!\concat_raw.mp4")
    logo_path = Path(r"G:\My Drive\YTB\ISEKAI.png")
    border_path = base_dir / "src-tauri" / "assets" / "borders" / "border_neon_flush_edge.png"
    overlay_path = base_dir / "src-tauri" / "assets" / "overlays" / "overlay_bubbles_greenscreen.mp4"
    
    render_dir = Path(r"G:\My Drive\1.Manhua\2. Chuyển chức! Pháp sư tử linh!\render")
    tmp_output = render_dir / "2. Chuyển chức! Pháp sư tử linh!.full_effects_tmp.mp4"
    final_output = render_dir / "2. Chuyển chức! Pháp sư tử linh!.mp4"
    log_file = render_dir / "post_processing_progress.log"

    if not input_mp4.exists():
        print(f"Lỗi: Không tìm thấy input {input_mp4}")
        sys.exit(1)

    print(f"Bắt đầu quá trình Hậu kỳ Full Hiệu ứng cho video 42.8 tiếng:")
    print(f" - Input: {input_mp4}")
    print(f" - Tạm: {tmp_output}")
    print(f" - Đích: {final_output}")
    print(f" - Log: {log_file}")

    if tmp_output.exists():
        try:
            tmp_output.unlink()
        except Exception:
            pass

    prevent_sleep()

    total_duration = 154078.33  # 42h 47m 58s
    # Khi speed 1.1x, duration video đầu ra sẽ là ~ 140071s (38h 54m 31s)
    output_duration = total_duration / 1.1

    filter_complex = (
        "[0:v]setpts=PTS/1.1000[v_spd];"
        "[1:v]scale=128:-2[logo];"
        "[v_spd][logo]overlay=main_w-overlay_w-16:16[vout];"
        "[vout]hflip,crop=iw*0.92:ih*0.92:iw*0.04:ih*0.04,scale=1280:720,noise=alls=18:allf=t+u,"
        "eq=contrast=1.12:brightness=0.02:saturation=1.22:gamma=1.06,hue=h=5:s=1.05,vignette=PI/3[vac];"
        "[vac]drawtext=fontfile='C\\:/Windows/Fonts/arial.ttf':text='@maikastudio':fontsize=24:"
        "fontcolor=white@0.30:borderw=1:bordercolor=black@0.15:"
        "x='mod(floor(t/1.5)*379,w-tw-80)+40':y='mod(floor(t/1.5)*233,h-th-80)+40'[vwm];"
        "[3:v]setpts=PTS/1.2000,chromakey=0x2bbf80:0.12:0.06,despill=green,scale=1280:720[v_ovl_proc];"
        "[vwm][v_ovl_proc]overlay=0:0:shortest=1[v_after_ovl];"
        "[2:v]scale=1280:720[scaled_border];"
        "[v_after_ovl][scaled_border]overlay=0:0[vbrd];"
        "[0:a]atempo=1.1[aout]"
    )

    cmd = [
        str(ffmpeg_bin),
        "-y",
        "-nostdin",
        "-i", str(input_mp4),
        "-i", str(logo_path),
        "-i", str(border_path),
        "-stream_loop", "-1", "-i", str(overlay_path),
        "-filter_complex", filter_complex,
        "-map", "[vbrd]",
        "-map", "[aout]",
        "-c:v", "h264_qsv",
        "-b:v", "1500k",
        "-pix_fmt", "nv12",
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "48000",
        "-movflags", "+faststart",
        str(tmp_output)
    ]

    start_time = time.time()
    last_log_time = 0

    with open(log_file, "w", encoding="utf-8") as lf:
        lf.write(f"=== BẮT ĐẦU HẬU KỲ FULL HIỆU ỨNG LÁCH BẢN QUYỀN ===\n")
        lf.write(f"Thời gian bắt đầu: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        lf.write(f"Độ dài video gốc: {format_sec(total_duration)} (42.8 tiếng)\n")
        lf.write(f"Tốc độ phát: 1.1x -> Độ dài video sau khi tăng tốc: {format_sec(output_duration)}\n\n")

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        bufsize=1,
        universal_newlines=False
    )

    time_pattern = re.compile(rb"time=([0-9:.]+)")
    speed_pattern = re.compile(rb"speed=\s*([0-9.]+)x")

    buffer = bytearray()
    current_cur_sec = 0.0

    try:
        while True:
            char = process.stderr.read(1)
            if not char:
                if process.poll() is not None:
                    break
                continue

            if char in (b'\r', b'\n'):
                line = bytes(buffer)
                buffer.clear()

                time_match = time_pattern.search(line)
                speed_match = speed_pattern.search(line)

                if time_match:
                    time_str = time_match.group(1).decode("utf-8", errors="ignore")
                    parts = time_str.split(":")
                    if len(parts) == 3:
                        try:
                            h = float(parts[0])
                            m = float(parts[1])
                            s = float(parts[2])
                            current_cur_sec = h * 3600.0 + m * 60.0 + s
                        except ValueError:
                            pass

                now = time.time()
                if now - last_log_time >= 5.0 and current_cur_sec > 0:
                    last_log_time = now
                    pct = min(99.9, (current_cur_sec / output_duration) * 100.0)
                    speed_str = speed_match.group(1).decode("utf-8", errors="ignore") if speed_match else "?"
                    elapsed = now - start_time
                    remaining_sec = (output_duration - current_cur_sec) / (float(speed_str) if speed_str != "?" and float(speed_str) > 0 else 3.5)
                    
                    status_line = (
                        f"[{time.strftime('%H:%M:%S')}] Tiến độ: {pct:.2f}% | "
                        f"Đã xử lý: {format_sec(current_cur_sec)} / {format_sec(output_duration)} | "
                        f"Tốc độ: {speed_str}x | "
                        f"Đã chạy: {format_sec(elapsed)} | "
                        f"Dự kiến còn: {format_sec(remaining_sec)}\n"
                    )
                    sys.stdout.write(status_line)
                    sys.stdout.flush()

                    with open(log_file, "a", encoding="utf-8") as lf:
                        lf.write(status_line)

            else:
                buffer.extend(char)

    finally:
        allow_sleep()

    rc = process.wait()
    if rc == 0 and tmp_output.exists() and tmp_output.stat().st_size > 1024 * 1024:
        print("\n🎉 Hậu kỳ hoàn tất thành công 100%!")
        print(f"Đang đổi tên atomic: {tmp_output.name} -> {final_output.name}")
        try:
            if final_output.exists():
                final_output.unlink()
            tmp_output.rename(final_output)
            print(f"✅ File hoàn chỉnh sẵn sàng: {final_output} ({final_output.stat().st_size / (1024**3):.2f} GB)")
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"\n=== HOÀN TẤT THÀNH CÔNG LÚC {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        except Exception as e:
            print(f"Lỗi khi đổi tên file: {e}")
    else:
        print(f"\n❌ FFmpeg thoát với mã lỗi {rc}.")
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"\n=== THẤT BẠI VỚI MÃ LỖI {rc} ===\n")

if __name__ == "__main__":
    main()
