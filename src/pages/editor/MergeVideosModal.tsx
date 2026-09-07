import { useState, useCallback, useEffect } from "react";
import { createPortal } from "react-dom";
import { X, Plus, Trash, VideoCamera } from "@phosphor-icons/react";
import { Button, Modal, Spinner, showToast } from "../../components/ui";
import { fetchJson, requireDesktopBridge } from "../../api/client";
import type { ApiResponse } from "../../api/types";

interface MergeVideosModalProps {
  open: boolean;
  onClose: () => void;
}

interface JobResponse {
  id: string;
  status: string;
  progress: number;
  message?: string;
  error?: string;
}

export function MergeVideosModal({ open, onClose }: MergeVideosModalProps) {
  const [inputFiles, setInputFiles] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);

  useEffect(() => {
    if (open) {
      setInputFiles([]);
      setBusy(false);
      setProgress(0);
    }
  }, [open]);

  const handleAddVideos = useCallback(async () => {
    try {
      const desktop = requireDesktopBridge("Ghép video");
      const resp = await desktop.browseFiles({
        filters: [{ name: "Video", extensions: ["mp4", "mkv", "avi", "mov"] }],
        multiple: true,
      });

      if (resp.ok && resp.paths && resp.paths.length > 0) {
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
      // Auto-resolve output path to the same directory as the first input file
      const firstFile = inputFiles[0];
      const lastSlash = Math.max(firstFile.lastIndexOf("/"), firstFile.lastIndexOf("\\"));
      if (lastSlash === -1) {
        throw new Error("Đường dẫn file video đầu tiên không hợp lệ.");
      }
      const outputDir = firstFile.substring(0, lastSlash);
      const separator = firstFile.includes("\\") ? "\\" : "/";
      const timestamp = new Date().toISOString().replace(/[-:T.]/g, "").slice(0, 14);
      let outputFile = `${outputDir}${separator}merged_${timestamp}.mp4`;

      // Nếu chỉ có 1 tên hoặc không trùng lặp, dùng merged_output_timestamp để không bao giờ ghi đè lên chính input
      if (inputFiles.includes(outputFile)) {
        outputFile = `${outputDir}${separator}merged_${Date.now()}.mp4`;
      }

      const response = await fetchJson<ApiResponse<JobResponse>>("/tools/merge-videos/run", {
        method: "POST",
        body: JSON.stringify({
          payload: {
            input_files: inputFiles,
            output_file: outputFile,
          },
        }),
      });

      if (!response.ok || !response.data?.id) {
        throw new Error("Không khởi tạo được tác vụ ghép video.");
      }

      const jobId = response.data.id;

      // Poll job status
      const pollInterval = setInterval(async () => {
        try {
          const jobResponse = await fetchJson<ApiResponse<JobResponse>>(`/jobs/${jobId}`);
          if (jobResponse.ok && jobResponse.data) {
            const status = jobResponse.data.status;
            setProgress(jobResponse.data.progress || 0);

            if (status === "completed") {
              clearInterval(pollInterval);
              showToast.success("Ghép video thành công!");
              setBusy(false);
              onClose();
            } else if (status === "failed") {
              clearInterval(pollInterval);
              showToast.error(jobResponse.data.message || jobResponse.data.error || "Tác vụ ghép video thất bại.");
              setBusy(false);
            }
          }
        } catch (err) {
          clearInterval(pollInterval);
          showToast.error("Lỗi khi kiểm tra tiến trình ghép.");
          setBusy(false);
        }
      }, 500);
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Ghép video thất bại.");
      setBusy(false);
    }
  }, [inputFiles, onClose]);

  const getFileName = (path: string) => {
    const lastSlash = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
    return lastSlash !== -1 ? path.substring(lastSlash + 1) : path;
  };

  const modalPortalHost = typeof document !== "undefined" ? document.getElementById("modal-portal") : null;

  if (!open || !modalPortalHost) {
    return null;
  }

  return createPortal(
    <Modal open={open} onClose={onClose} panelClassName="ai-settings-popup">
      <div className="modal-header">
        <h2 style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <VideoCamera size={18} weight="fill" />
          Ghép video
        </h2>
        <button className="close-btn modal-close" onClick={onClose} disabled={busy}>
          <X size={14} weight="regular" />
        </button>
      </div>

      <div className="modal-body" style={{ display: "flex", flexDirection: "column", gap: "16px", minHeight: "250px", maxHeight: "400px", overflowY: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span style={{ fontSize: "13px", color: "var(--color-text-muted)" }}>Thêm các video muốn ghép nối tiếp:</span>
          <Button variant="secondary" size="sm" onClick={handleAddVideos} disabled={busy} style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <Plus size={14} /> Thêm
          </Button>
        </div>

        <div style={{ border: "1px solid var(--color-border-card)", borderRadius: "6px", minHeight: "150px", backgroundColor: "var(--color-bg-sidebar)", padding: "8px", display: "flex", flexDirection: "column", gap: "6px" }}>
          {inputFiles.length === 0 ? (
            <div style={{ display: "flex", justifyContent: "center", alignItems: "center", height: "150px", color: "var(--color-text-muted)", fontSize: "13px" }}>
              Danh sách trống
            </div>
          ) : (
            inputFiles.map((file, idx) => (
              <div key={idx} style={{ display: "flex", alignItems: "center", padding: "6px 10px", backgroundColor: "var(--color-bg-card)", borderRadius: "4px", border: "1px solid var(--color-border-item)", gap: "8px" }}>
                <span style={{ flex: 1, textOverflow: "ellipsis", overflow: "hidden", whiteSpace: "nowrap", fontSize: "13px" }}>
                  {getFileName(file)}
                </span>
                <Button variant="ghost" size="sm" onClick={() => handleDelete(idx)} disabled={busy} style={{ padding: "4px", color: "var(--color-text-error)" }}>
                  <Trash size={14} />
                </Button>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="modal-footer" style={{ display: "flex", justifyContent: "flex-end", gap: "10px", padding: "16px 24px", borderTop: "1px solid var(--color-border-card)" }}>
        {busy && (
          <div style={{ display: "flex", alignItems: "center", gap: "8px", marginRight: "auto", fontSize: "13px", color: "var(--color-text-muted)" }}>
            <Spinner size={16} />
            Đang ghép ({progress}%)
          </div>
        )}
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Đóng
        </Button>
        <Button variant="primary" onClick={handleMerge} disabled={busy || inputFiles.length < 2}>
          Ghép video
        </Button>
      </div>
    </Modal>,
    modalPortalHost
  );
}
