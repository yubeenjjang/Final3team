import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AssistantHub } from "./AssistantHub";
import { askAssistant } from "./api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ back: vi.fn() }) }));
vi.mock("./api", () => ({ askAssistant: vi.fn() }));
vi.mock("@/features/routes/return/api", () => ({ storeRouteAccess: vi.fn() }));

const ask = vi.mocked(askAssistant);

function submit(message: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "AI 질문 입력" }), {
    target: { value: message },
  });
  fireEvent.click(screen.getByRole("button", { name: "AI에게 질문하기" }));
}

describe("AssistantHub conversation", () => {
  afterEach(() => {
    cleanup();
    ask.mockReset();
  });

  it("keeps previous turns on screen and continues with the same conversation", async () => {
    ask
      .mockResolvedValueOnce({
        text: "A병원과 B병원이 있어요.",
        conversation: { id: "cv_test01", accessToken: "token-1" },
      })
      .mockResolvedValueOnce({
        text: "그중 A병원이 가장 가까워요.",
        conversation: { id: "cv_test01", accessToken: "token-2" },
      });
    render(<AssistantHub />);

    submit("청계천의 빛 주변 응급실 알려줘");
    await screen.findByText("A병원과 B병원이 있어요.");
    expect(screen.getByRole("textbox", { name: "AI 질문 입력" })).toHaveValue("");

    submit("그중 가장 가까운 곳은 어디야?");
    await screen.findByText("그중 A병원이 가장 가까워요.");

    expect(screen.getByText("청계천의 빛 주변 응급실 알려줘")).toBeInTheDocument();
    expect(screen.getByText("A병원과 B병원이 있어요.")).toBeInTheDocument();
    expect(screen.getByText("그중 가장 가까운 곳은 어디야?")).toBeInTheDocument();
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
    expect(ask.mock.calls[1][3]).toEqual({ id: "cv_test01", accessToken: "token-1" });
  });
});
