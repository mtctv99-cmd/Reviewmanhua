/**
 * SessionManager - Prevent data loss with localStorage persistence
 *
 * Features:
 * - Save/load download & crop sessions to localStorage
 * - Auto cleanup old sessions (7 days)
 * - Session recovery on app restart
 * - Support for both download and crop workflows
 */

import type {
  DownloadCropSession,
  DownloadCropDraft,
  DownloadCropDownloadProgress,
} from "../features/downloadCrop/downloadCropShared";
import { createLogger } from "../lib/logger";

const logger = createLogger("SessionManager");

const STORAGE_KEY_PREFIX = "mk-studio:session:";
const STORAGE_INDEX_KEY = "mk-studio:session-index";
const SESSION_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000; // 7 days

export type StoredSession = {
  sessionId: string;
  timestamp: number;
  session: DownloadCropSession;
};

export type SessionIndex = {
  sessions: Array<{
    sessionId: string;
    timestamp: number;
    status: string;
    launchOrigin: string;
  }>;
};

export class SessionManager {
  /**
   * Save a session to localStorage
   */
  static saveSession(session: DownloadCropSession): void {
    try {
      // Loại bỏ mảng ảnh nặng (downloaded_files / cropped_files) khỏi snapshot localStorage
      // vì Backend Rust đã tự động lưu dữ liệu đầy đủ xuống đĩa ở thư mục AppData
      const lightSession: DownloadCropSession = {
        ...session,
        downloaded_files: [],
        cropped_files: [],
      };

      const stored: StoredSession = {
        sessionId: session.session_id,
        timestamp: Date.now(),
        session: lightSession,
      };

      try {
        localStorage.setItem(
          `${STORAGE_KEY_PREFIX}${session.session_id}`,
          JSON.stringify(stored)
        );
      } catch (e: any) {
        if (e?.name === "QuotaExceededError" || e?.code === 22) {
          // Nếu bộ nhớ browser bị đầy -> dọn dẹp các session cũ và lưu lại
          this.cleanupOldSessions();
          try {
            localStorage.setItem(
              `${STORAGE_KEY_PREFIX}${session.session_id}`,
              JSON.stringify(stored)
            );
          } catch {}
        }
      }

      this.updateIndex(session.session_id, session.status, session.launch_origin);
    } catch (error) {
      logger.error("Failed to save session:", error instanceof Error ? error : new Error(String(error)));
    }
  }

  /**
   * Load a session from localStorage
   */
  static loadSession(sessionId: string): DownloadCropSession | null {
    try {
      const raw = localStorage.getItem(`${STORAGE_KEY_PREFIX}${sessionId}`);
      if (!raw) {
        return null;
      }

      const stored: StoredSession = JSON.parse(raw);
      return stored.session;
    } catch (error) {
      logger.error("Failed to load session:", error instanceof Error ? error : new Error(String(error)));
      return null;
    }
  }

  /**
   * Get all stored sessions
   */
  static getAllSessions(): StoredSession[] {
    try {
      const index = this.getIndex();
      const sessions: StoredSession[] = [];

      for (const entry of index.sessions) {
        const raw = localStorage.getItem(`${STORAGE_KEY_PREFIX}${entry.sessionId}`);
        if (raw) {
          try {
            sessions.push(JSON.parse(raw));
          } catch {
            // Skip corrupted entries
          }
        }
      }

      return sessions.sort((a, b) => b.timestamp - a.timestamp);
    } catch (error) {
      logger.error("Failed to get all sessions:", error instanceof Error ? error : new Error(String(error)));
      return [];
    }
  }

  /**
   * Get sessions that can be recovered (not completed/failed, within age limit)
   */
  static getRecoverableSessions(): StoredSession[] {
    const now = Date.now();
    return this.getAllSessions().filter((stored) => {
      const age = now - stored.timestamp;
      const isRecoverable =
        stored.session.status !== "completed" &&
        stored.session.status !== "failed" &&
        age < SESSION_MAX_AGE_MS;
      return isRecoverable;
    });
  }

  /**
   * Delete a session from localStorage
   */
  static deleteSession(sessionId: string): void {
    try {
      localStorage.removeItem(`${STORAGE_KEY_PREFIX}${sessionId}`);
      this.removeFromIndex(sessionId);
    } catch (error) {
      logger.error("Failed to delete session:", error instanceof Error ? error : new Error(String(error)));
    }
  }

  /**
   * Clean up old sessions (older than 7 days)
   */
  static cleanupOldSessions(): number {
    try {
      const now = Date.now();
      const index = this.getIndex();
      let cleanedCount = 0;

      for (const entry of index.sessions) {
        const age = now - entry.timestamp;
        if (age > SESSION_MAX_AGE_MS) {
          localStorage.removeItem(`${STORAGE_KEY_PREFIX}${entry.sessionId}`);
          cleanedCount++;
        }
      }

      if (cleanedCount > 0) {
        // Rebuild index without old entries
        const newSessions = index.sessions.filter((entry) => {
          const age = now - entry.timestamp;
          return age <= SESSION_MAX_AGE_MS;
        });
        this.saveIndex({ sessions: newSessions });
      }

      return cleanedCount;
    } catch (error) {
      logger.error("Failed to cleanup old sessions:", error instanceof Error ? error : new Error(String(error)));
      return 0;
    }
  }

  /**
   * Get the most recent session
   */
  static getLastSession(): StoredSession | null {
    const sessions = this.getAllSessions();
    return sessions.length > 0 ? sessions[0] : null;
  }

  /**
   * Check if a session exists in storage
   */
  static hasSession(sessionId: string): boolean {
    try {
      return localStorage.getItem(`${STORAGE_KEY_PREFIX}${sessionId}`) !== null;
    } catch {
      return false;
    }
  }

  /**
   * Update session draft (crop state)
   */
  static updateSessionDraft(
    sessionId: string,
    draft: Partial<DownloadCropDraft>
  ): void {
    const session = this.loadSession(sessionId);
    if (!session) {
      return;
    }

    session.crop_draft = {
      ...session.crop_draft,
      ...draft,
      updated_at: new Date().toISOString(),
    } as DownloadCropDraft;

    this.saveSession(session);
  }

  /**
   * Update session download progress
   */
  static updateSessionProgress(
    sessionId: string,
    progress: DownloadCropDownloadProgress
  ): void {
    const session = this.loadSession(sessionId);
    if (!session) {
      return;
    }

    session.download_progress = progress;
    this.saveSession(session);
  }

  /**
   * Clear all sessions (for testing or reset)
   */
  static clearAll(): void {
    try {
      const index = this.getIndex();
      for (const entry of index.sessions) {
        localStorage.removeItem(`${STORAGE_KEY_PREFIX}${entry.sessionId}`);
      }
      localStorage.removeItem(STORAGE_INDEX_KEY);
    } catch (error) {
      logger.error("Failed to clear all sessions:", error instanceof Error ? error : new Error(String(error)));
    }
  }

  // Private helpers

  private static getIndex(): SessionIndex {
    try {
      const raw = localStorage.getItem(STORAGE_INDEX_KEY);
      if (!raw) {
        return { sessions: [] };
      }
      return JSON.parse(raw);
    } catch {
      return { sessions: [] };
    }
  }

  private static saveIndex(index: SessionIndex): void {
    try {
      localStorage.setItem(STORAGE_INDEX_KEY, JSON.stringify(index));
    } catch (error) {
      logger.error("Failed to save session index:", error instanceof Error ? error : new Error(String(error)));
    }
  }

  private static updateIndex(
    sessionId: string,
    status: string,
    launchOrigin: string
  ): void {
    const index = this.getIndex();
    const existing = index.sessions.find((s) => s.sessionId === sessionId);

    if (existing) {
      existing.timestamp = Date.now();
      existing.status = status;
      existing.launchOrigin = launchOrigin;
    } else {
      index.sessions.push({
        sessionId,
        timestamp: Date.now(),
        status,
        launchOrigin,
      });
    }

    this.saveIndex(index);
  }

  private static removeFromIndex(sessionId: string): void {
    const index = this.getIndex();
    index.sessions = index.sessions.filter((s) => s.sessionId !== sessionId);
    this.saveIndex(index);
  }
}
