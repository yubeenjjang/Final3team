import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getMeetingPlace, setMeetingPlace } from "@/features/community/companions/api";
import { findMeetingPlaces, getDirectMeetingPlace, setDirectMeetingPlace } from "./api";
import { MeetingPlacePanel } from "./MeetingPlacePanel";

vi.mock("@/components/RequireAuth", () => ({ handleAuthError: () => false }));
vi.mock("@/features/community/companions/api", () => ({
  getMeetingPlace: vi.fn(),
  isMeetingPlaceUndecided: vi.fn((result) => result.status === "undecided"),
  setMeetingPlace: vi.fn(),
}));
vi.mock("./api", () => ({
  findMeetingPlaces: vi.fn(), getDirectMeetingPlace: vi.fn(), setDirectMeetingPlace: vi.fn(),
}));

const props = {
  roomId: "crm_test007", postId: "cpo_test007", active: true,
  revision: 0,
};

afterEach(() => {
  cleanup();
  document.querySelectorAll("[data-test-suggestion-slot]").forEach((slot) => slot.remove());
  vi.clearAllMocks();
});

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

  it("confirms a suggested place for a direct room and reloads it when the peer gets the update", async () => {
    const candidate = { name: "서울역 1번 출구", address: "서울", lat: 37.55, lng: 126.97 };
    const saved = { ...candidate, updated_at: "2026-12-18T10:00:00Z" };
    vi.mocked(getDirectMeetingPlace).mockResolvedValue({ status: "undecided" });
    vi.mocked(findMeetingPlaces).mockResolvedValue({ query: candidate.name, items: [candidate], unavailable: false });
    vi.mocked(setDirectMeetingPlace).mockImplementation(async () => {
      vi.mocked(getDirectMeetingPlace).mockResolvedValue(saved);
      return saved;
    });
    const slot = document.createElement("div");
    slot.setAttribute("data-test-suggestion-slot", "");
    document.body.appendChild(slot);
    const view = render(<>
      <section aria-label="첫 번째 친구">
        <MeetingPlacePanel roomId={props.roomId} active canEdit revision={0} autoMessageSeqs="4" suggestionSlot={slot} />
      </section>
      <section aria-label="두 번째 친구">
        <MeetingPlacePanel roomId={props.roomId} active canEdit revision={0} />
      </section>
    </>);
    const owner = within(screen.getByRole("region", { name: "첫 번째 친구" }));
    const peer = within(screen.getByRole("region", { name: "두 번째 친구" }));
    await peer.findByText("아직 만남 장소가 정해지지 않았어요.");
    fireEvent.click(await within(slot).findByRole("button", { name: /서울역 1번 출구/ }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "만남 장소로 확정" }));
    await waitFor(() => expect(setDirectMeetingPlace).toHaveBeenCalledWith(props.roomId, expect.objectContaining(candidate)));
    expect(setMeetingPlace).not.toHaveBeenCalled();
    await owner.findByText(candidate.name);

    view.rerender(<>
      <section aria-label="첫 번째 친구">
        <MeetingPlacePanel roomId={props.roomId} active canEdit revision={5} />
      </section>
      <section aria-label="두 번째 친구">
        <MeetingPlacePanel roomId={props.roomId} active canEdit revision={5} />
      </section>
    </>);
    expect(await peer.findByText(candidate.name)).toBeInTheDocument();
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
