import React from 'react';
import './TextArea.css';

export interface TextAreaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  hint?: string;
  error?: string;
  fullWidth?: boolean;
}

export function TextArea({
  label,
  hint,
  error,
  fullWidth = false,
  className = '',
  id,
  ...props
}: TextAreaProps) {
  const textareaId = id || `textarea-${Math.random().toString(36).substr(2, 9)}`;

  return (
    <div className={`textarea-wrapper ${fullWidth ? 'full-width' : ''} ${className}`}>
      {label && <label htmlFor={textareaId} className="textarea-label">{label}</label>}
      <textarea
        id={textareaId}
        className={`textarea ${error ? 'textarea-error' : ''}`}
        {...props}
      />
      {hint && <span className="textarea-hint">{hint}</span>}
      {error && <span className="textarea-error">{error}</span>}
    </div>
  );
}