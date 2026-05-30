import { Circle, CheckCircle, XCircle } from '@phosphor-icons/react';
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
      {status === 'processing' && <Circle size={16} weight="regular" aria-hidden />}
      {status === 'completed' && <CheckCircle size={16} weight="fill" aria-hidden />}
      {status === 'failed' && <XCircle size={16} weight="fill" aria-hidden />}
    </div>
  );
}
