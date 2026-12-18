import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getMeetingPlace, setMeetingPlace } from "@/features/community/companions/api";
import { findMeetingPlaces } from "./api";
import { MeetingPlacePanel } from "./MeetingPlacePanel";

vi.mock("@/components/RequireAuth", () => ({ handleAuthError: () => false }));
vi.mock("@/features/community/companions/api", () => ({
  getMeetingPlace: vi.fn(),
  isMeetingPlaceUndecided: vi.fn((result) => result.status === "undecided"),
  setMeetingPlace: vi.fn(),
}));
vi.mock("./api", () => ({ findMeetingPlaces: vi.fn() }));

const props = {
  roomId: "crm_test007", postId: "cpo_test007", active: true,
  revision: 0,
};

afterEach(() => vi.clearAllMocks());

describe("MeetingPlacePanel", () => {
  it("uses a selected chat message and stores the chosen place only after confirmation", async () => {
    const candidate = { name: "여의나루역 2번 출구", address: "서울", lat: 37.5, lng: 127 };
    vi.mocked(getMeetingPlace).mockResolvedValueOnce({ status: "undecided" })
      .mockResolvedValue({ ...candidate, updated_at: "2026-12-11T10:00:00Z" });
    vi.mocked(findMeetingPlaces).mockResolvedValue({ query: candidate.name, items: [candidate], unavailable: false });
    vi.mocked(setMeetingPlace).mockResolvedValue({ post_id: props.postId, updated_at: "2026-12-11T10:00:00Z" });
    const slot = document.createElement("div");
    document.body.appendChild(slot);
    render(<MeetingPlacePanel {...props} canEdit autoMessageSeqs="4" suggestionSlot={slot} />);
    fireEvent.click(await within(slot).findByRole("button", { name: /여의나루역 2번 출구/ }));

    const dialog = await screen.findByRole("dialog");
    expect(setMeetingPlace).not.toHaveBeenCalled();
    expect(findMeetingPlaces).toHaveBeenCalledWith(props.roomId, { message_seq: 4 }, expect.any(AbortSignal));
    fireEvent.click(within(dialog).getByRole("button", { name: "만남 장소로 확정" }));
    await waitFor(() => expect(setMeetingPlace).toHaveBeenCalledWith(props.postId, expect.objectContaining(candidate)));
    const mapLink = await screen.findByRole("link", { name: "지도 보기" });
    const target = new URL(mapLink.getAttribute("href")!, "http://localhost:3000");
    expect(target.pathname).toBe("/map");
    expect(target.searchParams.get("meeting_name")).toBe(candidate.name);
    expect(target.searchParams.get("meeting_lat")).toBe(String(candidate.lat));
    expect(mapLink).not.toHaveAttribute("target", "_blank");
    slot.remove();
  });

  it("reloads the saved place for a participant who receives a change and hides confirmation", async () => {
    vi.mocked(getMeetingPlace).mockResolvedValueOnce({ status: "undecided" })
      .mockResolvedValue({ name: "광화문역", updated_at: "2026-12-11T10:00:00Z" });
    const { rerender } = render(<MeetingPlacePanel {...props} canEdit={false} />);
    await screen.findByText("아직 만남 장소가 정해지지 않았어요.");
    rerender(<MeetingPlacePanel {...props} canEdit={false} revision={9} />);
    await screen.findByText("광화문역");
    fireEvent.click(screen.getByRole("button", { name: "장소 찾기" }));
    expect(screen.queryByRole("button", { name: "만남 장소로 확정" })).not.toBeInTheDocument();
  });
});
