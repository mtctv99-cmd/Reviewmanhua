import React from 'react';
import './FrameStatusIndicator.css';

interface FrameStatusIndicatorProps {
  /** Frame processing status */
  status: 'idle' | 'processing' | 'completed' | 'failed';
  /** Show indicator */
  show: boolean;
}

export function FrameStatusIndicator({ status, show }: FrameStatusIndicatorProps) {
  if (!show || status === 'idle') {
    return null;
  }

  return (
    <div className={`frame-status-indicator frame-status-${status}`}>
      {status === 'processing' && (
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <circle
            cx="8"
            cy="8"
            r="6"
            stroke="currentColor"
            strokeWidth="2"
            strokeDasharray="8 4"
            className="frame-status-spinner"
          />
        </svg>
      )}
      {status === 'completed' && (
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <circle cx="8" cy="8" r="7" fill="var(--success)" />
          <path
            d="M5 8L7 10L11 6"
            stroke="white"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      )}
      {status === 'failed' && (
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
          <circle cx="8" cy="8" r="7" fill="var(--error)" />
          <path
            d="M6 6L10 10M10 6L6 10"
            stroke="white"
            strokeWidth="2"
            strokeLinecap="round"
          />
        </svg>
      )}
    </div>
  );
}
