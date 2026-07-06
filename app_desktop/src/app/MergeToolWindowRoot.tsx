import { useEffect, useState, useCallback } from "react";
import { X, Plus, Trash, VideoCamera } from "@phosphor-icons/react";
import { Button, Spinner, showToast } from "../components/ui";
import { fetchJson, requireDesktopBridge } from "../api/client";
import type { ApiResponse } from "../api/types";
import { iconSize, iconWeight } from "../components/ui";

interface JobResponse {
  id: string;
  status: string;
  progress: number;
  error?: string;
}

export function MergeToolWindowRoot() {
  const [inputFiles, setInputFiles] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);

  useEffect(() => {
    document.documentElement.classList.add("crop-tool-window");
    const prev = document.title;
    document.title = "Ghép video · MK Studio";
    return () => {
      document.documentElement.classList.remove("crop-tool-window");
      document.title = prev;
    };
  }, []);

  const handleAddVideos = useCallback(async () => {
    try {
      const desktop = requireDesktopBridge("Ghép video");
      const resp = await desktop.browseFiles({
        filters: [{ name: "Video", extensions: ["mp4", "mkv", "avi", "mov"] }],
        multiple: true,
      });
      if (resp.ok && resp.paths?.length) {
        setInputFiles((prev) => [...prev, ...resp.paths]);
      }
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Không chọn được file.");
    }
  }, []);

  const handleDelete = useCallback((index: number) => {
    setInputFiles((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const handleMerge = useCallback(async () => {
    if (inputFiles.length < 2) {
      showToast.error("Vui lòng thêm ít nhất 2 video để ghép.");
      return;
    }
    setBusy(true);
    setProgress(10);
    try {
      const firstFile = inputFiles[0];
      const lastSlash = Math.max(firstFile.lastIndexOf("/"), firstFile.lastIndexOf("\\"));
      if (lastSlash === -1) throw new Error("Đường dẫn file video đầu tiên không hợp lệ.");
      const outputDir = firstFile.substring(0, lastSlash);
      const sep = firstFile.includes("\\") ? "\\" : "/";
      const outputFile = `${outputDir}${sep}merged_output.mp4`;
      const response = await fetchJson<ApiResponse<JobResponse>>("/tools/merge-videos/run", {
        method: "POST",
        body: JSON.stringify({ payload: { input_files: inputFiles, output_file: outputFile } }),
      });
      if (!response.ok || !response.data?.id) throw new Error("Không khởi tạo được tác vụ.");
      const jobId = response.data.id;
      const pollInterval = setInterval(async () => {
        try {
          const jobResponse = await fetchJson<ApiResponse<JobResponse>>(`/jobs/${jobId}`);
          if (jobResponse.ok && jobResponse.data) {
            setProgress(jobResponse.data.progress || 0);
            if (jobResponse.data.status === "completed") {
              clearInterval(pollInterval);
              showToast.success("Ghép video thành công!");
              setBusy(false);
            } else if (jobResponse.data.status === "failed") {
              clearInterval(pollInterval);
              showToast.error(jobResponse.data.error || "Ghép video thất bại.");
              setBusy(false);
            }
          }
        } catch {
          clearInterval(pollInterval);
          showToast.error("Lỗi kiểm tra tiến trình.");
          setBusy(false);
        }
      }, 500);
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Ghép video thất bại.");
      setBusy(false);
    }
  }, [inputFiles]);

  const getFileName = (path: string) => {
    const lastSlash = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
    return lastSlash !== -1 ? path.substring(lastSlash + 1) : path;
  };

  return (
    <div className="modal-content modern-popup download-crop-modal download-crop-modal--tool download-crop-modal--standalone-window">
      <div className="download-crop-shell download-crop-shell--dense" style={{ padding: "14px 16px" }}>
        <div className="download-crop-header download-crop-header--toolbar">
          <h2 id="merge-modal-title" style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "15px", margin: 0 }}>
            <VideoCamera size={16} weight="fill" /> Ghép video
          </h2>
          <button type="button" className="close-btn close-btn--compact" onClick={() => window.close()} aria-label="Đóng">
            <X size={iconSize.md} weight={iconWeight.regular} />
          </button>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "12px", paddingTop: "10px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontSize: "13px", color: "var(--text-secondary)" }}>Thêm video muốn ghép nối tiếp:</span>
            <Button variant="secondary" size="sm" onClick={handleAddVideos} disabled={busy} style={{ display: "flex", alignItems: "center", gap: "6px" }}>
              <Plus size={14} /> Thêm
            </Button>
          </div>

          <div className="merge-file-list" style={{ border: "1px solid var(--border-default)", borderRadius: "var(--radius-sm)", minHeight: "180px", background: "var(--bg-app)", padding: "8px", display: "flex", flexDirection: "column", gap: "6px" }}>
            {inputFiles.length === 0 ? (
              <div style={{ display: "flex", justifyContent: "center", alignItems: "center", height: "180px", color: "var(--text-muted)", fontSize: "13px" }}>
                Danh sách trống
              </div>
            ) : inputFiles.map((file, idx) => (
              <div key={idx} className="merge-file-row" style={{ display: "flex", alignItems: "center", padding: "6px 10px", background: "var(--bg-elevated)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border-default)", gap: "8px" }}>
                <span style={{ flex: 1, textOverflow: "ellipsis", overflow: "hidden", whiteSpace: "nowrap", fontSize: "13px" }}>
                  {getFileName(file)}
                </span>
                <button className="crop-left-toolbar-btn" onClick={() => handleDelete(idx)} disabled={busy} style={{ width: "28px", height: "28px" }}>
                  <Trash size={12} />
                </button>
              </div>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", justifyContent: "flex-end", gap: "10px", paddingTop: "12px", borderTop: "1px solid var(--border-default)" }}>
          {busy && (
            <div style={{ display: "flex", alignItems: "center", gap: "8px", marginRight: "auto", fontSize: "13px", color: "var(--text-muted)" }}>
              <Spinner size={16} /> Đang ghép ({progress}%)
            </div>
          )}
          <Button variant="ghost" onClick={() => window.close()} disabled={busy}>Đóng</Button>
          <Button className="crop-left-toolbar-btn btn-export" onClick={handleMerge} disabled={busy || inputFiles.length < 2} style={{ height: "36px", padding: "0 18px", fontSize: "13px" }}>
            Ghép video
          </Button>
        </div>
      </div>
    </div>
  );
}
