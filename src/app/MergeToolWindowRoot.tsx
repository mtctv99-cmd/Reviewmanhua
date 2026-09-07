import { useEffect } from "react";
import { invoke } from "@tauri-apps/api/core";

import { MergeVideosModal } from "../pages/editor/MergeVideosModal";

export function MergeToolWindowRoot() {
  useEffect(() => {
    document.documentElement.classList.add("crop-tool-window");
    const prevTitle = document.title;
    document.title = "Ghép video · MK Studio";
    return () => {
      document.documentElement.classList.remove("crop-tool-window");
      document.title = prevTitle;
    };
  }, []);

  const handleCloseWindow = async () => {
    try {
      await invoke("close_current_window");
    } catch {
      window.close();
    }
  };

  return <MergeVideosModal open onClose={handleCloseWindow} />;
}
