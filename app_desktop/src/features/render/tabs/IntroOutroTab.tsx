import { Lock } from "@phosphor-icons/react";

import { EmptyState } from "../../../components/ui";
import { iconSize, iconWeight } from "../../../components/ui/iconTokens";

import { TabProps } from "./_shared";

export function IntroOutroTab(_props: TabProps) {
  return (
    <div className="render-tab-locked">
      <EmptyState
        icon={<Lock size={iconSize.xl} weight={iconWeight.regular} />}
        title="Intro / Outro"
        description="Ghép sẵn intro và outro tự động vào đầu/cuối video. Tính năng thuộc giai đoạn 3 và đang được phát triển."
      />
    </div>
  );
}
