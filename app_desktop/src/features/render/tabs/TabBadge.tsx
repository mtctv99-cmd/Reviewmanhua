export function TabBadge({ phase }: { phase: 1 | 2 | 3 }) {
  if (phase === 1 || phase === 2) return null;
  return (
    <span className="render-tab-badge" title="Tính năng đang phát triển">
      🔒
    </span>
  );
}
