import React from 'react';
import './BatchSizeSelector.css';

export interface BatchSizeSelectorProps {
  currentSize: 25 | 50 | 75 | 100;
  onSelect: (size: 25 | 50 | 75 | 100) => void;
  disabled?: boolean;
}

interface BatchSizeOption {
  value: 25 | 50 | 75 | 100;
  label: string;
  description: string;
  warning?: string;
}

const BATCH_SIZE_OPTIONS: BatchSizeOption[] = [
  {
    value: 25,
    label: '25 frames',
    description: 'Cân bằng - Phù hợp cho hầu hết trường hợp',
  },
  {
    value: 50,
    label: '50 frames',
    description: 'Nhanh hơn - Tốt cho chương dài',
  },
  {
    value: 75,
    label: '75 frames',
    description: 'Rất nhanh - Cần model mạnh',
    warning: 'Cần model mạnh và có thể tốn nhiều token',
  },
  {
    value: 100,
    label: '100 frames',
    description: 'Tối đa - Chỉ dùng cho model cao cấp',
    warning: 'Tốn rất nhiều token, chỉ dùng với model cao cấp',
  },
];

export function BatchSizeSelector({
  currentSize,
  onSelect,
  disabled = false,
}: BatchSizeSelectorProps) {
  const [isOpen, setIsOpen] = React.useState(false);
  const dropdownRef = React.useRef<HTMLDivElement>(null);

  // Close dropdown when clicking outside
  React.useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };

    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [isOpen]);

  const currentOption = BATCH_SIZE_OPTIONS.find(opt => opt.value === currentSize);

  const handleSelect = (size: 25 | 50 | 75 | 100) => {
    onSelect(size);
    setIsOpen(false);
  };

  return (
    <div className="batch-size-selector" ref={dropdownRef}>
      <button
        className="batch-size-selector__trigger"
        onClick={() => !disabled && setIsOpen(!isOpen)}
        disabled={disabled}
        type="button"
      >
        <span className="batch-size-selector__label">Batch:</span>
        <span className="batch-size-selector__value">{currentOption?.label || '25 frames'}</span>
        <span className={`batch-size-selector__arrow ${isOpen ? 'open' : ''}`}>▼</span>
      </button>

      {isOpen && (
        <div className="batch-size-selector__dropdown">
          {BATCH_SIZE_OPTIONS.map(option => (
            <button
              key={option.value}
              className={`batch-size-selector__option ${
                option.value === currentSize ? 'selected' : ''
              } ${option.warning ? 'has-warning' : ''}`}
              onClick={() => handleSelect(option.value)}
              type="button"
            >
              <div className="batch-size-selector__option-header">
                <span className="batch-size-selector__option-label">{option.label}</span>
                {option.value === currentSize && (
                  <span className="batch-size-selector__option-check">✓</span>
                )}
              </div>
              <div className="batch-size-selector__option-description">
                {option.description}
              </div>
              {option.warning && (
                <div className="batch-size-selector__option-warning">
                  ⚠️ {option.warning}
                </div>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
