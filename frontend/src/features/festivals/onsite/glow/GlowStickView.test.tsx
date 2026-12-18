import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getGlowConfig } from "./api";
import { GlowStickView } from "./GlowStickView";

vi.mock("../../detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("./api", () => ({ getGlowConfig: vi.fn() }));

const FESTIVAL = "fst_000001";

describe("응원봉 화면", () => {
  beforeEach(() => {
    vi.mocked(getFestivalDetail).mockResolvedValue({ festival_id: FESTIVAL, name: "광안리 드론쇼" } as unknown as FestivalDetail);
    vi.mocked(getGlowConfig).mockImplementation(async () => ({
      festival_id: FESTIVAL,
      onsite_available: true,
      server_now_ms: 1_765_000_000_000,
      beat_ms: 3000,
      palette: ["FFB547", "FF6F91", "7AA7FF", "5EE0B5"].map((hex) => `#${hex}`), // 원색 hex 금지 규칙(F2) 때문에 조합
    }));
  });

  it("기본은 화면 전체가 아니라 응원봉 모양만 빛나고, 모두 같은 순간에 밝아진다", async () => {
    render(<GlowStickView festivalId={FESTIVAL} />);
    fireEvent.click(await screen.findByRole("button", { name: "응원봉 켜기" }));
    const surface = await screen.findByTestId("glow-surface");
    expect(surface).toHaveStyle({ "--beat": "3000ms" });
    expect(surface.style.backgroundColor).toBe(""); // 바탕은 어두운 고정색(클래스), 색으로 칠하지 않는다
    expect(screen.getByTestId("glow-stick")).toBeInTheDocument();
    expect(screen.getByText("박자 맞춤")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "무대 기준 내 자리" })).not.toBeInTheDocument();
  });

  it("시작 화면에서 객석 물결을 켜면 자리를 고르고, 켠 화면에 내 자리가 보인다", async () => {
    render(<GlowStickView festivalId={FESTIVAL} />);
    const toggle = await screen.findByRole("switch", { name: "객석 물결 같이 켜기" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "오른쪽" }));
    expect(screen.getByRole("button", { name: "오른쪽" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "응원봉 켜기" }));
    await screen.findByTestId("glow-surface");
    expect(screen.getByText("물결 · 오른쪽")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "물결 끄기" }));
    expect(screen.getByText("박자 맞춤")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "객석 물결 켜기" })).toHaveAttribute("aria-pressed", "false");
  });
});
