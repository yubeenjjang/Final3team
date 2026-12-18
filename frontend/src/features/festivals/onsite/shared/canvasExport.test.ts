import { describe, expect, it, vi } from "vitest";

import { downloadBlob } from "./canvasExport";

describe("저장과 공유는 따로", () => {
  it("저장은 공유를 지원하는 기기에서도 공유 창을 열지 않고 내려받는다", () => {
    const share = vi.fn();
    Object.defineProperty(navigator, "share", { value: share, configurable: true });
    Object.defineProperty(navigator, "canShare", { value: () => true, configurable: true });
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    downloadBlob(new Blob(["x"], { type: "image/jpeg" }), "frame.jpg");
    expect(click).toHaveBeenCalledTimes(1);
    expect(share).not.toHaveBeenCalled();
    click.mockRestore();
  });
});
