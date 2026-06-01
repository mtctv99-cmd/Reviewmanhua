import { Lock } from "@phosphor-icons/react";

import { EmptyState } from "../../../components/ui";
import { iconSize, iconWeight } from "../../../components/ui/iconTokens";

import { TabProps } from "./_shared";

export function BgmTab(_props: TabProps) {
  return (
    <div className="render-tab-locked">
      <EmptyState
        icon={<Lock size={iconSize.xl} weight={iconWeight.regular} />}
        title="Nhạc nền (BGM)"
        description="Thêm nhạc nền và tự động giảm âm khi có thoại (ducking). Tính năng thuộc giai đoạn 3 và đang được phát triển."
      />
    </div>
  );
}
