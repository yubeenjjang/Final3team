import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getOnsiteStatus } from "../api";
import { canvasToBlob } from "../shared/canvasExport";
import { composeCuts, loadPhoto, shrinkPhoto } from "./composeCuts";
import { clearCuts, loadCuts, saveCut } from "./cutStore";
import { PAPER_COLORS } from "./frameColors";
import { FourCutView } from "./FourCutView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("../api", () => ({ getOnsiteStatus: vi.fn() }));
vi.mock("./cutStore", () => ({ loadCuts: vi.fn(), saveCut: vi.fn(), clearCuts: vi.fn() }));
vi.mock("./composeCuts", async (original) => ({
  ...(await original<typeof import("./composeCuts")>()), composeCuts: vi.fn(), loadPhoto: vi.fn(), shrinkPhoto: vi.fn(),
}));
vi.mock("../shared/canvasExport", async (original) => ({
  ...(await original<typeof import("../shared/canvasExport")>()), canvasToBlob: vi.fn(),
}));

const FESTIVAL = "fst_000001";
const NOW = Date.UTC(2026, 11, 20, 10, 42);
const stored = (slot: number) => ({ slot, blob: new Blob([String(slot)]), takenAt: NOW - 1000 });

function choosePhoto(container: HTMLElement) {
  fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(["x"], "a.jpg", { type: "image/jpeg" })] } });
}

describe("축제 네컷", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue({ festival_id: FESTIVAL, name: "광안리 드론쇼" } as unknown as FestivalDetail);
    vi.mocked(getOnsiteStatus).mockResolvedValue({ onsite_available: true, server_now_ms: NOW });
    vi.mocked(loadPhoto).mockResolvedValue({ width: 10, height: 10, close: vi.fn() } as unknown as ImageBitmap);
    vi.mocked(shrinkPhoto).mockResolvedValue(new Blob(["s"]));
    vi.mocked(loadCuts).mockResolvedValue([]);
    vi.mocked(saveCut).mockReset().mockResolvedValue(undefined);
    vi.mocked(clearCuts).mockReset().mockResolvedValue(undefined);
    vi.mocked(composeCuts).mockReset().mockReturnValue(document.createElement("canvas"));
    vi.mocked(canvasToBlob).mockResolvedValue(new Blob(["x"], { type: "image/jpeg" }));
    vi.stubGlobal("createImageBitmap", vi.fn(async () => ({ width: 1, height: 1, close: vi.fn() })));
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("고른 칸에 사진을 넣고 기기에만 보관한다", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { container } = render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "공연 찍기" }));
    choosePhoto(container);
    expect(await screen.findByRole("img", { name: "공연 사진" })).toBeInTheDocument();
    expect(screen.getByText("3컷만 더 찍으면 완성돼요")).toBeInTheDocument();
    expect(vi.mocked(saveCut).mock.calls[0]).toEqual([FESTIVAL, expect.objectContaining({ slot: 2 })]);
    expect(screen.queryByRole("button", { name: "네컷 완성하기" })).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("보관한 사진을 다시 불러와 완성하고, 모양과 종이 색을 바꾼다", async () => {
    vi.mocked(loadCuts).mockResolvedValue([3, 1, 0, 2].map(stored));
    render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "네컷 완성하기" }));
    expect(await screen.findByRole("img", { name: "광안리 드론쇼 네컷 사진" })).toBeInTheDocument();
    expect(vi.mocked(composeCuts).mock.calls[0][1]).toEqual({
      paper: PAPER_COLORS[0].hex, shape: "strip", title: "광안리 드론쇼", date: "2026.12.20",
    });
    fireEvent.click(screen.getByRole("button", { name: "네모" }));
    fireEvent.click(screen.getByRole("button", { name: "검정 종이" }));
    await waitFor(() => expect(vi.mocked(composeCuts).mock.lastCall?.[1]).toMatchObject({ paper: PAPER_COLORS[1].hex, shape: "square" }));
  });

  it("모두 지우기는 한 번 더 확인한 뒤에만 지운다", async () => {
    vi.mocked(loadCuts).mockResolvedValue([stored(0)]);
    render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "모두 지우기" }));
    expect(clearCuts).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "지우기" }));
    expect(await screen.findByRole("button", { name: "도착 찍기" })).toBeInTheDocument();
    expect(clearCuts).toHaveBeenCalledWith(FESTIVAL);
  });

  it("보관할 수 없는 브라우저에서도 찍을 수 있고, 닫기 전에 완성하라고 알린다", async () => {
    vi.mocked(loadCuts).mockRejectedValue(new Error("no idb"));
    vi.mocked(saveCut).mockRejectedValue(new Error("no idb"));
    const { container } = render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "도착 찍기" }));
    choosePhoto(container);
    expect(await screen.findByText(/화면을 닫기 전에 네컷을 완성해 주세요/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "도착 사진" })).toBeInTheDocument();
  });
});
