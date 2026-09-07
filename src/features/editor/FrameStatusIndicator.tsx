import { Circle, CheckCircle, XCircle } from '@phosphor-icons/react';
import './FrameStatusIndicator.css';

interface FrameStatusIndicatorProps {
  /** Frame processing status */
  status: 'idle' | 'processing' | 'completed' | 'failed';
  /** Show indicator */
  show: boolean;
}

const STATUS_LABEL: Record<'processing' | 'completed' | 'failed', string> = {
  processing: 'Đang xử lý',
  completed: 'Hoàn tất',
  failed: 'Lỗi',
};

export function FrameStatusIndicator({ status, show }: FrameStatusIndicatorProps) {
  if (!show || status === 'idle') {
    return null;
  }

  const label = STATUS_LABEL[status];

  return (
    <div
      className={`frame-status-indicator frame-status-${status}`}
      role="status"
      aria-label={label}
      title={label}
    >
      {status === 'processing' && <Circle size={16} weight="regular" className="frame-status-spinner" aria-hidden />}
      {status === 'completed' && <CheckCircle size={16} weight="fill" aria-hidden />}
      {status === 'failed' && <XCircle size={16} weight="fill" aria-hidden />}
      <span className="sr-only">{label}</span>
    </div>
  );
}