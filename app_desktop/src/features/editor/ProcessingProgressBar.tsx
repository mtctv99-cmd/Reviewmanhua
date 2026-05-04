import React from 'react';
import './ProcessingProgressBar.css';

interface ProcessingProgressBarProps {
  /** Current progress (0-100) */
  progress: number;
  /** Status message */
  message: string;
  /** Is processing active */
  isActive: boolean;
}

export function ProcessingProgressBar({
  progress,
  message,
  isActive,
}: ProcessingProgressBarProps) {
  if (!isActive) {
    return null;
  }

  return (
    <div className="processing-progress-bar">
      <div className="processing-progress-content">
        <span className="processing-progress-message">{message}</span>
        <span className="processing-progress-percent">{Math.round(progress)}%</span>
      </div>
      <div className="processing-progress-track">
        <div
          className="processing-progress-fill"
          style={{ width: `${progress}%` }}
        />
      </div>
    </div>
  );
}
