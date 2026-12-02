"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { LogOut, MessageCircle, User, UserRound } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { listChatRooms } from "@/features/community/chats/api";
import {
  getAuthUser,
  getAuthUserServerSnapshot,
  subscribeAuth,
} from "@/lib/api/auth";
import { BrandLogo } from "./BrandLogo";
import { logoutAuthSession } from "@/lib/api/client";

const nicknameSegmenter = new Intl.Segmenter("ko", { granularity: "grapheme" });
const UNREAD_REFRESH_INTERVAL_MS = 15_000;

export function Header() {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const accountMenuRef = useRef<HTMLDivElement>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [logoutBusy, setLogoutBusy] = useState(false);
  const [unreadState, setUnreadState] = useState({ userId: "", count: 0 });
  const user = useSyncExternalStore(
    subscribeAuth,
    getAuthUser,
    getAuthUserServerSnapshot,
  );
  const unreadCount = user?.userId === unreadState.userId ? unreadState.count : 0;

  useEffect(() => {
    if (!user) return;
    const controller = new AbortController();
    let refreshing = false;

    async function refreshUnreadCount() {
      if (refreshing || controller.signal.aborted) return;
      refreshing = true;
      try {
        const response = await listChatRooms("all", controller.signal);
        if (!controller.signal.aborted) {
          const count = response.items.reduce((sum, room) =>
            sum + (room.my_status === "joined" && Number.isFinite(room.unread_count)
              ? Math.max(0, room.unread_count)
              : 0), 0);
          setUnreadState({ userId: user?.userId ?? "", count });
        }
      } catch {
        // Keep the last successful count when a background refresh fails.
      } finally {
        refreshing = false;
      }
    }

    void refreshUnreadCount();
    const interval = window.setInterval(() => void refreshUnreadCount(), UNREAD_REFRESH_INTERVAL_MS);
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") void refreshUnreadCount();
    };
    window.addEventListener("focus", refreshWhenVisible);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      controller.abort();
      window.clearInterval(interval);
      window.removeEventListener("focus", refreshWhenVisible);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [user]);

  const initial = nicknameSegmenter
    .segment(user?.displayName.trim() ?? "")
    [Symbol.iterator]()
    .next().value?.segment;

  useEffect(() => {
    function closeOnOutsideClick(event: MouseEvent) {
      if (!accountMenuRef.current?.contains(event.target as Node)) {
        setAccountMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", closeOnOutsideClick);
    return () => document.removeEventListener("mousedown", closeOnOutsideClick);
  }, []);

  async function signOut() {
    if (logoutBusy) return;
    setLogoutBusy(true);
    try {
      await logoutAuthSession();
    } finally {
      setLogoutBusy(false);
      setAccountMenuOpen(false);
      router.replace("/");
    }
  }

  return (
    <header className="app-header sticky top-0 z-30 flex items-center justify-between bg-surface/95 backdrop-blur-md">
      <Link
        href="/"
        className="flex items-center self-stretch"
        aria-label="놀다가 홈"
      >
        <BrandLogo priority className="h-11 w-auto max-w-[184px] object-left" />
      </Link>

      <nav className="hidden h-full items-stretch md:flex" aria-label="데스크톱 주요 메뉴">
        {[
          { href: "/", label: "홈", active: pathname === "/" },
          { href: "/festivals", label: "축제", active: pathname.startsWith("/festivals") },
          { href: "/companions", label: "동행", active: pathname.startsWith("/companions") },
          { href: "/routes/return", label: "귀가", active: pathname.startsWith("/routes/return") },
          { href: "/map", label: "지도", active: pathname.startsWith("/map") },
        ].map((item) => (
          <Link
            key={item.href}
            href={item.href}
            aria-label={`${item.label} 메뉴`}
            aria-current={item.active ? "page" : undefined}
            className={`relative grid min-w-20 place-items-center px-4 text-sm font-bold transition-colors after:absolute after:inset-x-4 after:bottom-0 after:h-[3px] after:rounded-t-chip after:content-[''] ${
              item.active
                ? "text-brand after:bg-brand"
                : "text-muted after:bg-transparent hover:text-brand"
            }`}
          >
            {item.label}
          </Link>
        ))}
      </nav>

      <div className="flex items-center gap-1.5">
        {initial ? (
          <>
            <Link
              href="/chats"
              aria-label={unreadCount > 0 ? `채팅, 안 읽은 메시지 ${unreadCount}개` : "채팅"}
              className="flex h-11 w-11 items-center justify-center rounded-chip text-ink transition-colors hover:bg-surface-soft hover:text-brand"
            >
              <MessageCircle className="h-5 w-5" strokeWidth={1.9} aria-hidden="true" />
              {unreadCount > 0 ? <span className="sr-only">{unreadCount}</span> : null}
            </Link>
            <div ref={accountMenuRef} className="relative">
              <button
                type="button"
                aria-label={`계정 메뉴 (${user?.displayName ?? ""})`}
                aria-expanded={accountMenuOpen}
                onClick={() => setAccountMenuOpen((open) => !open)}
                className="flex h-11 w-11 items-center justify-center rounded-chip bg-brand text-sm font-bold text-surface shadow-sm transition-opacity hover:opacity-90"
              >
                {initial}
              </button>
              {accountMenuOpen ? (
                <div className="absolute right-0 top-[calc(100%+8px)] z-50 w-44 overflow-hidden rounded-card-lg border border-line-light bg-surface p-1.5 text-ink shadow-xl">
                  <p className="truncate px-3 py-2 text-xs font-bold text-muted">
                    {user?.displayName}님
                  </p>
                  <Link
                    href="/me"
                    onClick={() => setAccountMenuOpen(false)}
                    className="flex min-h-10 items-center gap-2 rounded-card px-3 text-sm font-bold hover:bg-surface-muted"
                  >
                    <UserRound className="h-4 w-4 text-brand" aria-hidden="true" />
                    마이페이지
                  </Link>
                  <button
                    type="button"
                    disabled={logoutBusy}
                    onClick={() => void signOut()}
                    className="flex min-h-10 w-full items-center gap-2 rounded-card px-3 text-left text-sm font-bold hover:bg-surface-muted disabled:opacity-60"
                  >
                    <LogOut className="h-4 w-4 text-brand" aria-hidden="true" />
                    {logoutBusy ? "로그아웃 중…" : "로그아웃"}
                  </button>
                </div>
              ) : null}
            </div>
          </>
        ) : (
          <Link
            href="/auth/login"
            aria-label="로그인"
            className="flex h-11 w-11 items-center justify-center rounded-chip text-ink transition-colors hover:bg-surface-soft hover:text-brand"
          >
            <User className="h-5 w-5" strokeWidth={1.9} aria-hidden="true" />
          </Link>
        )}
      </div>
    </header>
  );
}
