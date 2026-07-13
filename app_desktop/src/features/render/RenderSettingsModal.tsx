import { useCallback, useEffect, useMemo, useState } from "react";

import { Button, Modal, Spinner, showToast } from "../../components/ui";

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
import { PlaybackTab } from "./tabs/PlaybackTab";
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
  | "playback"
  | "subtitle"
  | "aspect"
  | "intro_outro"
  | "bgm"
  | "midroll";

type TabSpec = {
  id: TabId;
  label: string;
  description: string;
  phase: 1 | 2 | 3;
};

const TABS: TabSpec[] = [
  { id: "tts", label: "Giọng đọc", description: "Engine TTS, giọng và tham số đọc", phase: 1 },
  { id: "audio", label: "Âm thanh", description: "Khoảng lặng và âm lượng tổng", phase: 1 },
  { id: "animation", label: "Hiệu ứng", description: "Ken Burns / zoom tự động", phase: 1 },
  { id: "background", label: "Nền", description: "Nền mờ, màu hoặc ảnh nền", phase: 1 },
  { id: "transition", label: "Chuyển cảnh", description: "Hiệu ứng chuyển giữa các frame", phase: 1 },
  { id: "bgm", label: "Nhạc nền", description: "Thêm nhạc nền BGM + tự động giảm âm khi nói", phase: 1 },
  { id: "subtitle", label: "Phụ đề", description: "Tự động chèn phụ đề AI khớp lời thoại", phase: 1 },
  { id: "aspect", label: "Tỉ lệ", description: "Tỉ lệ khung hình (16:9, 9:16, 1:1)", phase: 1 },
  { id: "logo", label: "Logo", description: "Overlay logo: vị trí, kích thước", phase: 1 },
  { id: "output", label: "Xuất", description: "Độ phân giải, FPS, chất lượng", phase: 1 },
  { id: "playback", label: "Tốc độ", description: "Tốc độ phát video final", phase: 1 },
  { id: "intro_outro", label: "Intro/Outro", description: "Intro / Outro (đang phát triển)", phase: 3 },
  { id: "midroll", label: "Mid-roll", description: "Mid-roll bumper (đang phát triển)", phase: 3 },
];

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
          title={tab.description}
          className={`render-modal__tab${active === tab.id ? " is-active" : ""}`}
          onClick={() => onChange(tab.id)}
        >
          <span className="render-modal__tab-label">{tab.label}</span>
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
  onUpdateTtsOptions,
}: {
  tabId: TabId;
  store: ReturnType<typeof useRenderProfileStore>;
  ttsOptions: TtsOptions | null;
  onUpdateTtsOptions?: (newOptions: TtsOptions) => void;
}) {
  switch (tabId) {
    case "tts":
      return (
        <TtsTab
          store={store}
          ttsOptions={ttsOptions}
          onUpdateTtsOptions={onUpdateTtsOptions}
        />
      );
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
    case "playback":
      return <PlaybackTab store={store} />;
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
  onRenderStarted,
}: RenderSettingsModalProps) {
  const store = useRenderProfileStore();
  const [activeTab, setActiveTab] = useState<TabId>("tts");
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

  const previewFrame = useMemo(() => frames[0] ?? null, [frames]);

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

  const handleRenderNow = useCallback(async () => {
    if (frames.length === 0) {
      showToast.error("Chưa có frame để render.");
      return;
    }
    if (saving) return;
    setSaving(true);
    try {
      const saved = await saveRenderProfile(store.profile);
      store.hydrate(saved);
      onRenderStarted(saved);
      onClose();
    } catch (reason) {
      showToast.error(
        reason instanceof Error ? reason.message : "Không lưu được cấu hình render.",
      );
    } finally {
      setSaving(false);
    }
  }, [frames.length, onClose, onRenderStarted, saving, store]);

  const renderDisabledTitle = frames.length === 0
    ? "Chưa có frame nào để render."
    : undefined;

  return (
    <Modal
      open={open}
      onClose={onClose}
      ariaLabelledBy="render-settings-title"
      panelClassName="render-settings-modal modern-popup"
    >
      <div className="modal-header render-settings-header">
        <h2 className="modal-title" id="render-settings-title">
          Dựng + ghép video
        </h2>
        <button
          type="button"
          className="close-btn modal-close render-modal__close"
          onClick={onClose}
          aria-label="Đóng"
          title="Đóng cửa sổ render (Esc)"
        >
          ×
        </button>
      </div>

      <div className="modal-body render-modal">
        <div className="render-modal__preview">
          <RenderPreviewCanvas
            profile={store.profile}
            frameImageUrl={previewFrame?.imageUrl ?? null}
          />
        </div>

        <TabStrip active={activeTab} onChange={setActiveTab} />

        <div className="render-modal__panel">
          {loading ? (
            <div className="render-modal__loading"><Spinner size={18} /><span>Đang tải cấu hình…</span></div>
          ) : (
            <TabContent
              tabId={activeTab}
              store={store}
              ttsOptions={ttsOptions}
              onUpdateTtsOptions={(newOptions) => setTtsOptions(newOptions)}
            />
          )}
        </div>
      </div>

      <div className="modal-footer render-modal__footer">
        <label className="render-modal__draft-checkbox" style={{ marginRight: "auto", display: "flex", alignItems: "center", gap: "0.5rem", cursor: "pointer", fontSize: "0.9rem" }}>
          <input
            type="checkbox"
            checked={store.profile.draft_mode}
            onChange={(e) => store.setDraftMode(e.target.checked)}
          />
          <span>Bản nháp (xuất nhanh 15fps, không zoom)</span>
        </label>
        <Button variant="ghost" onClick={onClose} title="Đóng cửa sổ">
          Đóng
        </Button>
        <Button
          variant="secondary"
          onClick={handleSaveDefault}
          disabled={saving || loading}
          title="Lưu cấu hình hiện tại làm mặc định cho lần render sau"
        >
          {saving ? "Đang lưu…" : "Lưu mặc định"}
        </Button>
        <Button
          variant="primary"
          onClick={handleRenderNow}
          disabled={saving || loading || frames.length === 0}
          title={renderDisabledTitle ?? "Bắt đầu dựng + ghép video với cấu hình hiện tại"}
        >
          Dựng video ngay
        </Button>
      </div>
    </Modal>
  );
}
