import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WebcamCapture, pickCaptureMode } from "./WebcamCapture";

function mockGetUserMedia(impl: () => Promise<MediaStream>) {
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: vi.fn(impl) } });
}

afterEach(() => {
  Reflect.deleteProperty(navigator, "mediaDevices");
});

describe("사진 받는 방법 고르기", () => {
  it("휴대폰(터치 화면)은 기기 카메라 앱", () => {
    expect(pickCaptureMode({ coarsePointer: true, hasGetUserMedia: true })).toBe("camera-app");
  });
  it("노트북은 웹캠", () => {
    expect(pickCaptureMode({ coarsePointer: false, hasGetUserMedia: true })).toBe("webcam");
  });
  it("웹캠을 못 쓰는 브라우저는 파일 고르기", () => {
    expect(pickCaptureMode({ coarsePointer: false, hasGetUserMedia: false })).toBe("file");
  });
});

describe("웹캠으로 찍기", () => {
  it("닫으면 웹캠을 끈다", async () => {
    const stop = vi.fn();
    mockGetUserMedia(async () => ({ getTracks: () => [{ stop }] }) as unknown as MediaStream);
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const { unmount } = render(<WebcamCapture onCapture={vi.fn()} onCancel={vi.fn()} onPickFile={vi.fn()} />);
    await screen.findByText("웹캠을 켜는 중…");
    await vi.waitFor(() => expect(navigator.mediaDevices.getUserMedia).toHaveBeenCalledOnce());
    await Promise.resolve();
    unmount();
    expect(stop).toHaveBeenCalledOnce();
  });

  it("영상이 준비되기 전에는 [찍기]를 누를 수 없다", () => {
    mockGetUserMedia(() => new Promise(() => undefined));
    render(<WebcamCapture onCapture={vi.fn()} onCancel={vi.fn()} onPickFile={vi.fn()} />);
    expect(screen.getByRole("button", { name: "찍기" })).toBeDisabled();
  });

  it("권한 거부·웹캠 없음이면 사진 파일 고르기 버튼을 보여 준다", async () => {
    mockGetUserMedia(() => Promise.reject(new DOMException("denied", "NotAllowedError")));
    const onPickFile = vi.fn();
    render(<WebcamCapture onCapture={vi.fn()} onCancel={vi.fn()} onPickFile={onPickFile} />);
    fireEvent.click(await screen.findByRole("button", { name: "사진 파일 고르기" }));
    expect(onPickFile).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "찍기" })).toBeNull();
  });
});
