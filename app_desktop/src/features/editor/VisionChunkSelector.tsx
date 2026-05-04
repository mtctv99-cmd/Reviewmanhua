import React from 'react';
import './VisionChunkSelector.css';

export interface VisionChunkSelectorProps {
  currentSize: 3 | 5 | 10;
  onSelect: (size: 3 | 5 | 10) => void;
  disabled?: boolean;
}

interface VisionChunkOption {
  value: 3 | 5 | 10;
  label: string;
  description: string;
  warning?: string;
}

const VISION_CHUNK_OPTIONS: VisionChunkOption[] = [
  {
    value: 3,
    label: '3 ảnh',
    description: 'An toàn - Ít tốn token, phù hợp model thường',
  },
  {
    value: 5,
    label: '5 ảnh',
    description: 'Cân bằng - Phù hợp cho hầu hết trường hợp',
  },
  {
    value: 10,
    label: '10 ảnh',
    description: 'Nhanh - Cần model mạnh và nhiều token',
    warning: 'Tốn nhiều token, chỉ dùng với model cao cấp',
  },
];

export function VisionChunkSelector({
  currentSize,
  onSelect,
  disabled = false,
}: VisionChunkSelectorProps) {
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

  const currentOption = VISION_CHUNK_OPTIONS.find(opt => opt.value === currentSize);

  const handleSelect = (size: 3 | 5 | 10) => {
    onSelect(size);
    setIsOpen(false);
  };

  return (
    <div className="vision-chunk-selector" ref={dropdownRef}>
      <button
        className="vision-chunk-selector__trigger"
        onClick={() => !disabled && setIsOpen(!isOpen)}
        disabled={disabled}
        type="button"
      >
        <span className="vision-chunk-selector__label">Vision:</span>
        <span className="vision-chunk-selector__value">{currentOption?.label || '5 ảnh'}</span>
        <span className={`vision-chunk-selector__arrow ${isOpen ? 'open' : ''}`}>▼</span>
      </button>

      {isOpen && (
        <div className="vision-chunk-selector__dropdown">
          {VISION_CHUNK_OPTIONS.map(option => (
            <button
              key={option.value}
              className={`vision-chunk-selector__option ${
                option.value === currentSize ? 'selected' : ''
              } ${option.warning ? 'has-warning' : ''}`}
              onClick={() => handleSelect(option.value)}
              type="button"
            >
              <div className="vision-chunk-selector__option-header">
                <span className="vision-chunk-selector__option-label">{option.label}</span>
                {option.value === currentSize && (
                  <span className="vision-chunk-selector__option-check">✓</span>
                )}
              </div>
              <div className="vision-chunk-selector__option-description">
                {option.description}
              </div>
              {option.warning && (
                <div className="vision-chunk-selector__option-warning">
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
