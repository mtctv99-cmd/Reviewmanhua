import { useState, useCallback, useEffect } from "react";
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

  return (
    <Modal open={open} onClose={onClose} panelClassName="merge-videos-modal">
      <div className="modal-header">
        <h2>
          <VideoCamera size={18} weight="fill" aria-hidden />
          Ghép video
        </h2>
        <button type="button" className="close-btn modal-close" onClick={onClose} disabled={busy} aria-label="Đóng">
          <X size={16} weight="bold" />
        </button>
      </div>

      <div className="modal-body merge-videos-body">
        <div className="merge-videos-row">
          <span className="merge-videos-hint">Thêm các video muốn ghép nối tiếp:</span>
          <Button variant="secondary" size="sm" onClick={handleAddVideos} disabled={busy}>
            <Plus size={14} /> Thêm
          </Button>
        </div>

        <div className="merge-videos-list">
          {inputFiles.length === 0 ? (
            <div className="merge-videos-empty">
              Danh sách trống
            </div>
          ) : (
            inputFiles.map((file, idx) => (
              <div key={idx} className="merge-videos-item">
                <span className="merge-videos-name">
                  {getFileName(file)}
                </span>
                <Button variant="ghost" size="sm" onClick={() => handleDelete(idx)} disabled={busy} className="merge-videos-del" aria-label={`Xóa ${getFileName(file)}`}>
                  <Trash size={14} />
                </Button>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="modal-footer">
        {busy && (
          <div className="merge-videos-progress">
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
    </Modal>
  );
}
