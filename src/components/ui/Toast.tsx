import { useState, useEffect } from "react";
import "./Toast.css";

type ToastType = "success" | "error" | "info" | "loading";

interface ToastItem {
  id: string;
  message: string;
  type: ToastType;
}

let listeners: Array<(items: ToastItem[]) => void> = [];
let toasts: ToastItem[] = [];

function notify() {
  listeners.forEach((l) => l([...toasts]));
}

export function Toaster() {
  const [items, setItems] = useState<ToastItem[]>([]);

  useEffect(() => {
    listeners.push(setItems);
    return () => {
      listeners = listeners.filter((l) => l !== setItems);
    };
  }, []);

  if (items.length === 0) return null;

  return (
    <div
      style={{
        position: "fixed",
        bottom: 24,
        right: 24,
        display: "flex",
        flexDirection: "column",
        gap: 8,
        zIndex: 99999,
        pointerEvents: "none",
      }}
    >
      {items.map((t) => (
        <div
          key={t.id}
          className="pixel-card mk-toast-bar"
          style={{
            padding: "10px 16px",
            background: "var(--bg-elevated)",
            color: "var(--text-primary)",
            border: "1px solid var(--border-default)", borderRadius: "var(--radius-md)",
            boxShadow: "var(--emboss-up), var(--shadow-lg)",
            fontSize: 13,
            fontWeight: 500,
            display: "flex",
            alignItems: "center",
            gap: 8,
            minWidth: 260,
            pointerEvents: "auto",
          }}
        >
          <span>
            {t.type === "success" && "✅"}
            {t.type === "error" && "❌"}
            {t.type === "loading" && "⏳"}
            {t.type === "info" && "ℹ️"}
          </span>
          <span>{t.message}</span>
        </div>
      ))}
    </div>
  );
}

function addToast(type: ToastType, message: string, duration = 3000): string {
  const id = Math.random().toString(36).substring(2, 9);
  toasts.push({ id, message, type });
  notify();
  if (type !== "loading" && duration > 0) {
    setTimeout(() => {
      showToast.dismiss(id);
    }, duration);
  }
  return id;
}

export const showToast = {
  success: (message: string) => addToast("success", message),
  error: (message: string) => addToast("error", message),
  info: (message: string) => addToast("info", message),
  loading: (message: string) => addToast("loading", message, 0),
  promise: async <T,>(
    promise: Promise<T>,
    messages: { loading: string; success: string; error: string }
  ): Promise<T> => {
    const id = addToast("loading", messages.loading, 0);
    try {
      const res = await promise;
      showToast.dismiss(id);
      showToast.success(messages.success);
      return res;
    } catch (err) {
      showToast.dismiss(id);
      showToast.error(messages.error);
      throw err;
    }
  },
  custom: (message: string) => addToast("info", message),
  dismiss: (toastId?: string) => {
    if (toastId) {
      toasts = toasts.filter((t) => t.id !== toastId);
    } else {
      toasts = [];
    }
    notify();
  },
};
