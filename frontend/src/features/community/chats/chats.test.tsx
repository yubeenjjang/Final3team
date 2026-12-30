import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetAuthStateForTest, setAuthSession } from "@/lib/api/auth";
import { ChatListView, CLOSED_DIRECT_HINT } from "./ChatListView";
import { ChatRoomView } from "./ChatRoomView";

const pushMock = vi.fn();
const replaceMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  usePathname: () => "/chats",
}));

class FakeWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: FakeWebSocket[] = [];

  readonly url: string;
  readyState = 0;
  sent: string[] = [];
  private listeners = new Map<string, Set<(event: unknown) => void>>();

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  addEventListener(type: string, cb: (event: unknown) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(cb);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close() {
    this.readyState = FakeWebSocket.CLOSED;
  }

  emitOpen() {
    this.readyState = FakeWebSocket.OPEN;
    this.listeners.get("open")?.forEach((cb) => cb({}));
  }

  emitMessage(payload: unknown) {
    const data = JSON.stringify(payload);
    this.listeners.get("message")?.forEach((cb) => cb({ data }));
  }

  emitClose(code = 1006) {
    this.readyState = FakeWebSocket.CLOSED;
    this.listeners.get("close")?.forEach((cb) => cb({ code }));
  }
}

describe("Chat screens", () => {
  const originalFetch = globalThis.fetch;
  const originalWebSocket = globalThis.WebSocket;

  beforeEach(() => {
    pushMock.mockReset();
    replaceMock.mockReset();
    FakeWebSocket.instances = [];
    resetAuthStateForTest();
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
  });

  afterEach(() => {
    cleanup();
    globalThis.fetch = originalFetch;
    globalThis.WebSocket = originalWebSocket;
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("loads the A113 participants on demand and retries a failed request", async () => {
    setAuthSession({
      accessToken: "token-owner",
      refreshToken: "token-refresh",
      user: { userId: "usr-1", displayName: "모집자" },
    });
    let memberReads = 0;
    globalThis.fetch = vi.fn(async (input: string | URL | Request) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/me/chat-rooms")) {
        return Response.json({ items: [{
          room_id: "crm_ROOM0001", room_type: "friend_group", name: "단체방", status: "active",
          my_status: "joined", unread_count: 0, last_message_at: null,
        }] });
      }
      if (path.endsWith("/chat-rooms/crm_ROOM0001/members")) {
        if (++memberReads === 1) return Response.json({}, { status: 500 });
        return Response.json({ items: [
          { user_id: "usr-1", display_name: "모집자", is_owner: true, friendship_status: null },
          { user_id: "usr-2", display_name: "동행 친구", is_owner: false, friendship_status: "friends" },
          { user_id: "usr-3", display_name: null, is_owner: false, friendship_status: "pending_received" },
        ] });
      }
      if (path.endsWith("/messages")) return Response.json({ items: [], has_more: false });
      if (path.endsWith("/ws-tickets")) return Response.json({ ticket: "ticket", expires_in: 30 });
      return Response.json({});
    }) as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_ROOM0001" />);
    const toggle = await screen.findByRole("button", { name: "채팅방 참여자" });
    expect(memberReads).toBe(0);
    fireEvent.click(toggle);
    const panel = within(screen.getByRole("region", { name: "채팅방 참여자" }));
    expect(await panel.findByRole("alert")).toHaveTextContent("참여자 목록을 불러오지 못했어요.");
    fireEvent.click(panel.getByRole("button", { name: "다시 시도" }));
    expect(await panel.findByText("모집자")).toBeInTheDocument();
    expect(panel.getByText("나")).toBeInTheDocument();
    expect(panel.getByText("방장")).toBeInTheDocument();
    expect(panel.getByText("동행 친구")).toBeInTheDocument();
    expect(panel.getByText("친구")).toBeInTheDocument();
    expect(panel.getByText("참여자")).toBeInTheDocument();
    expect(panel.getByText("받은 신청")).toBeInTheDocument();
    expect(memberReads).toBe(2);

    fireEvent.click(toggle);
    expect(screen.queryByRole("region", { name: "채팅방 참여자" })).not.toBeInTheDocument();
  });

  it("retries transient room metadata errors before showing the meeting place", async () => {
    setAuthSession({
      accessToken: "token-owner",
      refreshToken: "token-refresh",
      user: { userId: "usr-1", displayName: "모집자" },
    });
    let reads = 0;
    globalThis.fetch = vi.fn(async (input: string | URL | Request) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/me/chat-rooms")) {
        if (++reads === 1) return Response.json({}, { status: 500 });
        return Response.json({ items: [{
          room_id: "crm_ROOM0001", room_type: "companion", name: null, status: "active",
          my_status: "joined", unread_count: 0, last_message_at: null,
          companion_post_id: "cpo_POST0001", can_edit_meeting_place: true,
        }] });
      }
      if (path.endsWith("/meeting-place")) return Response.json({ status: "undecided" });
      if (path.endsWith("/messages")) return Response.json({ items: [], has_more: false });
      if (path.endsWith("/ws-tickets")) return Response.json({ ticket: "ticket", expires_in: 30 });
      return Response.json({});
    }) as unknown as typeof fetch;
    render(<ChatRoomView roomId="crm_ROOM0001" />);
    expect(await screen.findByRole("region", { name: "만남 장소" })).toBeInTheDocument();
    expect(reads).toBe(2);
  });

  it("sends a friend request to a companion chat sender without asking for a nickname search", async () => {
    setAuthSession({
      accessToken: "token-owner",
      refreshToken: "token-refresh",
      user: { userId: "usr-1", displayName: "모집자" },
    });
    const friendRequest = vi.fn();
    const messages = [
      { message_id: 1, seq: 1, sender_id: "usr-2", sender_display_name: "동행자", msg_type: "text", body: "안녕하세요", created_at: "2026-12-29T10:00:00Z" },
      { message_id: 2, seq: 2, sender_id: "usr-1", sender_display_name: "모집자", msg_type: "text", body: "반가워요", created_at: "2026-12-29T10:00:01Z" },
    ];
    globalThis.fetch = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/me/chat-rooms")) {
        return Response.json({ items: [{
          room_id: "crm_ROOM0001", room_type: "companion", name: null, status: "active",
          my_status: "joined", unread_count: 0, last_message_at: null,
        }] });
      }
      if (path.endsWith("/messages")) return Response.json({ items: messages, has_more: false });
      if (path.endsWith("/friend-requests")) {
        friendRequest(init?.method, init?.body);
        return Response.json({ request_id: "frq_1", status: "pending" });
      }
      return Response.json({});
    }) as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_ROOM0001" />);
    const button = await screen.findByRole("button", { name: "동행자님에게 친구 신청" });
    expect(screen.queryByRole("button", { name: "모집자님에게 친구 신청" })).not.toBeInTheDocument();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(await screen.findByText("동행자님에게 친구 신청을 보냈어요.")).toBeInTheDocument();
    expect(friendRequest).toHaveBeenCalledExactlyOnceWith("POST", JSON.stringify({ to_user_id: "usr-2" }));
    expect(screen.getByText("동행자 · 신청 보냄")).toBeInTheDocument();
  });

  it.each(["companion", "direct"] as const)("offers message-based place search in a %s room only for a message with candidates", async (roomType) => {
    setAuthSession({
      accessToken: "token-owner",
      refreshToken: "token-refresh",
      user: { userId: "usr-1", displayName: "모집자" },
    });
    const place = { name: "여의나루역 2번 출구", address: "서울", lat: 37.5, lng: 127 };
    const findPlace = vi.fn(async ({ message_seq }: { message_seq: number }) =>
      message_seq === 4
        ? { query: place.name, items: [place], unavailable: false }
        : { query: null, items: [], unavailable: false });
    globalThis.fetch = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/me/chat-rooms")) {
        return Response.json({ items: [{
          room_id: "crm_ROOM0001", room_type: roomType, name: null, status: "active",
          my_status: "joined", unread_count: 0, last_message_at: null,
          ...(roomType === "companion" ? { companion_post_id: "cpo_POST0001", can_edit_meeting_place: true } : {}),
        }] });
      }
      if (url.pathname.endsWith("/meeting-place/candidates")) {
        return Response.json(await findPlace(JSON.parse(String(init?.body))));
      }
      if (url.pathname.endsWith("/meeting-place")) return Response.json({ status: "undecided" });
      if (url.pathname.endsWith("/messages")) return Response.json({
        items: url.searchParams.has("after_seq") ? [] : [
          {
            message_id: 41, seq: 3, msg_type: "text", body: "안녕",
            sender_id: "usr-1", created_at: "2026-12-11T09:59:00Z",
          },
          {
            message_id: 42, seq: 4, msg_type: "text", body: "여의나루역 2번 출구에서 만날까요?",
            sender_id: "usr-1", created_at: "2026-12-11T10:00:00Z",
          },
        ],
        has_more: false,
      });
      if (url.pathname.endsWith("/ws-tickets")) return Response.json({ ticket: "ticket", expires_in: 30 });
      return Response.json({});
    }) as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_ROOM0001" />);
    const placeAction = await screen.findByRole("button", { name: "이 메시지에서 장소 찾기" });
    expect(placeAction.closest("li")).toHaveTextContent("여의나루역 2번 출구에서 만날까요?");
    expect(screen.getAllByRole("button", { name: "이 메시지에서 장소 찾기" })).toHaveLength(1);
    expect(findPlace).toHaveBeenNthCalledWith(1, { message_seq: 4 });

    const socket = FakeWebSocket.instances[0];
    act(() => {
      socket.emitOpen();
      socket.emitMessage({
        type: "message", room_id: "crm_ROOM0001", message_id: 43, seq: 5,
        sender_id: "usr-1", body: "좋아요",
      });
    });
    await waitFor(() => expect(findPlace).toHaveBeenNthCalledWith(2, { message_seq: 5 }));
    expect(screen.getAllByRole("button", { name: "이 메시지에서 장소 찾기" })).toHaveLength(1);

    fireEvent.click(placeAction);
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByRole("button", { name: /여의나루역 2번 출구/ })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "만남 장소로 확정" })).toBeInTheDocument();
    expect(findPlace).toHaveBeenNthCalledWith(3, { message_seq: 4 });
  });

  it("keeps the saved meeting place while a companion socket renews its ticket", async () => {
    setAuthSession({
      accessToken: "token-owner",
      refreshToken: "token-refresh",
      user: { userId: "usr-1", displayName: "모집자" },
    });
    let tickets = 0;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/me/chat-rooms")) {
        return Response.json({ items: [{
          room_id: "crm_ROOM0001", room_type: "companion", name: null, status: "active",
          my_status: "joined", unread_count: 0, last_message_at: null,
          companion_post_id: "cpo_POST0001", can_edit_meeting_place: true,
        }] });
      }
      if (path.endsWith("/meeting-place")) {
        return Response.json({ name: "신촌역", updated_at: "2026-12-17T14:37:00Z" });
      }
      if (path.endsWith("/messages")) return Response.json({ items: [], has_more: false });
      if (path.endsWith("/ws-tickets")) {
        return Response.json({ ticket: "ticket-" + ++tickets, expires_in: 30 });
      }
      return Response.json({});
    }) as typeof fetch;

    render(<ChatRoomView roomId="crm_ROOM0001" />);
    expect(await screen.findByText("신촌역")).toBeInTheDocument();
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    const first = FakeWebSocket.instances[0];
    act(() => {
      first.emitOpen();
      first.emitMessage({ type: "unsubscribed", room_id: "crm_ROOM0001", reason: "deleted" });
      first.emitClose(4403);
    });

    expect(screen.getByText("신촌역")).toBeInTheDocument();
    expect(screen.queryByText("닫힌 채팅방이에요.")).not.toBeInTheDocument();
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(2), { timeout: 2500 });
    const renewed = FakeWebSocket.instances[1];
    expect(renewed.url).toContain("ticket=ticket-2");
    act(() => renewed.emitOpen());
    expect(screen.getByText("실시간 연결됨")).toBeInTheDocument();

    act(() => renewed.emitMessage({ type: "unsubscribed", room_id: "crm_ROOM0001", reason: "removed" }));
    expect(screen.getByText("닫힌 채팅방이에요.")).toBeInTheDocument();
    expect(screen.queryByText("신촌역")).not.toBeInTheDocument();
  });

  it("renders empty hint and error state in ChatListView", async () => {
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr-1", displayName: "테스터" },
    });

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.searchParams.get("filter") === "past") {
        return Response.json(
          { error: { code: "HTTP_ERROR", message: "채팅방 오류" } },
          { status: 500 },
        );
      }
      return Response.json({
        items: [],
        empty_hint: "동행을 찾거나 친구를 추가해 보세요",
      });
    }) as unknown as typeof fetch;

    render(<ChatListView />);

    await waitFor(() => {
      expect(screen.getByText("동행을 찾거나 친구를 추가해 보세요")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "지난 대화" }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("채팅방 오류");
    });
  });

  it("shows closed direct message hint on closed 1:1 room", async () => {
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr-1", displayName: "테스터" },
    });

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/me/chat-rooms")) {
        return Response.json({
          items: [
            {
              room_id: "crm_CLOSED001",
              room_type: "direct",
              name: null,
              status: "closed",
              last_message_at: null,
              unread_count: 0,
              my_status: "joined",
            },
          ],
        });
      }
      if (url.pathname.endsWith("/messages")) {
        return Response.json(
          { error: { code: "FORBIDDEN", message: "접근 불가" } },
          { status: 403 },
        );
      }
      return Response.json({});
    }) as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_CLOSED001" />);

    await waitFor(() => {
      expect(screen.getByText(CLOSED_DIRECT_HINT)).toBeInTheDocument();
    });
    expect(screen.getByLabelText("메시지 입력")).toBeDisabled();
  });

  it("loads history, loads older messages, connects via ws-ticket, receives & sends messages, and restores after reconnect", async () => {
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr-1", displayName: "테스터" },
    });

    let ticketCount = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/me/chat-rooms")) {
        return Response.json({
          items: [
            {
              room_id: "crm_ROOM0001",
              room_type: "friend_group",
              name: "불꽃축제 팀",
              status: "active",
              last_message_at: "2026-11-24T12:00:00+09:00",
              unread_count: 0,
              my_status: "joined",
            },
          ],
        });
      }
      if (url.pathname.endsWith("/messages")) {
        if (url.searchParams.get("before_seq") === "2") {
          return Response.json({
            items: [
              {
                message_id: 1,
                seq: 1,
                sender_id: "usr-2",
                sender_display_name: "민수",
                msg_type: "text",
                body: "이전 메시지",
                created_at: "2026-11-24T11:50:00+09:00",
              },
            ],
            has_more: false,
          });
        }
        if (url.searchParams.get("after_seq") === "3") {
          return Response.json({
            items: [
              {
                message_id: 4,
                seq: 4,
                sender_id: "usr-1",
                sender_display_name: "테스터",
                msg_type: "text",
                body: "반가워요",
                created_at: "2026-11-24T12:02:00+09:00",
              },
            ],
            has_more: false,
          });
        }
        if (url.searchParams.get("after_seq") === "4") {
          return Response.json({
            items: [
              {
                message_id: 5,
                seq: 5,
                sender_id: "usr-2",
                sender_display_name: "민수",
                msg_type: "text",
                body: "재연결 후 복원 메시지",
                created_at: "2026-11-24T12:05:00+09:00",
              },
            ],
            has_more: false,
          });
        }
        return Response.json({
          items: [
            {
              message_id: 2,
              seq: 2,
              sender_id: "usr-2",
              sender_display_name: "민수",
              msg_type: "text",
              body: "안녕하세요",
              created_at: "2026-11-24T12:00:00+09:00",
            },
          ],
          has_more: true,
        });
      }
      if (url.pathname.endsWith("/read")) {
        return new Response(null, { status: 204 });
      }
      if (url.pathname.endsWith("/ws-tickets")) {
        ticketCount += 1;
        return Response.json({ ticket: `ticket-${ticketCount}`, expires_in: 30 }, { status: 201 });
      }
      return Response.json({});
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_ROOM0001" />);

    await waitFor(() => {
      expect(screen.getByText("안녕하세요")).toBeInTheDocument();
    });
    expect(screen.getByTestId("chat-message-viewport")).toHaveClass(
      "min-h-0",
      "overflow-y-auto",
    );
    const viewport = screen.getByTestId("chat-message-viewport");
    Object.defineProperties(viewport, {
      clientHeight: { configurable: true, value: 200 },
      scrollHeight: { configurable: true, value: 600 },
    });
    viewport.scrollTop = 400;
    expect(screen.getByLabelText("메시지 입력").closest("form")).not.toHaveClass(
      "sticky",
    );

    // Load older messages
    fireEvent.click(screen.getByRole("button", { name: "이전 메시지 더 불러오기" }));
    await waitFor(() => {
      expect(screen.getByText("이전 메시지")).toBeInTheDocument();
    });

    // Wait for WS ticket + connection
    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    const firstSocket = FakeWebSocket.instances[0];
    expect(firstSocket.url).toContain("/ws/chat?ticket=ticket-1");

    act(() => {
      firstSocket.emitOpen();
    });
    expect(JSON.parse(firstSocket.sent[0])).toEqual({
      type: "subscribe",
      room_id: "crm_ROOM0001",
      after_seq: 2,
    });

    // Receive realtime WS message
    act(() => {
      firstSocket.emitMessage({
        type: "message",
        room_id: "crm_ROOM0001",
        message_id: 3,
        seq: 3,
        sender_id: "usr-2",
        msg_type: "text",
        body: "실시간 도착!",
        created_at: "2026-11-24T12:01:00+09:00",
      });
    });
    expect(screen.getByText("실시간 도착!")).toBeInTheDocument();
    expect(viewport.scrollTop).toBe(600);

    // Send a message
    fireEvent.change(screen.getByLabelText("메시지 입력"), { target: { value: "반가워요" } });
    fireEvent.click(screen.getByRole("button", { name: "메시지 보내기" }));
    const sentPayload = JSON.parse(firstSocket.sent[1]);
    expect(sentPayload).toMatchObject({
      type: "send",
      room_id: "crm_ROOM0001",
      body: "반가워요",
    });
    act(() => {
      firstSocket.emitMessage({
        type: "ack",
        client_message_id: sentPayload.client_message_id,
        message_id: 4,
        seq: 4,
      });
    });
    await waitFor(() => {
      expect(screen.getByText("반가워요")).toBeInTheDocument();
    });

    // Disconnect and verify reconnect + after_seq restoration
    vi.useFakeTimers();
    act(() => {
      firstSocket.emitClose(1006);
    });
    expect(screen.getByText("다시 연결 중…")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1100);
    });
    vi.useRealTimers();

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(2);
    });
    const secondSocket = FakeWebSocket.instances[1];
    expect(secondSocket.url).toContain("ticket=ticket-2");

    act(() => {
      secondSocket.emitOpen();
    });
    expect(JSON.parse(secondSocket.sent[0])).toEqual({
      type: "subscribe",
      room_id: "crm_ROOM0001",
      after_seq: 4,
    });

    await waitFor(() => {
      expect(screen.getByText("재연결 후 복원 메시지")).toBeInTheDocument();
    });
  });

  it("resolves unknown WS sender display name from message history API", async () => {
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr-1", displayName: "테스터" },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/me/chat-rooms")) {
        return Response.json({
          items: [
            {
              room_id: "crm_DIRECT01",
              room_type: "direct",
              name: null,
              status: "active",
              last_message_at: null,
              unread_count: 0,
              my_status: "joined",
            },
          ],
        });
      }
      if (url.pathname.endsWith("/messages")) {
        if (url.searchParams.get("after_seq") === "0") {
          return Response.json({
            items: [
              {
                message_id: 101,
                seq: 1,
                sender_id: "usr-2",
                sender_display_name: "지영",
                msg_type: "text",
                body: "첫 인사예요!",
                created_at: "2026-11-25T12:00:00+09:00",
              },
            ],
            has_more: false,
          });
        }
        return Response.json({ items: [], has_more: false });
      }
      if (url.pathname.endsWith("/read")) {
        return new Response(null, { status: 204 });
      }
      if (url.pathname.endsWith("/ws-tickets")) {
        return Response.json({ ticket: "ticket-direct", expires_in: 30 }, { status: 201 });
      }
      return Response.json({});
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_DIRECT01" />);

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    const socket = FakeWebSocket.instances[0];
    act(() => {
      socket.emitOpen();
    });

    // WS broadcast omits sender_display_name by design
    act(() => {
      socket.emitMessage({
        type: "message",
        room_id: "crm_DIRECT01",
        message_id: 101,
        seq: 1,
        sender_id: "usr-2",
        msg_type: "text",
        body: "첫 인사예요!",
        created_at: "2026-11-25T12:00:00+09:00",
      });
    });

    expect(screen.getByText("첫 인사예요!")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText("지영")).toBeInTheDocument();
    });
    expect(screen.queryByText("참여자")).not.toBeInTheDocument();
  });

  it("falls back to 참여자 when sender display name cannot be resolved", async () => {
    setAuthSession({
      accessToken: "token-a",
      refreshToken: "token-r",
      user: { userId: "usr-1", displayName: "테스터" },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/me/chat-rooms")) {
        return Response.json({
          items: [
            {
              room_id: "crm_DIRECT02",
              room_type: "direct",
              name: null,
              status: "active",
              last_message_at: null,
              unread_count: 0,
              my_status: "joined",
            },
          ],
        });
      }
      if (url.pathname.endsWith("/messages")) {
        if (url.searchParams.get("after_seq") === "0") {
          return Response.json({
            items: [
              {
                message_id: 201,
                seq: 1,
                sender_id: "usr-deleted",
                sender_display_name: null,
                msg_type: "text",
                body: "이름 없는 메시지",
                created_at: "2026-11-25T12:00:00+09:00",
              },
            ],
            has_more: false,
          });
        }
        return Response.json({ items: [], has_more: false });
      }
      if (url.pathname.endsWith("/read")) {
        return new Response(null, { status: 204 });
      }
      if (url.pathname.endsWith("/ws-tickets")) {
        return Response.json({ ticket: "ticket-fallback", expires_in: 30 }, { status: 201 });
      }
      return Response.json({});
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    render(<ChatRoomView roomId="crm_DIRECT02" />);

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    const socket = FakeWebSocket.instances[0];
    act(() => {
      socket.emitOpen();
    });

    act(() => {
      socket.emitMessage({
        type: "message",
        room_id: "crm_DIRECT02",
        message_id: 201,
        seq: 1,
        sender_id: "usr-deleted",
        msg_type: "text",
        body: "이름 없는 메시지",
        created_at: "2026-11-25T12:00:00+09:00",
      });
    });

    await waitFor(() => {
      expect(screen.getByText("이름 없는 메시지")).toBeInTheDocument();
      expect(screen.getByText("참여자")).toBeInTheDocument();
    });
  });
});
