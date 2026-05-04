export type NotifyMainWindowPayload =
  | { type: "open-editor" }
  | { type: "project-changed" }
  | { type: "workflow-finished" }
  | { type: "session-registered"; sessionId: string };
