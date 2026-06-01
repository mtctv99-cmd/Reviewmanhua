import { useState } from "react";

import { Warning } from "@phosphor-icons/react";

import { Button } from "./ui";
import { iconSize, iconWeight } from "./ui/iconTokens";
import { logger } from "../lib/logger";

interface ErrorDisplayProps {
  error: Error | string;
  onRetry?: () => void;
  onDismiss?: () => void;
}

/**
 * Reusable error display component for showing errors with retry/dismiss actions.
 *
 * Usage:
 * ```tsx
 * const [error, setError] = useState<Error | null>(null);
 *
 * if (error) {
 *   return <ErrorDisplay error={error} onRetry={handleRetry} onDismiss={() => setError(null)} />;
 * }
 * ```
 */
export function ErrorDisplay({ error, onRetry, onDismiss }: ErrorDisplayProps) {
  const errorMessage = typeof error === "string" ? error : error.message;

  return (
    <div className="error-display" role="alert">
      <div className="error-display-content">
        <div className="error-icon" aria-hidden>
          <Warning size={iconSize.lg} weight={iconWeight.fill} />
        </div>
        <div className="error-text">
          <h3>Lỗi</h3>
          <p>{errorMessage}</p>
        </div>
        <div className="error-actions">
          {onRetry ? (
            <Button variant="secondary" size="sm" onClick={onRetry}>
              Thử lại
            </Button>
          ) : null}
          {onDismiss ? (
            <Button variant="ghost" size="sm" onClick={onDismiss}>
              Đóng
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/**
 * Hook for managing error state with automatic logging.
 */
export function useErrorHandler() {
  const [error, setErrorState] = useState<Error | null>(null);

  const setError = (err: Error | string) => {
    const errorObj = typeof err === "string" ? new Error(err) : err;
    logger.error("Error occurred", errorObj);
    setErrorState(errorObj);
  };

  const clearError = () => {
    setErrorState(null);
  };

  const withErrorHandling = <T,>(fn: () => Promise<T>) => {
    return async () => {
      try {
        clearError();
        return await fn();
      } catch (err) {
        setError(err instanceof Error ? err : new Error(String(err)));
        throw err;
      }
    };
  };

  return { error, setError, clearError, withErrorHandling };
}
