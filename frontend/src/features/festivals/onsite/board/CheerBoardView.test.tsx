import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getOnsiteStatus } from "../api";
import { BOARD_COLORS, PALETTE, contrastRatio, marquee } from "./boardOptions";
import { CheerBoardView } from "./CheerBoardView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("../api", () => ({ getOnsiteStatus: vi.fn() }));

const FESTIVAL = "fst_000001";

describe("전광판", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue({ festival_id: FESTIVAL, name: "광안리 드론쇼" } as unknown as FestivalDetail);
    vi.mocked(getOnsiteStatus).mockResolvedValue({ onsite_available: true, server_now_ms: 1_765_000_000_000 });
  });

  it("고른 문구를 전체 화면으로 띄우고, 멈추고, 끈다", async () => {
    render(<CheerBoardView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "여기야!" }));
    fireEvent.click(screen.getByRole("button", { name: "전체 화면으로 띄우기" }));
    const stage = screen.getByRole("dialog", { name: "전광판" });
    expect(within(stage).getByRole("img", { name: "여기야!" })).toBeInTheDocument();
    expect(stage.querySelector(".board-run")).not.toBeNull();
    fireEvent.click(within(stage).getByRole("button", { name: "멈추기" }));
    expect(stage.querySelector(".board-run")).toBeNull();
    fireEvent.click(within(stage).getByRole("button", { name: "끄기" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "여기야!" })).toHaveAttribute("aria-pressed", "true");
  });

  it("직접 쓴 문구를 띄우고, 빈 문구면 띄울 수 없다", async () => {
    render(<CheerBoardView festivalId={FESTIVAL} />);
    const input = await screen.findByRole("textbox", { name: /직접 쓰기/ });
    expect(input).toHaveAttribute("maxlength", "12");
    fireEvent.change(input, { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "전체 화면으로 띄우기" })).toBeDisabled();
    fireEvent.change(input, { target: { value: "수다수다 화이팅" } });
    fireEvent.click(screen.getByRole("button", { name: "전체 화면으로 띄우기" }));
    expect(within(screen.getByRole("dialog")).getByRole("img", { name: "수다수다 화이팅" })).toBeInTheDocument();
  });

  it("바탕색과 글자색을 따로 골라 띄우고, 정해진 색으로도 돌아갈 수 있다", async () => {
    render(<CheerBoardView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "색 직접 고르기" }));
    fireEvent.click(screen.getByRole("button", { name: "바탕색 파랑" }));
    fireEvent.change(screen.getByLabelText("글자색 다른 색"), { target: { value: PALETTE[2].hex.toLowerCase() } });
    const sign = screen.getByRole("img", { name: "앵콜!" });
    expect(sign).toHaveStyle({ backgroundColor: PALETTE[6].hex });
    expect(sign.querySelector(".board-run")).toHaveStyle({ color: PALETTE[2].hex });

    fireEvent.click(screen.getByRole("button", { name: "전체 화면으로 띄우기" }));
    expect(within(screen.getByRole("dialog")).getByRole("img")).toHaveStyle({ backgroundColor: PALETTE[6].hex });
    fireEvent.click(screen.getByRole("button", { name: "끄기" }));

    fireEvent.click(screen.getByRole("button", { name: BOARD_COLORS[1].name }));
    expect(screen.getByRole("img", { name: "앵콜!" })).toHaveStyle({ backgroundColor: BOARD_COLORS[1].ground });
    expect(screen.queryByRole("group", { name: "바탕색" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "색 직접 고르기" })); // 고른 조합을 기억한다
    expect(screen.getByRole("button", { name: "바탕색 파랑" })).toHaveAttribute("aria-pressed", "true");
  });

  it("글자가 안 보이는 조합이면 알려 주고, 정해진 색 3가지는 모두 잘 보인다", async () => {
    for (const c of BOARD_COLORS) expect(contrastRatio(c.ground, c.ink)).toBeGreaterThan(4.5);
    render(<CheerBoardView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "색 직접 고르기" }));
    expect(screen.queryByText(/멀리서 잘 안 보여요/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "글자색 검정" }));
    expect(screen.getByText(/멀리서 잘 안 보여요/)).toBeInTheDocument();
  });

  it("진행 중이 아닌 축제에서는 열지 않는다", async () => {
    vi.mocked(getOnsiteStatus).mockResolvedValueOnce({ onsite_available: false, server_now_ms: 0 });
    render(<CheerBoardView festivalId={FESTIVAL} />);
    expect(await screen.findByText("전광판은 축제가 진행 중일 때만 쓸 수 있어요.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "전체 화면으로 띄우기" })).toBeNull();
  });

  it("문구 길이와 상관없이 같은 속도로 흐르고, 짧은 문구는 더 이어 붙인다", () => {
    const short = marquee("와");
    const long = marquee("가나다라마바사아자차카타");
    expect(short.copies).toBeGreaterThan(long.copies);
    expect(long.copies).toBeGreaterThanOrEqual(2);
    expect(long.durationSec / (12 * 0.85 + 0.6)).toBeCloseTo(short.durationSec / (0.85 + 0.6), 1);
  });
});
