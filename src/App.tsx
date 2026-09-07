import { useCallback, useState } from "react";

import { ThemeProvider } from "./theme/ThemeContext";
import { AppShell } from "./components/layout/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Toaster } from "./components/ui";
import { useDownloadCropWorkflow } from "./features/downloadCrop/useDownloadCropWorkflow";
import { EditorWorkspacePage } from "./pages/editor/EditorWorkspacePage";
import { StartScreenPage } from "./pages/start/StartScreenPage";
import { MergeVideosModal } from "./pages/editor/MergeVideosModal";
import { getDesktopBridge } from "./api/client";

export type AppView = "start" | "editor";

export default function App() {
  const [view, setView] = useState<AppView>("start");
  const [editorRefreshToken, setEditorRefreshToken] = useState(0);
  const [showMergeVideosModal, setShowMergeVideosModal] = useState(false);

  const handleOpenMergeVideos = useCallback(() => {
    const bridge = getDesktopBridge();
    if (bridge?.openMergeToolWindow) {
      bridge.openMergeToolWindow();
    } else {
      setShowMergeVideosModal(true);
    }
  }, []);

  const { hasCropSession, openDownload, openCrop, modalLayer } = useDownloadCropWorkflow({
    onOpenEditor: () => setView("editor"),
    onProjectChanged: () => setEditorRefreshToken((value) => value + 1),
  });

  return (
    <ThemeProvider>
      <ErrorBoundary>
        <Toaster />
        <AppShell currentView={view}>
          {view === "start" ? (
            <StartScreenPage
              onOpenEditor={() => setView("editor")}
              onOpenDownload={() => openDownload("start_screen")}
              onOpenCrop={() => openCrop("start_screen")}
              onOpenMergeVideos={handleOpenMergeVideos}
              hasCropSession={hasCropSession}
            />
          ) : null}
          {view === "editor" ? (
            <EditorWorkspacePage
              onBack={() => setView("start")}
              onOpenDownload={() => openDownload("editor")}
              onOpenCrop={() => openCrop("editor")}
              onOpenMergeVideos={handleOpenMergeVideos}
              refreshToken={editorRefreshToken}
            />
          ) : null}
          {modalLayer}
        </AppShell>
        {showMergeVideosModal && !getDesktopBridge()?.openMergeToolWindow ? (
          <MergeVideosModal open={showMergeVideosModal} onClose={() => setShowMergeVideosModal(false)} />
        ) : null}
      </ErrorBoundary>
    </ThemeProvider>
  );
}
