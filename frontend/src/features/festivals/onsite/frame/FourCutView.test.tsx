import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getOnsiteStatus } from "../api";
import { getBingo, getMyBingo, type BingoBoard } from "../bingo/api";
import { canvasToBlob } from "../shared/canvasExport";
import { composeCuts, loadFrameArt, loadPhoto, shrinkPhoto } from "./composeCuts";
import { clearCuts, loadCuts, saveCut } from "./cutStore";
import { FourCutView } from "./FourCutView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("../api", () => ({ getOnsiteStatus: vi.fn() }));
vi.mock("../bingo/api", () => ({ getBingo: vi.fn(), getMyBingo: vi.fn() }));
vi.mock("./cutStore", () => ({ loadCuts: vi.fn(), saveCut: vi.fn(), clearCuts: vi.fn() }));
vi.mock("./composeCuts", async (original) => ({
  ...(await original<typeof import("./composeCuts")>()), composeCuts: vi.fn(), loadFrameArt: vi.fn(), loadPhoto: vi.fn(), shrinkPhoto: vi.fn(),
}));
vi.mock("../shared/canvasExport", async (original) => ({
  ...(await original<typeof import("../shared/canvasExport")>()), canvasToBlob: vi.fn(),
}));

const FESTIVAL = "fst_000001";
const NOW = Date.UTC(2026, 11, 20, 10, 42);
const stored = (slot: number) => ({ slot, blob: new Blob([String(slot)]), takenAt: NOW - 1000 });

const board = (done: number, festivalId = FESTIVAL) => ({ board_id: "bgb_1", festival_id: festivalId, done }) as unknown as BingoBoard;

function choosePhoto(container: HTMLElement, input = "input[capture]") {
  fireEvent.change(container.querySelector(input)!, { target: { files: [new File(["x"], "a.jpg", { type: "image/jpeg" })] } });
}

describe("축제 네컷", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue({ festival_id: FESTIVAL, name: "광안리 드론쇼" } as unknown as FestivalDetail);
    vi.mocked(getOnsiteStatus).mockResolvedValue({ onsite_available: true, server_now_ms: NOW });
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [board(9)] });
    vi.mocked(getBingo).mockResolvedValue(board(9));
    vi.mocked(loadFrameArt).mockResolvedValue({} as never);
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
    fireEvent.click(await screen.findByRole("button", { name: "세 번째 칸 고르기" }));
    expect(screen.queryByText(/^(도착|공연|마무리)( 찍기)?$/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "사진 찍기" }));
    choosePhoto(container);
    expect(await screen.findByRole("img", { name: "세 번째 칸 사진" })).toBeInTheDocument();
    expect(screen.getByText("3컷만 더 찍으면 완성돼요")).toBeInTheDocument();
    expect(vi.mocked(saveCut).mock.calls[0]).toEqual([FESTIVAL, expect.objectContaining({ slot: 2 })]);
    expect(screen.queryByRole("button", { name: "네컷 완성하기" })).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("보관한 사진을 다시 불러와 완성하고, 고른 프레임으로 합성한다", async () => {
    vi.mocked(loadCuts).mockResolvedValue([3, 1, 0, 2].map(stored));
    render(<FourCutView festivalId={FESTIVAL} />);
    expect(await screen.findByRole("button", { name: "공연·불꽃" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "먹거리" }));
    fireEvent.click(screen.getByRole("button", { name: "네컷 완성하기" }));
    expect(await screen.findByRole("img", { name: "광안리 드론쇼 네컷 사진" })).toBeInTheDocument();
    expect(vi.mocked(composeCuts).mock.calls[0][1]).toEqual({
      theme: expect.objectContaining({ id: "food" }), title: "광안리 드론쇼", date: "2026.12.20",
    });
  });

  it("앨범에서 고른 사진을 넣고, 채운 칸도 바꿀 수 있다", async () => {
    vi.mocked(loadCuts).mockResolvedValue([0, 1, 2, 3].map(stored));
    const { container } = render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "두 번째 칸 바꾸기" }));
    fireEvent.click(screen.getByRole("button", { name: "두 번째 칸 앨범에서 고르기" }));
    choosePhoto(container, '[data-testid="album-input"]');
    await waitFor(() => expect(saveCut).toHaveBeenCalledWith(FESTIVAL, expect.objectContaining({ slot: 1 })));
    expect(container.querySelector('[data-testid="album-input"]')).not.toHaveAttribute("capture");
  });

  it("9칸을 채운 이 축제의 판이 없으면 잠겨 있다", async () => {
    vi.mocked(getMyBingo).mockResolvedValue({ boards: [board(8)] });
    const first = render(<FourCutView festivalId={FESTIVAL} />);
    expect(await screen.findByRole("link", { name: "빙고 하러 가기" })).toHaveAttribute("href", `/festivals/${FESTIVAL}/bingo`);
    expect(screen.queryByText("숨은 네컷")).toBeNull();
    first.unmount();

    vi.mocked(getBingo).mockResolvedValue(board(9, "fst_other"));
    render(<FourCutView festivalId={FESTIVAL} boardId="bgb_1" />);
    expect(await screen.findByText("빙고 9칸을 다 채우면 열려요.")).toBeInTheDocument();
  });

  it("로그인 전이면 로그인을 안내한다", async () => {
    vi.mocked(getMyBingo).mockRejectedValue(new ApiError({ status: 401, code: "AUTH_REQUIRED", message: "로그인 필요", requestId: "", retryable: false }));
    render(<FourCutView festivalId={FESTIVAL} />);
    expect(await screen.findByRole("link", { name: "로그인" })).toBeInTheDocument();
  });

  it("모두 지우기는 한 번 더 확인한 뒤에만 지운다", async () => {
    vi.mocked(loadCuts).mockResolvedValue([stored(0)]);
    render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "모두 지우기" }));
    expect(clearCuts).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "지우기" }));
    expect(await screen.findByRole("button", { name: "사진 찍기" })).toBeInTheDocument();
    expect(clearCuts).toHaveBeenCalledWith(FESTIVAL);
  });

  it("보관할 수 없는 브라우저에서도 찍을 수 있고, 닫기 전에 완성하라고 알린다", async () => {
    vi.mocked(loadCuts).mockRejectedValue(new Error("no idb"));
    vi.mocked(saveCut).mockRejectedValue(new Error("no idb"));
    const { container } = render(<FourCutView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "사진 찍기" }));
    choosePhoto(container);
    expect(await screen.findByText(/화면을 닫기 전에 네컷을 완성해 주세요/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "첫 번째 칸 사진" })).toBeInTheDocument();
  });
});
