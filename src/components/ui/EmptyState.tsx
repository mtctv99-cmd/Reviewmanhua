import React from 'react';
import { Card } from './Card';

export interface EmptyStateProps {
  title: string;
  description: string;
  icon?: React.ReactNode;
  actionButton?: React.ReactNode;
}

export function EmptyState({ title, description, icon, actionButton }: EmptyStateProps) {
  return (
    <Card className="empty-state-card">
      <div className="empty-state-content">
        {icon && <div className="empty-state-icon">{icon}</div>}
        <h3 className="empty-state-title">{title}</h3>
        <p className="empty-state-description">{description}</p>
        {actionButton && <div className="empty-state-action">{actionButton}</div>}
      </div>
    </Card>
  );
}