import { useState } from "react";

import { ThemeProvider } from "../theme/ThemeContext";
import { AppShell } from "../components/layout/AppShell";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Toaster } from "../components/ui";
import { useDownloadCropWorkflow } from "../features/downloadCrop/useDownloadCropWorkflow";
import { EditorWorkspacePage } from "../pages/editor/EditorWorkspacePage";
import { StartScreenPage } from "../pages/start/StartScreenPage";

export type AppView = "start" | "editor";

export function App() {
  const [view, setView] = useState<AppView>("start");
  const [editorRefreshToken, setEditorRefreshToken] = useState(0);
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
            hasCropSession={hasCropSession}
          />
        ) : null}
        {view === "editor" ? (
          <EditorWorkspacePage
            onBack={() => setView("start")}
            onOpenDownload={() => openDownload("editor")}
            onOpenCrop={() => openCrop("editor")}
            hasCropSession={hasCropSession}
            refreshToken={editorRefreshToken}
          />
        ) : null}
        {modalLayer}
      </AppShell>
    </ErrorBoundary>
    </ThemeProvider>
  );
}
