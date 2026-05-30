/**
 * Modal Containers - Extracted from EditorWorkspacePage
 * Components for rendering settings, TTS options, and download workflow
 */

import { memo, useCallback } from "react";
import { X } from "@phosphor-icons/react";

import { Button, iconSize, iconWeight } from "../../components/ui";

// ============================================================================
// RenderSettingsModal
// ============================================================================

interface RenderFrame {
  id: string;
  number: number;
}

interface RenderFormat {
  format: "webp" | "jpg" | "png";
  quality?: number;
}

interface RenderSettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
  selectedFrames: RenderFrame[];
  format: RenderFormat["format"];
  quality: number;
  isRendering: boolean;
  progress: { current: number; total: number } | null;

  onFormatChange: (format: RenderFormat["format"]) => void;
  onQualityChange: (quality: number) => void;
  onRender: () => Promise<void>;
}

const RenderSettingsModalComponent = (props: RenderSettingsModalProps) => {
  const {
    isOpen,
    onClose,
    selectedFrames,
    format,
    quality,
    isRendering,
    progress,
    onFormatChange,
    onQualityChange,
    onRender,
  } = props;

  if (!isOpen) return null;

  const progressPercent =
    progress && progress.total > 0 ? Math.round((progress.current / progress.total) * 100) : 0;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Xuất Render Khung</h3>
          <button className="close-btn" onClick={onClose} aria-label="Đóng" disabled={isRendering}>
            <X size={iconSize.md} weight={iconWeight.regular} />
          </button>
        </div>

        <div className="modal-content">
          <p className="info">
            Xuất {selectedFrames.length} khung hình được chọn
          </p>

          <div className="input-group-modern">
            <label htmlFor="render-format">Định dạng</label>
            <select
              id="render-format"
              className="modern-select"
              value={format}
              onChange={(e) => onFormatChange(e.target.value as any)}
              disabled={isRendering}
            >
              <option value="webp">WebP (siêu nhỏ, hỗ trợ tốt)</option>
              <option value="jpg">JPG (nén cao, tương thích tốt)</option>
              <option value="png">PNG (không mất dữ liệu)</option>
            </select>
          </div>

          {(format === "webp" || format === "jpg") && (
            <div className="input-group-modern">
              <label htmlFor="render-quality">Chất lượng: {quality}%</label>
              <input
                id="render-quality"
                type="range"
                className="modern-slider"
                min="50"
                max="100"
                value={quality}
                onChange={(e) => onQualityChange(parseInt(e.target.value))}
                disabled={isRendering}
              />
            </div>
          )}

          {isRendering && progress && (
            <div className="progress-container">
              <div className="progress-bar">
                <div
                  className="progress-fill"
                  style={{ width: `${progressPercent}%` }}
                ></div>
              </div>
              <div className="progress-text">
                {progress.current} / {progress.total} ({progressPercent}%)
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <Button
            variant="secondary"
            onClick={onClose}
            disabled={isRendering}
          >
            Hủy
          </Button>
          <Button
            variant="primary"
            onClick={onRender}
            disabled={isRendering || selectedFrames.length === 0}
          >
            {isRendering ? "Đang xuất…" : "Xuất Render"}
          </Button>
        </div>
      </div>
    </div>
  );
};

export const RenderSettingsModal = memo(RenderSettingsModalComponent, (prev, next) => {
  return (
    prev.isOpen === next.isOpen &&
    prev.selectedFrames.length === next.selectedFrames.length &&
    prev.format === next.format &&
    prev.quality === next.quality &&
    prev.isRendering === next.isRendering
  );
});

RenderSettingsModal.displayName = "RenderSettingsModal";

// ============================================================================
// TtsModal
// ============================================================================

interface TtsModalProps {
  isOpen: boolean;
  onClose: () => void;
  selectedFrames: RenderFrame[];
  ttsProvider: string;
  ttsLanguage: string;
  ttsSpeed: number;
  isSpeaking: boolean;
  progress: { current: number; total: number } | null;

  onProviderChange: (provider: string) => void;
  onLanguageChange: (language: string) => void;
  onSpeedChange: (speed: number) => void;
  onSpeak: () => Promise<void>;
}

const TtsModalComponent = (props: TtsModalProps) => {
  const {
    isOpen,
    onClose,
    selectedFrames,
    ttsProvider,
    ttsLanguage,
    ttsSpeed,
    isSpeaking,
    progress,
    onProviderChange,
    onLanguageChange,
    onSpeedChange,
    onSpeak,
  } = props;

  if (!isOpen) return null;

  const progressPercent =
    progress && progress.total > 0 ? Math.round((progress.current / progress.total) * 100) : 0;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Tạo Âm Thanh (TTS)</h3>
          <button className="close-btn" onClick={onClose} aria-label="Đóng" disabled={isSpeaking}>
            ×
          </button>
        </div>

        <div className="modal-content">
          <p className="info">
            Tạo âm thanh cho {selectedFrames.length} khung hình
          </p>

          <div className="input-group-modern">
            <label htmlFor="tts-provider">Dịch vụ TTS</label>
            <select
              id="tts-provider"
              className="modern-select"
              value={ttsProvider}
              onChange={(e) => onProviderChange(e.target.value)}
              disabled={isSpeaking}
            >
              <option value="openai">OpenAI TTS</option>
              <option value="google">Google Cloud TTS</option>
              <option value="azure">Azure Speech</option>
            </select>
          </div>

          <div className="input-group-modern">
            <label htmlFor="tts-language">Ngôn ngữ</label>
            <select
              id="tts-language"
              className="modern-select"
              value={ttsLanguage}
              onChange={(e) => onLanguageChange(e.target.value)}
              disabled={isSpeaking}
            >
              <option value="vi-VN">Tiếng Việt</option>
              <option value="en-US">English (US)</option>
              <option value="ja-JP">日本語</option>
              <option value="zh-CN">中文</option>
            </select>
          </div>

          <div className="input-group-modern">
            <label htmlFor="tts-speed">Tốc độ: {ttsSpeed.toFixed(1)}x</label>
            <input
              id="tts-speed"
              type="range"
              className="modern-slider"
              min="0.5"
              max="2"
              step="0.1"
              value={ttsSpeed}
              onChange={(e) => onSpeedChange(parseFloat(e.target.value))}
              disabled={isSpeaking}
            />
          </div>

          {isSpeaking && progress && (
            <div className="progress-container">
              <div className="progress-bar">
                <div
                  className="progress-fill"
                  style={{ width: `${progressPercent}%` }}
                ></div>
              </div>
              <div className="progress-text">
                {progress.current} / {progress.total} ({progressPercent}%)
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <Button variant="secondary" onClick={onClose} disabled={isSpeaking}>
            Hủy
          </Button>
          <Button
            variant="primary"
            onClick={onSpeak}
            disabled={isSpeaking || selectedFrames.length === 0}
          >
            {isSpeaking ? "Đang tạo…" : "Tạo Âm Thanh"}
          </Button>
        </div>
      </div>
    </div>
  );
};

export const TtsModal = memo(TtsModalComponent, (prev, next) => {
  return (
    prev.isOpen === next.isOpen &&
    prev.selectedFrames.length === next.selectedFrames.length &&
    prev.ttsProvider === next.ttsProvider &&
    prev.ttsLanguage === next.ttsLanguage &&
    prev.ttsSpeed === next.ttsSpeed &&
    prev.isSpeaking === next.isSpeaking
  );
});

TtsModal.displayName = "TtsModal";

// ============================================================================
// DownloadCropModal
// ============================================================================

interface DownloadCropModalProps {
  isOpen: boolean;
  onClose: () => void;
  isProcessing: boolean;
  progress: { stage: string; percent: number } | null;
  downloadUrl: string | null;
  error: string | null;

  onStart: () => Promise<void>;
  onDownload: () => void;
}

const DownloadCropModalComponent = (props: DownloadCropModalProps) => {
  const {
    isOpen,
    onClose,
    isProcessing,
    progress,
    downloadUrl,
    error,
    onStart,
    onDownload,
  } = props;

  if (!isOpen) return null;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Tải & Cắt Hình</h3>
          <button 
            className="close-btn" 
            onClick={onClose} 
            aria-label="Đóng"
            disabled={isProcessing}
          >
            ×
          </button>
        </div>

        <div className="modal-content">
          {error && (
            <div className="error-message">
              <strong>Lỗi:</strong> {error}
            </div>
          )}

          {isProcessing && progress && (
            <div className="progress-container">
              <div className="progress-label">{progress.stage}</div>
              <div className="progress-bar">
                <div
                  className="progress-fill"
                  style={{ width: `${progress.percent}%` }}
                ></div>
              </div>
              <div className="progress-text">{progress.percent}%</div>
            </div>
          )}

          {downloadUrl && (
            <div className="success-message">
              <p>✓ Tải & cắt hình thành công</p>
              <p className="file-info">{downloadUrl.split("/").pop()}</p>
            </div>
          )}

          {!isProcessing && !downloadUrl && !error && (
            <p className="info">
              Đây sẽ tải hình từ nguồn công cộng và cắt với AI để bỏ khoảng trắng
            </p>
          )}
        </div>

        <div className="modal-footer">
          {downloadUrl ? (
            <>
              <Button variant="secondary" onClick={onClose}>
                Đóng
              </Button>
              <Button variant="primary" onClick={onDownload}>
                Tải File
              </Button>
            </>
          ) : (
            <>
              <Button 
                variant="secondary" 
                onClick={onClose}
                disabled={isProcessing}
              >
                Hủy
              </Button>
              <Button
                variant="primary"
                onClick={onStart}
                disabled={isProcessing}
              >
                {isProcessing ? "Đang xử lý…" : "Bắt Đầu"}
              </Button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export const DownloadCropModal = memo(DownloadCropModalComponent, (prev, next) => {
  return (
    prev.isOpen === next.isOpen &&
    prev.isProcessing === next.isProcessing &&
    prev.downloadUrl === next.downloadUrl &&
    prev.error === next.error
  );
});

DownloadCropModal.displayName = "DownloadCropModal";
