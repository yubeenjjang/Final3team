import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getOnsiteStatus } from "../api";
import { canvasToBlob } from "../shared/canvasExport";
import { composeFrame, loadPhoto } from "./composeFrame";
import { FRAME_COLORS } from "./frameColors";
import { PhotoFrameView } from "./PhotoFrameView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("../api", () => ({ getOnsiteStatus: vi.fn() }));
vi.mock("./composeFrame", async (original) => ({
  ...(await original<typeof import("./composeFrame")>()), composeFrame: vi.fn(), loadPhoto: vi.fn(),
}));
vi.mock("../shared/canvasExport", async (original) => ({
  ...(await original<typeof import("../shared/canvasExport")>()), canvasToBlob: vi.fn(),
}));

const FESTIVAL = "fst_000001";

describe("포토 프레임 화면", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue({ festival_id: FESTIVAL, name: "광안리 드론쇼", venue_name: "광안리" } as unknown as FestivalDetail);
    vi.mocked(getOnsiteStatus).mockResolvedValue({ onsite_available: true, server_now_ms: Date.UTC(2026, 11, 20, 10, 42) });
    vi.mocked(loadPhoto).mockResolvedValue({ width: 10, height: 10, close: vi.fn() } as unknown as ImageBitmap);
    vi.mocked(composeFrame).mockReset().mockReturnValue(document.createElement("canvas"));
    vi.mocked(canvasToBlob).mockResolvedValue(new Blob(["x"], { type: "image/jpeg" }));
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("사진을 고르면 서버로 보내지 않고 합성하고, 색을 바꾸면 같은 사진으로 다시 만든다", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { container } = render(<PhotoFrameView festivalId={FESTIVAL} />);
    await screen.findByRole("button", { name: "찍기" });
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(["x"], "a.jpg", { type: "image/jpeg" })] } });

    expect(await screen.findByRole("img", { name: "광안리 드론쇼 포토 프레임" })).toBeInTheDocument();
    expect(vi.mocked(composeFrame).mock.calls[0][1]).toEqual({
      color: FRAME_COLORS[0].hex, title: "광안리 드론쇼", place: "광안리", stamp: "2026.12.20 19:42",
    });

    fireEvent.click(screen.getByRole("button", { name: "검정" }));
    await waitFor(() => expect(composeFrame).toHaveBeenCalledTimes(2));
    expect(vi.mocked(composeFrame).mock.calls[1][1].color).toBe(FRAME_COLORS[2].hex);
    expect(loadPhoto).toHaveBeenCalledOnce();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("합성에 실패하면 안내하고 다시 찍을 수 있다", async () => {
    vi.mocked(loadPhoto).mockRejectedValueOnce(new Error("bad"));
    const { container } = render(<PhotoFrameView festivalId={FESTIVAL} />);
    await screen.findByRole("button", { name: "찍기" });
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(["x"], "a.txt")] } });
    expect(await screen.findByText(/사진을 합성하지 못했어요/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "찍기" })).toBeInTheDocument();
  });
});
