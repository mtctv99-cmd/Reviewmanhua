import os

file_path = "app_desktop/src/features/downloadCrop/CropModal.tsx"
with open(file_path, "r", encoding="utf8") as f:
    content = f.read()

# 1. Gỡ đoạn xử lý Khúc dài ở cuối handleSuggestHeuristic
old_heuristic = """      // 2. Tìm các phân đoạn có chiều cao > 1500px cần chia nhỏ bằng AI
      const oversized: { index: number; y0: number; y1: number }[] = [];
      for (let i = 0; i < points.length - 1; i++) {
        const y0 = points[i];
        const y1 = points[i + 1];
        const aiThreshold = localResult?.meta?.ai_threshold_px ?? 1500;
        if (y1 - y0 > aiThreshold) {
          oversized.push({ index: i, y0, y1 });
        }
      }
      
      if (oversized.length === 0) {
        setBusyState("idle");
        setSuggestProgress(null);
        showToast.success("Đã hoàn tất gợi ý bằng Heuristic. Không có ảnh dài cần AI.");
        return;
      }
      
      setPendingAiSections(oversized);
      setBusyState("idle");
      setIsHeuristicMode(false);
      setSuggestProgress(null);
      showToast.info(`Hoàn tất Heuristic. Có ${oversized.length} khúc dài chờ AI Vision.`);"""

new_heuristic = """      setBusyState("idle");
      setIsHeuristicMode(false);
      setSuggestProgress(null);
      showToast.success("Đã hoàn tất phân tích Heuristic!");"""

if old_heuristic in content:
    content = content.replace(old_heuristic, new_heuristic)

# 2. Xoá Nút Robot
old_robot_btn = """                <button
                  type="button"
                  className="crop-left-toolbar-btn"
                  style={{ color: pendingAiSections.length > 0 ? 'var(--accent-color, #10b981)' : undefined }}
                  onClick={() => void handleSuggestVision()}
                  disabled={busyState !== 'idle' || pendingAiSections.length === 0}
                  title={pendingAiSections.length > 0 ? `Phân tích AI Vision (${pendingAiSections.length} đoạn)` : "Phân tích AI Vision"}
                  aria-label="Phân tích AI"
                >
                  {busyState === 'suggest' && pendingAiSections.length > 0 ? <span className="crop-ai-spinner crop-ai-inline-spinner" /> : <Robot weight={iconWeight.regular} size={18} />}
                </button>"""

if old_robot_btn in content:
    content = content.replace(old_robot_btn, "")
    
# 3. Xóa Card Tiến độ nổi (dưới `<div className="download-crop-canvas-panel...`)
old_progress_card = """                {/* Floating Progress Card (chỉ hiện khi đang chạy AI Vision và có dữ liệu, không che toàn màn hình) */}
                {busyState === "suggest" && pendingAiSections.length > 0 && suggestProgress && (
                  <div className="crop-ai-floating-progress-card">
                    <div className="crop-ai-loading-info" style={{ alignItems: "center" }}>
                      <span className="crop-ai-loading-title">AI Vision đang xử lý</span>
                      <span className="crop-ai-loading-message">{suggestProgress.message}</span>
                      <div className="crop-suggest-progress-container" style={{ width: "100%", margin: "8px 0" }}>
                        <div className="crop-suggest-progress-bar-track">
                          <div 
                            className="crop-suggest-progress-bar-fill" 
                            style={{ width: suggestProgress.total > 0 ? `${(suggestProgress.current / suggestProgress.total) * 100}%` : '0%' }} 
                          />
                        </div>
                        <span className="crop-suggest-progress-percentage">
                          {suggestProgress.total > 0 
                            ? `${Math.round((suggestProgress.current / suggestProgress.total) * 100)}%` 
                            : '0%'}
                        </span>
                      </div>
                    </div>
                  </div>
                )}"""
if old_progress_card in content:
    content = content.replace(old_progress_card, "")

# 4. Xóa Lớp Phủ Mờ Chunk
old_overlay = """                    {/* Lớp phủ mờ từng chunk (tự bay mất khi chunk đó xong) */}
                    {pendingAiSections
                      .filter((section) => !completedAiSections.has(section.index))
                      .map((section) => {
                        const topPx = section.y0 * previewScale;
                        const heightPx = (section.y1 - section.y0) * previewScale;
                        const wPx = layoutCanvasW * previewScale;
                        return (
                          <div
                            key={`processing-${section.index}`}
                            className="crop-ai-chunk-overlay"
                            style={{
                              top: `${topPx}px`,
                              height: `${heightPx}px`,
                              left: 0,
                              width: `${wPx}px`,
                            }}
                            title={`AI Vision đang phân tích khúc dài #${section.index}`}
                          >
                            <Spinner size={32} className="crop-ai-chunk-spinner" />
                          </div>
                        );
                      })}"""
if old_overlay in content:
    content = content.replace(old_overlay, "")

with open(file_path, "w", encoding="utf8") as f:
    f.write(content)

print("Đã xóa AI Vision thành công!")
