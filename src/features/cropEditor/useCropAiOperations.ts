import { useRef, useState } from "react";
import { fetchJson } from "../../api/client";
import { showToast } from "../../components/ui";
import type { ApiResponse } from "../../api/types";
import { type DownloadCropSession, autoExcludeShortSections } from "../downloadCrop/downloadCropShared";

export interface UseCropAiOperationsProps {
  session: DownloadCropSession | null;
  saveToHistory: () => void;
  setCuts: React.Dispatch<React.SetStateAction<number[]>>;
  setExcludedRanges: React.Dispatch<React.SetStateAction<{ start: number; end: number }[]>>;
  setBusyState: React.Dispatch<React.SetStateAction<"idle" | "session" | "crop" | "finalize" | "suggest">>;
  setError: React.Dispatch<React.SetStateAction<string>>;
  setSuccessMessage: React.Dispatch<React.SetStateAction<string>>;
  setAutoRemoveWatermark: React.Dispatch<React.SetStateAction<boolean>>;
  setCacheBustKey: React.Dispatch<React.SetStateAction<number>>;
  previewScrollRef: React.RefObject<HTMLDivElement | null>;
  shortSectionThreshold?: number;
}

export function useCropAiOperations({
  session,
  saveToHistory,
  setCuts,
  setExcludedRanges,
  setBusyState,
  setError,
  setSuccessMessage,
  setAutoRemoveWatermark,
  setCacheBustKey,
  previewScrollRef,
  shortSectionThreshold = 200,
}: UseCropAiOperationsProps) {
  const [suggestProgress, setSuggestProgress] = useState<{ current: number; total: number; message: string } | null>(null);
  const [cleanWatermarkBusy, setCleanWatermarkBusy] = useState(false);
  const [watermarkProgress, setWatermarkProgress] = useState<{
    completed: number;
    total: number;
    percent: number;
  } | null>(null);

  const suggestRequestIdRef = useRef(0);

  const handleSuggestAi = async () => {
    if (!session) return;
    const requestId = suggestRequestIdRef.current + 1;
    suggestRequestIdRef.current = requestId;
    const sid = session.session_id;

    saveToHistory();
    setBusyState("suggest");
    setSuggestProgress({ current: 0, total: 0, message: "Đang khởi tạo AI Vision..." });
    setError("");
    setSuccessMessage("");

    try {
      const response = await fetchJson<ApiResponse<any>>(
        `/workflows/download-crop/${sid}/suggest-ai`,
        { method: "POST", timeout: 0 }
      );

      if (suggestRequestIdRef.current !== requestId) return;
      const localResult = response.data;

      let cuts = localResult.cuts || [];
      let ranges = localResult.excluded_ranges || [];

      // Tự động loại bỏ các khúc < shortSectionThreshold theo mặc định
      const h = session.stitched_height || localResult.stitched_height || 0;
      if (h > 0 && shortSectionThreshold > 0) {
        const filtered = autoExcludeShortSections(cuts, ranges, h, shortSectionThreshold);
        cuts = filtered.cuts;
        ranges = filtered.ranges;
      }

      setCuts(cuts);
      setExcludedRanges(ranges);

      if (previewScrollRef.current) {
        previewScrollRef.current.scrollTo({ top: 0, behavior: "smooth" });
      }

      setBusyState("idle");
      setSuggestProgress(null);
      showToast.success(
        `Đã hoàn tất gợi ý bằng AI Vision! Tìm được ${cuts.length} đường cắt${shortSectionThreshold > 0 ? ` (tự động loại bỏ khúc < ${shortSectionThreshold}px)` : ""}.`
      );
    } catch (reason) {
      if (suggestRequestIdRef.current !== requestId) return;
      setError(reason instanceof Error ? reason.message : "Gợi ý AI Vision thất bại.");
      setBusyState("idle");
      setSuggestProgress(null);
    }
  };

  const handleCleanWatermarksInBackground = async () => {
    if (!session || cleanWatermarkBusy) return;
    const sid = session.session_id;

    setCleanWatermarkBusy(true);
    setWatermarkProgress({ completed: 0, total: session.downloaded_files?.length || 1, percent: 0 });
    showToast.info("Đang chạy AI quét xóa logo ngầm trên các trang truyện...");

    try {
      const resp = await fetchJson<ApiResponse<{ cleaned_files_count: number }>>(
        `/workflows/download-crop/${sid}/clean-watermarks`,
        { method: "POST", timeout: 0 }
      );

      setCleanWatermarkBusy(false);
      setWatermarkProgress(null);
      setCacheBustKey(Date.now());
      setAutoRemoveWatermark(false);
      showToast.success(`Đã xóa sạch watermark trên ${resp.data?.cleaned_files_count ?? 0} trang truyện!`);
    } catch (reason) {
      setCleanWatermarkBusy(false);
      setWatermarkProgress(null);
      showToast.error(reason instanceof Error ? reason.message : "Xóa watermark ngầm thất bại.");
    }
  };

  return {
    suggestProgress,
    setSuggestProgress,
    cleanWatermarkBusy,
    setCleanWatermarkBusy,
    watermarkProgress,
    setWatermarkProgress,
    handleSuggestAi,
    handleCleanWatermarksInBackground,
  };
}
