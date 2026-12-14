"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { listChatRooms, type ChatRoomItem } from "@/features/community/chats/api";
import { ApiError } from "@/lib/api/client";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import {
  closeBingo, createBingo, getBingo, getBingoCard, setBingoCell, type BingoBoard, type BingoCard,
} from "./api";
import { CENTER_CELL, cellsInCompletedLines } from "./bingoLines";
import { FestivalDayCard } from "./FestivalDayCard";

const ROOM_POLL_MS = 4000;

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "잠시 뒤 다시 시도해 주세요.";
}

export function BingoView({ festivalId, boardId }: { festivalId: string; boardId?: string }) {
  const router = useRouter();
  const [festival, setFestival] = useState<FestivalDetail | null>(null);
  const [board, setBoard] = useState<BingoBoard | null>(null);
  const [card, setCard] = useState<BingoCard | null>(null);
  const [rooms, setRooms] = useState<ChatRoomItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [needsLogin, setNeedsLogin] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handle = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) setNeedsLogin(true);
    else setError(errorText(e));
  }, []);

  // 축제·판(주소에 board가 있으면) 불러오기
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      getFestivalDetail(festivalId, controller.signal),
      boardId ? getBingo(boardId, controller.signal) : Promise.resolve(null),
    ])
      .then(async ([detail, loaded]) => {
        setFestival(detail);
        setBoard(loaded);
        if (loaded?.status === "closed") setCard(await getBingoCard(loaded.board_id, controller.signal));
      })
      .catch((e) => {
        if (!controller.signal.aborted) handle(e);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [festivalId, boardId, handle]);

  // 시작 화면: 이 축제의 참여 중인 동행 방 (축제 ID는 서버가 다시 확인한다)
  useEffect(() => {
    if (boardId || !festival) return;
    const controller = new AbortController();
    listChatRooms("companion", controller.signal)
      .then((res) => setRooms(res.items.filter((room) =>
        room.my_status === "joined" && room.status === "active" && room.festival_name === festival.name)))
      .catch(() => setRooms([]));
    return () => controller.abort();
  }, [boardId, festival]);

  // 동행 판이면 다른 사람의 체크를 몇 초마다 반영
  useEffect(() => {
    if (!board?.room_id || board.status !== "active") return;
    const timer = window.setInterval(() => {
      getBingo(board.board_id).then(setBoard).catch(() => undefined);
    }, ROOM_POLL_MS);
    return () => window.clearInterval(timer);
  }, [board?.board_id, board?.room_id, board?.status]);

  const start = async (roomId?: string) => {
    setBusy(true);
    setError(null);
    try {
      const created = await createBingo(festivalId, roomId);
      setBoard(created);
      router.replace(`/festivals/${encodeURIComponent(festivalId)}/bingo?board=${encodeURIComponent(created.board_id)}`);
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  };

  const toggle = async (cellNo: number, marked: boolean) => {
    if (!board || busy) return;
    setBusy(true);
    setError(null);
    try {
      setBoard(await setBingoCell(board.board_id, cellNo, !marked));
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  };

  const finish = async () => {
    if (!board) return;
    setBusy(true);
    setError(null);
    try {
      const closed = board.is_owner && board.status === "active" ? await closeBingo(board.board_id) : board;
      setBoard(closed);
      setCard(await getBingoCard(closed.board_id));
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  };

  const lineCells = useMemo(
    () => cellsInCompletedLines(new Set(board?.cells.filter((c) => c.marked).map((c) => c.no) ?? [])),
    [board],
  );

  const backHref = `/festivals/${encodeURIComponent(festivalId)}`;

  if (loading) {
    return <div role="status" className="mx-auto mt-10 h-64 max-w-md animate-pulse rounded-card-lg bg-surface-muted" />;
  }

  if (needsLogin) {
    const next = typeof window === "undefined" ? backHref : window.location.pathname + window.location.search;
    return (
      <div className="mx-auto mt-10 max-w-md space-y-4 rounded-card-lg border border-line-light bg-surface p-6 text-center">
        <p className="text-base font-extrabold">축제 빙고는 로그인하면 시작할 수 있어요.</p>
        <Link href={`/auth/login?next=${encodeURIComponent(next)}`} className="inline-block rounded-chip bg-brand px-5 py-3 text-sm font-extrabold text-surface">
          로그인
        </Link>
      </div>
    );
  }

  if (!festival) {
    return (
      <div className="mx-auto mt-10 max-w-md space-y-3 rounded-card-lg border border-line-light bg-surface p-6 text-center">
        <p className="text-base font-extrabold">{error ?? "빙고를 불러오지 못했어요."}</p>
        <Link href={backHref} className="text-sm font-extrabold text-brand">‹ 축제 상세로</Link>
      </div>
    );
  }

  return (
    <div className="mx-auto mt-6 max-w-md space-y-5 pb-10">
      <div className="flex items-end justify-between gap-3">
        <div>
          <p className="text-xs font-bold text-muted">{festival.name}</p>
          <h1 className="text-2xl font-black">축제 빙고</h1>
        </div>
        <Link href={backHref} className="text-sm font-extrabold text-brand">상세 ›</Link>
      </div>

      {error ? <p role="alert" className="rounded-card bg-brand-soft px-4 py-3 text-sm font-bold text-brand">{error}</p> : null}

      {card ? (
        <FestivalDayCard card={card} />
      ) : !board ? (
        festival.event_status !== "ongoing" ? (
          <p className="rounded-card-lg border border-line-light bg-surface p-6 text-center text-sm font-bold">
            축제 빙고는 축제가 진행 중일 때만 시작할 수 있어요.
          </p>
        ) : (
          <div className="space-y-3 rounded-card-lg border border-line-light bg-surface p-5 shadow-card">
            <p className="text-sm leading-6">
              먹거리·공연·포토 미션 9칸을 채워 보세요. 가운데 칸은 시작하면 바로 채워져요. 한 줄을 완성하면 축하해 드려요.
            </p>
            <button type="button" disabled={busy} onClick={() => void start()} className="w-full rounded-chip bg-brand px-4 py-3 text-sm font-extrabold text-surface disabled:opacity-60">
              혼자 하기
            </button>
            {rooms.map((room) => (
              <button
                key={room.room_id}
                type="button"
                disabled={busy}
                onClick={() => void start(room.room_id)}
                className="w-full rounded-chip border border-brand px-4 py-3 text-sm font-extrabold text-brand disabled:opacity-60"
              >
                {room.name ?? "동행 방"}과 같이 하기
              </button>
            ))}
            {rooms.length === 0 ? (
              <p className="text-xs text-muted">이 축제의 동행 방에 참여 중이면 동행과 같은 판으로 할 수 있어요.</p>
            ) : null}
          </div>
        )
      ) : (
        <>
          <p className="text-sm font-bold">
            {board.room_id ? "동행과 같은 판 · " : ""}
            <span className="text-brand">{board.lines}줄</span> 완성 · {board.done}/9칸
          </p>
          <div role="group" aria-label="빙고판" className="grid grid-cols-3 gap-2">
            {board.cells.map((cell) => {
              const center = cell.no === CENTER_CELL;
              const inLine = lineCells.has(cell.no);
              return (
                <button
                  key={cell.no}
                  type="button"
                  aria-pressed={cell.marked}
                  aria-label={`${cell.label}${cell.marked ? " 완료" : ""}`}
                  disabled={center || busy || board.status !== "active"}
                  onClick={() => void toggle(cell.no, cell.marked)}
                  className={`flex min-h-[104px] flex-col justify-between rounded-card p-3 text-left transition ${
                    cell.marked
                      ? `${inLine ? "bg-brand" : "bg-ink"} text-surface`
                      : "border-2 border-dashed border-line-light bg-surface text-ink hover:border-brand"
                  } disabled:cursor-default`}
                >
                  <span className="text-[11px] font-bold opacity-75">{cell.kind}</span>
                  <span className="text-sm font-extrabold leading-snug">{cell.label}</span>
                  <span className="text-[11px] opacity-75">
                    {cell.marked ? (cell.marked_by_name ? `${cell.marked_by_me ? "나" : cell.marked_by_name} 완료` : "자동 완료") : "미완료"}
                  </span>
                </button>
              );
            })}
          </div>
          {board.room_id ? (
            <p className="text-xs text-muted">칸을 채우면 동행 채팅방에 알림이 올라가요.</p>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={() => void finish()}
            className="w-full rounded-chip bg-ink px-4 py-3 text-sm font-extrabold text-surface disabled:opacity-60"
          >
            {board.is_owner && board.status === "active" ? "오늘 마무리하고 카드 받기" : "오늘의 카드 보기"}
          </button>
        </>
      )}
    </div>
  );
}
