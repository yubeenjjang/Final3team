import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { AdminShell } from "./AdminShell";

const { replace, logout, clearDevAdminSession } = vi.hoisted(() => ({
  replace: vi.fn(),
  logout: vi.fn(),
  clearDevAdminSession: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/members",
  useRouter: () => ({ replace }),
}));
vi.mock("@/features/accounts/auth/api", () => ({ logout }));
vi.mock("@/features/admin/devSession", () => ({ clearDevAdminSession }));

beforeEach(() => {
  vi.clearAllMocks();
  logout.mockResolvedValue(undefined);
});

it("offers service navigation and logout below the sidebar menu", () => {
  render(<AdminShell demo={false}><p>관리자 화면</p></AdminShell>);

  const sidebar = screen.getByRole("complementary");
  const actions = within(sidebar).getByRole("group", { name: "관리자 세션 메뉴" });
  const menu = screen.getByRole("navigation", { name: "관리자 메뉴" });
  expect(menu.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(actions).getByRole("link", { name: "놀다가 홈" })).toHaveAttribute("href", "/");
  expect(within(actions).getByRole("button", { name: "로그아웃" })).toBeInTheDocument();
});

it("clears the admin session and returns to the login screen on logout", async () => {
  render(<AdminShell demo><p>관리자 화면</p></AdminShell>);

  fireEvent.click(screen.getByRole("button", { name: "로그아웃" }));

  expect(clearDevAdminSession).toHaveBeenCalledOnce();
  expect(logout).toHaveBeenCalledOnce();
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/admin/login"));
});
