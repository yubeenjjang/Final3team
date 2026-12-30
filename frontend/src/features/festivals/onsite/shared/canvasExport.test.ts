import { describe, expect, it, vi } from "vitest";

import { downloadBlob, fontsReady } from "./canvasExport";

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

describe("글꼴 기다리기", () => {
  it("글꼴이 끝내 안 와도 정한 시간 뒤에는 이미지를 만들 수 있다", async () => {
    vi.useFakeTimers();
    Object.defineProperty(document, "fonts", { value: { ready: new Promise(() => undefined) }, configurable: true });
    const done = vi.fn();
    void fontsReady(1500).then(done);
    await vi.advanceTimersByTimeAsync(1400);
    expect(done).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(100);
    expect(done).toHaveBeenCalled();
    Reflect.deleteProperty(document, "fonts");
    vi.useRealTimers();
  });
});
