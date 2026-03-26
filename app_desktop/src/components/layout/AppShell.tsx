import type { ReactNode } from "react";

import type { AppView } from "../../app/App";

type AppShellProps = {
  currentView: AppView;
  children: ReactNode;
};

export function AppShell({ currentView, children }: AppShellProps) {
  return (
    <div className={`app-shell app-shell-${currentView}`}>
      <main className={`app-content app-content-${currentView}`}>{children}</main>
    </div>
  );
}
