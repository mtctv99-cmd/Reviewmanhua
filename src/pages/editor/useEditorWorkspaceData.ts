import { useEffect, useMemo, useState } from "react";

import { fetchJson } from "../../api/client";
import { fetchJsonCached, apiCache } from "../../utils/requestCache";
import type {
  ApiResponse,
  Frame,
  ProjectSummary,
  ToolItem,
} from "./editorTypes";

type UseEditorWorkspaceDataArgs = {
  refreshToken?: number;
  setStatusText: React.Dispatch<React.SetStateAction<string>>;
};

export function useEditorWorkspaceData({
  refreshToken,
  setStatusText,
}: UseEditorWorkspaceDataArgs) {
  const [frames, setFrames] = useState<Frame[]>([]);
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [selectedFrameIndex, setSelectedFrameIndex] = useState(0);
  const [frameImageAspectWarnings, setFrameImageAspectWarnings] = useState<Record<number, boolean>>({});
  const [initialLoading, setInitialLoading] = useState(true);

  const refreshWorkspaceState = async (forceFresh = false) => {
    if (forceFresh) {
      apiCache.clear("/projects/current");
      apiCache.clear("/projects/current/frames");
    }
    const projectRequest = forceFresh
      ? fetchJson<ApiResponse<ProjectSummary>>("/projects/current").catch(() => null)
      : fetchJsonCached<ApiResponse<ProjectSummary>>("/projects/current", { cacheTtl: 5000 }).catch(() => null);
    const frameRequest = forceFresh
      ? fetchJson<ApiResponse<Frame[]>>("/projects/current/frames").catch(() => null)
      : fetchJsonCached<ApiResponse<Frame[]>>("/projects/current/frames", { cacheTtl: 5000 }).catch(() => null);

    const [projectResponse, frameResponse] = await Promise.all([projectRequest, frameRequest]);
    if (projectResponse?.data) {
      setProject(projectResponse.data);
    }
    if (frameResponse?.data) {
      setFrames(frameResponse.data);
    }
  };

  const refreshProjectSummary = async () => {
    const projectResponse = await fetchJsonCached<ApiResponse<ProjectSummary>>("/projects/current", { cacheTtl: 5000 }).catch(() => null);
    if (projectResponse?.data) {
      setProject(projectResponse.data);
    }
  };

  useEffect(() => {
    const indices = new Set(frames.map((frame) => frame.index));
    setFrameImageAspectWarnings((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const key of Object.keys(next)) {
        const idx = Number(key);
        if (!indices.has(idx)) {
          delete next[idx];
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [frames]);

  useEffect(() => {
    void refreshWorkspaceState()
      .catch(() => {
        setProject(null);
        setFrames([]);
      })
      .finally(() => {
        setInitialLoading(false);
      });
    fetchJson<ApiResponse<ToolItem[]>>("/tools")
      .then((response) => setTools(response.data ?? []))
      .catch(() => setTools([]));
  }, []);

  useEffect(() => {
    if (refreshToken === undefined) {
      return;
    }
    void refreshWorkspaceState().catch(() => {
      setStatusText("Không làm mới được dự án sau khi nhập.");
    });
  }, [refreshToken]);

  useEffect(() => {
    if (frames.length === 0) {
      setSelectedFrameIndex(0);
      return;
    }
    if (selectedFrameIndex >= frames.length) {
      setSelectedFrameIndex(frames.length - 1);
    }
  }, [frames, selectedFrameIndex]);

  const selectedFrame = useMemo(() => frames[selectedFrameIndex] ?? null, [frames, selectedFrameIndex]);

  return {
    frames,
    setFrames,
    project,
    setProject,
    tools,
    selectedFrameIndex,
    setSelectedFrameIndex,
    selectedFrame,
    frameImageAspectWarnings,
    setFrameImageAspectWarnings,
    refreshWorkspaceState,
    refreshProjectSummary,
    initialLoading,
  };
}
