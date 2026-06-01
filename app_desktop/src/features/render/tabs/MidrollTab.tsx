import { Lock } from "@phosphor-icons/react";

import { EmptyState } from "../../../components/ui";
import { iconSize, iconWeight } from "../../../components/ui/iconTokens";

import { TabProps } from "./_shared";

export function MidrollTab(_props: TabProps) {
  return (
    <div className="render-tab-locked">
      <EmptyState
        icon={<Lock size={iconSize.xl} weight={iconWeight.regular} />}
        title="Mid-roll"
        description="Chèn quảng bá hoặc logo bumper giữa video. Tính năng thuộc giai đoạn 3 và đang được phát triển."
      />
    </div>
  );
}
