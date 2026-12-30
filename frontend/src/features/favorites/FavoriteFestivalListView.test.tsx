import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearAuthSession, resetAuthStateForTest, setAuthSession } from "@/lib/api/auth";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { listFavorites, removeFavorite } from "./api";
import { FavoriteButton } from "./FavoriteButton";
import { FavoriteFestivalListView } from "./FavoriteFestivalListView";

vi.mock("./api", () => ({
  listFavorites: vi.fn(),
  saveFavorite: vi.fn(),
  removeFavorite: vi.fn(),
}));
vi.mock("@/features/festivals/detail/api", () => ({ getFestivalDetail: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  usePathname: () => "/festivals/favorites",
}));

const saved = {
  festival_id: "fst_saved",
  name: "찜한 빛축제",
  thumbnail_url: "/saved-thumb.png",
  image_credit: "한국관광공사",
  saved_at: "2026-12-01T00:00:00Z",
};
const detail = {
  ...saved,
  is_mock: true as const,
  region_code: "SEOUL" as const,
  venue_name: "청계천",
  lat: 37.57,
  lng: 126.98,
  start_date: "2020-01-01",
  end_date: "2099-12-31",
  event_status: "ongoing" as const,
  image_credit: null,
  source: "tourapi" as const,
  last_synced_at: "2026-12-01T00:00:00Z",
  address: "청계천",
  overview: "빛축제 소개",
  fee_text: null,
  homepage_url: null,
  image_url: "/saved-original.png",
  image_copyright: null,
  source_ref: "saved",
};

describe("FavoriteFestivalListView", () => {
  let userSequence = 0;
  beforeEach(() => {
    vi.resetAllMocks();
    resetAuthStateForTest();
    setAuthSession({
      accessToken: "test-access",
      refreshToken: "test-refresh",
      user: { userId: `favorite-view-${++userSequence}`, displayName: "테스터" },
    });
    vi.mocked(listFavorites).mockResolvedValue({ items: [saved], total: 1, page: 1, page_size: 100 });
    vi.mocked(getFestivalDetail).mockResolvedValue(detail);
    vi.mocked(removeFavorite).mockResolvedValue(undefined);
  });
  afterEach(() => {
    cleanup();
    resetAuthStateForTest();
  });

  it("clears the previous account's heart on logout and ignores a late response", async () => {
    const buttonName = { name: "찜하기" };
    const favorites = { items: [saved], total: 1, page: 1, page_size: 100 };
    const empty = { ...favorites, items: [], total: 0 };
    const { rerender } = render(<FavoriteButton festivalId={saved.festival_id} />);
    expect(await screen.findByRole("button", { name: "찜 해제" })).toBeInTheDocument();
    act(() => clearAuthSession());
    expect(screen.getByRole("button", buttonName)).toHaveAttribute("aria-pressed", "false");

    let resolveLate!: (value: typeof favorites) => void;
    const late = new Promise<typeof favorites>((resolve) => { resolveLate = resolve; });
    vi.mocked(listFavorites).mockReturnValueOnce(late).mockResolvedValueOnce(empty);
    act(() => setAuthSession({
      accessToken: "fixture-second", refreshToken: "fixture-refresh",
      user: { userId: "second", displayName: "두 번째" },
    }));
    expect(screen.getByRole("button", buttonName)).toBeInTheDocument();
    act(() => setAuthSession({
      accessToken: "fixture-third", refreshToken: "fixture-refresh",
      user: { userId: "third", displayName: "세 번째" },
    }));
    await act(async () => resolveLate(favorites));
    rerender(<FavoriteButton festivalId={saved.festival_id} />);
    expect(screen.getByRole("button", buttonName)).toHaveAttribute("aria-pressed", "false");
  });

  it("uses the festival card with square image, status, date, location, and a working favorite button", async () => {
    render(<FavoriteFestivalListView />);
    const card = await screen.findByTestId("festival-card-fst_saved");
    expect(card).toHaveAttribute("href", "/festivals/fst_saved");
    expect(card.querySelector(".aspect-square")).not.toBeNull();
    expect(within(card).getByText("진행 중")).toBeInTheDocument();
    expect(card).toHaveTextContent("2020.01.01 ~ 2099.12.31");
    expect(card).toHaveTextContent("서울 · 청계천");
    const image = within(card).getByRole("img", { name: saved.name });
    expect(new URL(image.getAttribute("src")!, "http://localhost").pathname).toBe("/saved-original.png");
    expect(within(card).getByText("사진 출처: 한국관광공사")).toBeInTheDocument();
    const button = await screen.findByRole("button", { name: "찜 해제" });
    fireEvent.click(button);
    await waitFor(() => expect(removeFavorite).toHaveBeenCalledWith(saved.festival_id));
  });

  it("keeps saved festivals accessible when one detail request fails", async () => {
    const unavailable = {
      ...saved, festival_id: "fst_unavailable", name: "상세 조회 실패 축제",
      image_url: "/fallback-original.png", thumbnail_url: null, image_credit: "관리자 등록",
    };
    vi.mocked(listFavorites).mockResolvedValue({ items: [saved, unavailable], total: 2, page: 1, page_size: 100 });
    vi.mocked(getFestivalDetail).mockImplementation(async (id) => {
      if (id === unavailable.festival_id) throw new Error("mock detail failure");
      return detail;
    });
    render(<FavoriteFestivalListView />);
    expect(await screen.findByTestId("festival-card-fst_saved")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /상세 조회 실패 축제/ })).toHaveAttribute("href", "/festivals/fst_unavailable");
    expect(screen.getByText("상세 정보를 불러오지 못했어요. 상세 화면에서 확인해 주세요.")).toBeInTheDocument();
    const fallback = screen.getByRole("link", { name: /상세 조회 실패 축제/ });
    const image = within(fallback).getByRole("img", { name: unavailable.name });
    expect(new URL(image.getAttribute("src")!, "http://localhost").pathname).toBe("/fallback-original.png");
    expect(within(fallback).getByText("사진 출처: 관리자 등록")).toBeInTheDocument();
    fireEvent.error(image);
    expect(within(fallback).getByText("이미지 준비 중")).toBeInTheDocument();
    expect(within(fallback).queryByText("사진 출처: 관리자 등록")).not.toBeInTheDocument();
  });

  it("offers retry when the favorites request fails and then restores the list", async () => {
    vi.mocked(listFavorites).mockRejectedValueOnce(new Error("mock favorites failure"));
    render(<FavoriteFestivalListView />);
    fireEvent.click(await screen.findByRole("button", { name: "다시 불러오기" }));
    expect(await screen.findByTestId("festival-card-fst_saved")).toBeInTheDocument();
  });
});
