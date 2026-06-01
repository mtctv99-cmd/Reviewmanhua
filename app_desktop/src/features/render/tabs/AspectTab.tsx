import { Lock } from "@phosphor-icons/react";

import { EmptyState } from "../../../components/ui";
import { iconSize, iconWeight } from "../../../components/ui/iconTokens";

import { TabProps } from "./_shared";

export function AspectTab(_props: TabProps) {
  return (
    <div className="render-tab-locked">
      <EmptyState
        icon={<Lock size={iconSize.xl} weight={iconWeight.regular} />}
        title="Tỉ lệ khung hình"
        description="Xuất video theo tỉ lệ 9:16 (dọc) hoặc 1:1 (vuông) ngoài 16:9. Tính năng thuộc giai đoạn 2 và đang được phát triển."
      />
    </div>
  );
}
