import { useState, useCallback, useEffect } from "react";
import { createPortal } from "react-dom";
import { X, Plus, Trash, ArrowUp, ArrowDown, VideoCamera, FolderOpen, Spinner } from "@phosphor-icons/react";
import { Button, Modal, iconSize, iconWeight, showToast } from "../../components/ui";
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
  error?: string;
}

export function MergeVideosModal({ open, onClose }: MergeVideosModalProps) {
  const [inputFiles, setInputFiles] = useState<string[]>([]);
  const [outputDir, setOutputDir] = useState<string>("");
  const [outputFileName, setOutputFileName] = useState<string>("output_merged.mp4");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  // Clear state when modal opens
  useEffect(() => {
    if (open) {
      setInputFiles([]);
      setOutputDir("");
      setOutputFileName("output_merged.mp4");
      setBusy(false);
      setStatus("");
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
        setInputFiles((prev) => {
          const next = [...prev, ...resp.paths];
          // Set outputDir to the directory of the first file if not already set
          if (!outputDir && resp.paths[0]) {
            const lastSlash = Math.max(resp.paths[0].lastIndexOf("/"), resp.paths[0].lastIndexOf("\\"));
            if (lastSlash !== -1) {
              setOutputDir(resp.paths[0].substring(0, lastSlash));
            }
          }
          return next;
        });
      }
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Không chọn được file.");
    }
  }, [outputDir]);

  const handleBrowseOutputDir = useCallback(async () => {
    try {
      const desktop = requireDesktopBridge("Chọn thư mục lưu");
      const resp = await desktop.browseDirectory();
      if (resp.ok && resp.path) {
        setOutputDir(resp.path);
      }
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Không chọn được thư mục.");
    }
  }, []);

  const handleMoveUp = useCallback((index: number) => {
    if (index === 0) return;
    setInputFiles((prev) => {
      const next = [...prev];
      const temp = next[index];
      next[index] = next[index - 1];
      next[index - 1] = temp;
      return next;
    });
  }, []);

  const handleMoveDown = useCallback((index: number) => {
    setInputFiles((prev) => {
      if (index === prev.length - 1) return prev;
      const next = [...prev];
      const temp = next[index];
      next[index] = next[index + 1];
      next[index + 1] = temp;
      return next;
    });
  }, []);

  const handleDelete = useCallback((index: number) => {
    setInputFiles((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const handleMerge = useCallback(async () => {
    if (inputFiles.length < 2) {
      showToast.error("Vui lòng thêm ít nhất 2 video để ghép.");
      return;
    }
    if (!outputDir) {
      showToast.error("Vui lòng chọn thư mục lưu kết quả.");
      return;
    }
    if (!outputFileName.trim()) {
      showToast.error("Vui lòng nhập tên file kết quả.");
      return;
    }

    setBusy(true);
    setStatus("Đang gửi yêu cầu ghép video...");

    try {
      const separator = outputDir.includes("\\") ? "\\" : "/";
      const outputFile = `${outputDir}${separator}${outputFileName.trim()}`;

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
      setStatus("Đang ghép video...");

      // Poll job status
      const pollInterval = setInterval(async () => {
        try {
          const jobResponse = await fetchJson<ApiResponse<JobResponse>>(`/jobs/${jobId}`);
          if (jobResponse.ok && jobResponse.data) {
            const status = jobResponse.data.status;
            if (status === "completed") {
              clearInterval(pollInterval);
              showToast.success("Ghép video thành công!");
              setBusy(false);
              onClose();
            } else if (status === "failed") {
              clearInterval(pollInterval);
              showToast.error(jobResponse.data.error || "Tác vụ ghép video thất bại.");
              setBusy(false);
            }
          }
        } catch (err) {
          clearInterval(pollInterval);
          showToast.error("Lỗi khi kiểm tra trạng thái tác vụ.");
          setBusy(false);
        }
      }, 500);
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : "Ghép video thất bại.");
      setBusy(false);
    }
  }, [inputFiles, outputDir, outputFileName, onClose]);

  // Helper to extract file name from path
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
          <VideoCamera size={iconSize} weight={iconWeight} />
          Ghép nối video
        </h2>
        <button className="close-btn modal-close" onClick={onClose} disabled={busy}>
          <X size={14} weight="regular" />
        </button>
      </div>

      <div className="modal-body" style={{ display: "flex", flexDirection: "column", gap: "16px", minHeight: "350px", maxHeight: "500px", overflowY: "auto" }}>
        <p style={{ fontSize: "13px", color: "var(--color-text-muted)" }}>
          Công cụ này giúp bạn ghép nối tiếp nhiều file video đã được xuất (render) trước đó thành một video dài duy nhất mà không làm giảm chất lượng hình ảnh.
        </p>

        <div className="form-group" style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <label style={{ fontWeight: "bold", fontSize: "13px" }}>Danh sách video ghép nối:</label>
            <Button variant="secondary" size="sm" onClick={handleAddVideos} disabled={busy} style={{ display: "flex", alignItems: "center", gap: "6px" }}>
              <Plus size={14} /> Thêm video
            </Button>
          </div>

          <div style={{ border: "1px solid var(--color-border-card)", borderRadius: "6px", minHeight: "150px", backgroundColor: "var(--color-bg-sidebar)", padding: "8px", display: "flex", flexDirection: "column", gap: "6px" }}>
            {inputFiles.length === 0 ? (
              <div style={{ display: "flex", justifyContent: "center", alignItems: "center", height: "150px", color: "var(--color-text-muted)", fontSize: "13px" }}>
                Chưa chọn video nào. Hãy bấm nút "Thêm video" để bắt đầu.
              </div>
            ) : (
              inputFiles.map((file, idx) => (
                <div key={idx} style={{ display: "flex", alignItems: "center", justifyItems: "center", padding: "6px 10px", backgroundColor: "var(--color-bg-card)", borderRadius: "4px", border: "1px solid var(--color-border-item)", gap: "8px" }}>
                  <span style={{ fontWeight: "bold", minWidth: "20px", color: "var(--color-gold-bright)", fontSize: "13px" }}>{idx + 1}.</span>
                  <span style={{ flex: 1, textOverflow: "ellipsis", overflow: "hidden", whiteSpace: "nowrap", fontSize: "13px" }} title={file}>
                    {getFileName(file)}
                  </span>
                  <div style={{ display: "flex", gap: "4px" }}>
                    <Button variant="ghost" size="sm" onClick={() => handleMoveUp(idx)} disabled={idx === 0 || busy} style={{ padding: "4px" }}>
                      <ArrowUp size={14} />
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => handleMoveDown(idx)} disabled={idx === inputFiles.length - 1 || busy} style={{ padding: "4px" }}>
                      <ArrowDown size={14} />
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => handleDelete(idx)} disabled={busy} style={{ padding: "4px", color: "var(--color-text-error)" }}>
                      <Trash size={14} />
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="form-group" style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          <label style={{ fontWeight: "bold", fontSize: "13px" }}>Thư mục lưu kết quả:</label>
          <div style={{ display: "flex", gap: "8px" }}>
            <input
              type="text"
              className="modern-input"
              value={outputDir}
              readOnly
              placeholder="Chọn thư mục..."
              style={{ flex: 1 }}
            />
            <Button variant="secondary" onClick={handleBrowseOutputDir} disabled={busy} style={{ display: "flex", alignItems: "center", gap: "6px" }}>
              <FolderOpen size={16} /> Chọn thư mục
            </Button>
          </div>
        </div>

        <div className="form-group" style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          <label style={{ fontWeight: "bold", fontSize: "13px" }}>Tên file video đầu ra:</label>
          <input
            type="text"
            className="modern-input"
            value={outputFileName}
            onChange={(e) => setOutputFileName(e.target.value)}
            disabled={busy}
            placeholder="Ví dụ: video_tong_hop.mp4"
          />
        </div>
      </div>

      <div className="modal-footer" style={{ display: "flex", justifyContent: "flex-end", gap: "10px", padding: "16px 24px", borderTop: "1px solid var(--color-border-card)" }}>
        {busy && (
          <div style={{ display: "flex", alignItems: "center", gap: "8px", marginRight: "auto", fontSize: "13px", color: "var(--color-text-muted)" }}>
            <Spinner size={16} />
            {status}
          </div>
        )}
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Đóng
        </Button>
        <Button variant="primary" onClick={handleMerge} disabled={busy || inputFiles.length < 2 || !outputDir || !outputFileName.trim()}>
          Ghép video
        </Button>
      </div>
    </Modal>,
    modalPortalHost
  );
}
