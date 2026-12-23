import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CropSectionSidebar } from "../CropSectionSidebar";

describe("CropSectionSidebar", () => {
  const sections = [
    { index: 0, start: 0, end: 500, height: 500 },
    { index: 1, start: 500, end: 1000, height: 500 },
    { index: 2, start: 1000, end: 1600, height: 600 },
    { index: 3, start: 1600, end: 3600, height: 2000 },
  ];

  it("hiển thị đúng số khúc lấy/tổng và gộp các khúc loại kề nhau", () => {
    const onToggleExclude = vi.fn();
    const onToggleExcludeGroup = vi.fn();
    const onScrollToSection = vi.fn();

    render(
      <CropSectionSidebar
        sections={sections}
        excludedSections={[1, 2]}
        onToggleExclude={onToggleExclude}
        onToggleExcludeGroup={onToggleExcludeGroup}
        onScrollToSection={onScrollToSection}
      />,
    );

    expect(screen.getByText("Lấy: 2/4")).toBeTruthy();
    // Khúc index 1 và 2 kề nhau -> gộp thành 1 nhóm "#1–#2"
    const groupText = screen.getByText("#1–#2");
    expect(groupText).toBeTruthy();

    fireEvent.click(groupText);
    expect(onScrollToSection).toHaveBeenCalledWith(500, 1600);
  });

  it("gọi onToggleExcludeGroup khi bấm toggle nhóm khúc loại gộp", () => {
    const onToggleExcludeGroup = vi.fn();

    render(
      <CropSectionSidebar
        sections={sections}
        excludedSections={[1, 2]}
        onToggleExclude={vi.fn()}
        onToggleExcludeGroup={onToggleExcludeGroup}
        onScrollToSection={vi.fn()}
      />,
    );

    const toggleBtn = screen.getByLabelText("Bỏ loại cả cụm");
    fireEvent.click(toggleBtn);
    expect(onToggleExcludeGroup).toHaveBeenCalledWith([1, 2]);
  });

  it("lọc theo ngưỡng khi bật 'Chỉ hiện khúc dài hơn'", () => {
    render(
      <CropSectionSidebar
        sections={sections}
        excludedSections={[]}
        onToggleExclude={vi.fn()}
        onScrollToSection={vi.fn()}
      />,
    );

    const checkbox = screen.getByRole("checkbox");
    fireEvent.click(checkbox);

    // Ngưỡng mặc định 1800px -> chỉ còn khúc dài 2000px (frame_0004.jpg)
    expect(screen.queryByText("frame_0001.jpg")).toBeNull();
    expect(screen.getByText("frame_0004.jpg")).toBeTruthy();
  });
});
