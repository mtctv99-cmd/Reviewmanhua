import { useCallback, useEffect, useMemo, useState } from "react";

import { Button, Modal, showToast } from "../../components/ui";

import { RenderPreviewCanvas } from "./RenderPreviewCanvas";
import {
  getRenderProfile,
  saveRenderProfile,
  TtsOptions,
} from "./renderProfileApi";
import { RenderProfile } from "./RenderProfileTypes";
import { useRenderProfileStore } from "./useRenderProfileStore";

import { AnimationTab } from "./tabs/AnimationTab";
import { AspectTab } from "./tabs/AspectTab";
import { AudioTab } from "./tabs/AudioTab";
import { BackgroundTab } from "./tabs/BackgroundTab";
import { BgmTab } from "./tabs/BgmTab";
import { IntroOutroTab } from "./tabs/IntroOutroTab";
import { LogoTab } from "./tabs/LogoTab";
import { MidrollTab } from "./tabs/MidrollTab";
import { OutputTab } from "./tabs/OutputTab";
import { SubtitleTab } from "./tabs/SubtitleTab";
import { TabBadge } from "./tabs/TabBadge";
import { TransitionTab } from "./tabs/TransitionTab";
import { TtsTab } from "./tabs/TtsTab";

export type RenderSettingsModalFrame = {
  index: number;
  text: string;
  imageUrl?: string | null;
};

export type RenderSettingsModalProps = {
  open: boolean;
  onClose: () => void;
  frames: RenderSettingsModalFrame[];
  canRender: boolean;
  onRenderStarted: (profile: RenderProfile) => void;
};

type TabId =
  | "tts"
  | "audio"
  | "animation"
  | "background"
  | "transition"
  | "logo"
  | "output"
  | "subtitle"
  | "aspect"
  | "intro_outro"
  | "bgm"
  | "midroll";

type TabSpec = { id: TabId; label: string; phase: 1 | 2 | 3 };

const TABS: TabSpec[] = [
  { id: "tts", label: "Giọng đọc", phase: 1 },
  { id: "audio", label: "Âm thanh", phase: 1 },
  { id: "animation", label: "Hiệu ứng", phase: 1 },
  { id: "background", label: "Nền", phase: 1 },
  { id: "transition", label: "Chuyển cảnh", phase: 1 },
  { id: "logo", label: "Logo", phase: 1 },
  { id: "output", label: "Xuất", phase: 1 },
  { id: "subtitle", label: "Phụ đề", phase: 2 },
  { id: "aspect", label: "Tỉ lệ", phase: 2 },
  { id: "intro_outro", label: "Intro/Outro", phase: 3 },
  { id: "bgm", label: "Nhạc nền", phase: 3 },
  { id: "midroll", label: "Mid-roll", phase: 3 },
];

function FrameStrip({
  frames,
  selectedIndex,
  onSelect,
}: {
  frames: RenderSettingsModalFrame[];
  selectedIndex: number;
  onSelect: (index: number) => void;
}) {
  if (frames.length === 0) return null;
  return (
    <div className="render-modal__framestrip">
      {frames.map((frame, idx) => (
        <button
          type="button"
          key={frame.index}
          className={`render-modal__frame${idx === selectedIndex ? " is-active" : ""}`}
          onClick={() => onSelect(idx)}
          title={`Frame ${frame.index + 1}`}
        >
          {frame.imageUrl ? (
            <img src={frame.imageUrl} alt={`Frame ${frame.index + 1}`} />
          ) : (
            <span>{frame.index + 1}</span>
          )}
        </button>
      ))}
    </div>
  );
}

function TabStrip({
  active,
  onChange,
}: {
  active: TabId;
  onChange: (id: TabId) => void;
}) {
  return (
    <div className="render-modal__tabstrip" role="tablist">
      {TABS.map((tab) => (
        <button
          type="button"
          key={tab.id}
          role="tab"
          aria-selected={active === tab.id}
          className={`render-modal__tab${active === tab.id ? " is-active" : ""}`}
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
          <TabBadge phase={tab.phase} />
        </button>
      ))}
    </div>
  );
}

function TabContent({
  tabId,
  store,
  ttsOptions,
}: {
  tabId: TabId;
  store: ReturnType<typeof useRenderProfileStore>;
  ttsOptions: TtsOptions | null;
}) {
  switch (tabId) {
    case "tts":
      return <TtsTab store={store} ttsOptions={ttsOptions} />;
    case "audio":
      return <AudioTab store={store} />;
    case "animation":
      return <AnimationTab store={store} />;
    case "background":
      return <BackgroundTab store={store} />;
    case "transition":
      return <TransitionTab store={store} />;
    case "logo":
      return <LogoTab store={store} />;
    case "output":
      return <OutputTab store={store} />;
    case "subtitle":
      return <SubtitleTab store={store} />;
    case "aspect":
      return <AspectTab store={store} />;
    case "intro_outro":
      return <IntroOutroTab store={store} />;
    case "bgm":
      return <BgmTab store={store} />;
    case "midroll":
      return <MidrollTab store={store} />;
    default:
      return null;
  }
}

export function RenderSettingsModal({
  open,
  onClose,
  frames,
  canRender,
  onRenderStarted,
}: RenderSettingsModalProps) {
  const store = useRenderProfileStore();
  const [activeTab, setActiveTab] = useState<TabId>("tts");
  const [selectedFrameIndex, setSelectedFrameIndex] = useState(0);
  const [ttsOptions, setTtsOptions] = useState<TtsOptions | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    void getRenderProfile()
      .then((payload) => {
        if (cancelled) return;
        store.hydrate(payload.profile);
        setTtsOptions(payload.options);
      })
      .catch((reason) => {
        if (cancelled) return;
        showToast.error(
          reason instanceof Error
            ? `Không tải được profile render: ${reason.message}`
            : "Không tải được profile render.",
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const selectedFrame = useMemo(
    () => frames[selectedFrameIndex] ?? frames[0] ?? null,
    [frames, selectedFrameIndex],
  );

  const handleSaveDefault = useCallback(async () => {
    setSaving(true);
    try {
      const saved = await saveRenderProfile(store.profile);
      store.hydrate(saved);
      showToast.success("Đã lưu mặc định render.");
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không lưu được mặc định render.",
      );
    } finally {
      setSaving(false);
    }
  }, [store]);

  const handleRenderNow = useCallback(() => {
    if (!canRender) {
      showToast.error("Chưa đủ dữ liệu để render (cần frame có chữ + ảnh/video).");
      return;
    }
    onRenderStarted(store.profile);
    onClose();
  }, [canRender, onClose, onRenderStarted, store.profile]);

  return (
    <Modal
      open={open}
      onClose={onClose}
      panelClassName="render-settings-modal modern-popup"
    >
      <div className="modal-header render-settings-header">
        <h2 className="modal-title">Render video</h2>
        <button
          type="button"
          className="close-btn modal-close"
          onClick={onClose}
          aria-label="Đóng"
        >
          ×
        </button>
      </div>

      <div className="modal-body render-modal">
        <div className="render-modal__preview">
          <RenderPreviewCanvas
            profile={store.profile}
            frameImageUrl={selectedFrame?.imageUrl ?? null}
          />
        </div>

        <FrameStrip
          frames={frames}
          selectedIndex={selectedFrameIndex}
          onSelect={setSelectedFrameIndex}
        />

        <TabStrip active={activeTab} onChange={setActiveTab} />

        <div className="render-modal__panel">
          {loading ? (
            <p className="render-modal__loading">Đang tải cấu hình…</p>
          ) : (
            <TabContent tabId={activeTab} store={store} ttsOptions={ttsOptions} />
          )}
        </div>
      </div>

      <div className="modal-footer render-modal__footer">
        <Button variant="ghost" onClick={onClose}>
          Đóng
        </Button>
        <Button variant="secondary" onClick={handleSaveDefault} disabled={saving || loading}>
          {saving ? "Đang lưu…" : "Lưu mặc định"}
        </Button>
        <Button
          variant="primary"
          onClick={handleRenderNow}
          disabled={loading || !canRender}
        >
          Render ngay
        </Button>
      </div>
    </Modal>
  );
}
