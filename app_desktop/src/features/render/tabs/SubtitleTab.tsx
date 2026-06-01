import { Lock } from "@phosphor-icons/react";

import { EmptyState } from "../../../components/ui";
import { iconSize, iconWeight } from "../../../components/ui/iconTokens";

import { TabProps } from "./_shared";

export function SubtitleTab(_props: TabProps) {
  return (
    <div className="render-tab-locked">
      <EmptyState
        icon={<Lock size={iconSize.xl} weight={iconWeight.regular} />}
        title="Phụ đề tự động"
        description="Tự sinh phụ đề theo lời thoại, chọn font, cỡ chữ, màu và vị trí. Tính năng thuộc giai đoạn 2 và đang được phát triển."
      />
    </div>
  );
}
