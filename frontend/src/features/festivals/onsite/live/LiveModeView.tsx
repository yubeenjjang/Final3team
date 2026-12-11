"use client";

import Link from "next/link";
import { Camera, ChevronLeft, ChevronRight, Lightbulb, MessageCircle } from "lucide-react";
import { useEffect, useState } from "react";

import { listChatRooms, type ChatRoomItem } from "@/features/community/chats/api";
import { ApiError } from "@/lib/api/client";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getFestivalCrowd, getFestivalWeather } from "../../live-info/api";
import { getPrecipitationLabel } from "../../live-info/liveInfoUtils";
import { getMyBingo, type BingoBoard } from "../bingo/api";
import { returnRouteHref } from "../bingo/bingoLines";

/** 빙고 칸: 아직 모름(null) · 로그인 필요 · 판 없음 · 판 있음 */
type BingoState = { kind: "loading" } | { kind: "login" } | { kind: "none" } | { kind: "board"; board: BingoBoard };

interface Summary {
  crowd: string | null;
  weather: string | null;
}

/**
 * 축제장에 온 사람을 위한 현장 모드. 자주 쓰는 것만 큰 타일로 모으고,
 * 밤 축제에서 눈부시지 않게 어두운 화면으로 그린다. 기존 화면·API만 다시 쓴다(A91 제외).
 */
export function LiveModeView({ festivalId }: { festivalId: string }) {
  const [festival, setFestival] = useState<FestivalDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const [bingo, setBingo] = useState<BingoState>({ kind: "loading" });
  const [room, setRoom] = useState<ChatRoomItem | null>(null);
  const [summary, setSummary] = useState<Summary>({ crowd: null, weather: null });

  useEffect(() => {
    const controller = new AbortController();
    getFestivalDetail(festivalId, controller.signal)
      .then(setFestival)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [festivalId]);

  const ongoing = festival?.event_status === "ongoing";

  // 진행 중일 때만 나머지를 부른다. 하나가 실패해도 다른 타일은 그대로 보인다.
  useEffect(() => {
    if (!festival || festival.event_status !== "ongoing") return;
    const controller = new AbortController();
    const { signal } = controller;
    getMyBingo(festivalId, signal)
      .then((res) => setBingo(res.boards[0] ? { kind: "board", board: res.boards[0] } : { kind: "none" }))
      .catch((e) => {
        if (!signal.aborted) setBingo(e instanceof ApiError && e.status === 401 ? { kind: "login" } : { kind: "none" });
      });
    listChatRooms("companion", signal)
      .then((res) => setRoom(res.items.find((item) =>
        item.my_status === "joined" && item.status === "active" && item.festival_name === festival.name) ?? null))
      .catch(() => undefined);
    getFestivalCrowd(festivalId, signal)
      .then((res) => {
        const level = res.areas?.[0]?.congest_level ?? res.nearby_areas?.find((a) => a.data)?.data?.congest_level ?? null;
        setSummary((prev) => ({ ...prev, crowd: level }));
      })
      .catch(() => undefined);
    getFestivalWeather(festivalId, signal)
      .then((res) => {
        const data = res.data;
        if (data) setSummary((prev) => ({
          ...prev,
          weather: `${Math.round(data.temperature_c)}° ${data.precipitation_type === "none" ? "" : getPrecipitationLabel(data.precipitation_type)}`.trim(),
        }));
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [festival, festivalId]);

  const base = `/festivals/${encodeURIComponent(festivalId)}`;

  if (failed) {
    return (
      <Shell base={base}>
        <p className="text-sm font-bold text-surface">축제 정보를 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>
      </Shell>
    );
  }
  if (!festival) {
    return (
      <Shell base={base}>
        <div role="status" aria-label="불러오는 중" className="h-96 animate-pulse rounded-card-lg bg-surface/10" />
      </Shell>
    );
  }
  if (!ongoing) {
    return (
      <Shell base={base} title={festival.name}>
        <p className="rounded-card-lg bg-surface/10 p-4 text-sm font-bold text-surface">
          현장 모드는 축제가 진행 중일 때만 열려요.
        </p>
      </Shell>
    );
  }

  return (
    <Shell base={base} title={festival.name} live>
      <BingoTile base={base} state={bingo} />

      <div className="grid grid-cols-2 gap-2.5">
        <Link href={`${base}/glow`} className="flex min-h-28 flex-col justify-between rounded-card-lg bg-surface/10 p-3.5 text-surface hover:bg-surface/15">
          <Lightbulb className="h-6 w-6 text-brand" aria-hidden="true" />
          <span className="text-base font-black">응원봉 켜기</span>
        </Link>
        <Link href={`${base}/glow`} className="flex min-h-28 flex-col justify-between rounded-card-lg bg-surface/10 p-3.5 text-surface hover:bg-surface/15">
          <Camera className="h-6 w-6 text-brand" aria-hidden="true" />
          <span>
            <span className="block text-base font-black">포토 프레임</span>
            <span className="block text-xs font-bold text-surface/75">응원봉 켜고 [찍기]</span>
          </span>
        </Link>
      </div>

      {room ? (
        <Link href={`/chats/${encodeURIComponent(room.room_id)}`} className="flex min-h-14 items-center justify-between gap-3 rounded-card-lg bg-surface/10 px-4 text-surface hover:bg-surface/15">
          <span className="flex items-center gap-2 text-[15px] font-black">
            <MessageCircle className="h-5 w-5 text-brand" aria-hidden="true" />
            동행 채팅방
          </span>
          {room.unread_count > 0 ? (
            <span className="rounded-chip bg-brand-soft px-2.5 py-0.5 text-xs font-black text-ink">새 메시지 {room.unread_count}</span>
          ) : (
            <ChevronRight className="h-5 w-5" aria-hidden="true" />
          )}
        </Link>
      ) : null}

      <div className="grid grid-cols-3 gap-2">
        <InfoTile href={`${base}#live-info`} label="주변 혼잡" value={summary.crowd ?? "확인하기"} />
        <InfoTile href={`${base}#live-info`} label="날씨" value={summary.weather ?? "확인하기"} />
        <InfoTile href={`${base}#nearby`} label="화장실·편의" value="주변 지도" />
      </div>

      <Link href={returnRouteHref(festivalId)} className="mt-auto flex min-h-16 items-center justify-between rounded-card-lg bg-surface px-4 text-ink hover:bg-brand-soft">
        <span>
          <span className="block text-base font-black">집으로 가는 길</span>
          <span className="block text-xs font-bold text-ink/75">귀가 경로 · 안심 귀가</span>
        </span>
        <ChevronRight className="h-6 w-6" aria-hidden="true" />
      </Link>
    </Shell>
  );
}

function Shell({ base, title, live, children }: { base: string; title?: string; live?: boolean; children: React.ReactNode }) {
  return (
    <div className="px-4 py-3 pb-6">
      <section aria-labelledby="live-mode-heading" className="mx-auto flex min-h-[calc(100dvh-260px)] max-w-md flex-col gap-3 rounded-[28px] bg-ink p-4 text-surface">
        <div className="flex items-center justify-between gap-2">
          <Link href={base} className="flex min-h-11 items-center gap-0.5 text-sm font-bold text-surface/80 hover:text-surface">
            <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            상세
          </Link>
          {live ? <span className="rounded-chip bg-brand-soft px-2.5 py-1 text-[11px] font-black text-ink">진행 중 · 현장 모드</span> : null}
        </div>
        <h1 id="live-mode-heading" className="text-[22px] font-black leading-snug">{title ?? "현장 모드"}</h1>
        {children}
      </section>
    </div>
  );
}

function BingoTile({ base, state }: { base: string; state: BingoState }) {
  const board = state.kind === "board" ? state.board : null;
  const href = board ? `${base}/bingo?board=${encodeURIComponent(board.board_id)}` : `${base}/bingo`;
  const title = !board ? "축제 빙고 시작" : board.status === "active" ? "축제 빙고 이어하기" : "오늘의 카드 보기";
  const sub =
    state.kind === "loading" ? "불러오는 중…"
    : state.kind === "login" ? "로그인하면 미션 9칸을 채울 수 있어요"
    : !board ? "먹거리·공연·포토 미션 9칸"
    : `${board.lines}줄 완성 · ${board.done}/9칸 · ${board.room_id ? "동행과 같은 판" : "혼자 하는 판"}`;
  const marked = new Set(board?.cells.filter((c) => c.marked).map((c) => c.no) ?? []);

  return (
    <Link href={href} className="flex min-h-32 items-center gap-4 rounded-card-lg bg-brand-soft p-4 text-ink hover:bg-surface">
      <span aria-hidden="true" className="grid w-16 shrink-0 grid-cols-3 gap-1">
        {Array.from({ length: 9 }, (_, no) => (
          <span key={no} className={`aspect-square rounded-[4px] ${marked.has(no) ? "bg-brand" : "bg-ink/15"}`} />
        ))}
      </span>
      <span className="min-w-0">
        <span className="block text-lg font-black">{title}</span>
        <span className="mt-0.5 block text-[13px] font-bold text-ink/80">{sub}</span>
      </span>
    </Link>
  );
}

function InfoTile({ href, label, value }: { href: string; label: string; value: string }) {
  return (
    <Link href={href} className="flex min-h-16 flex-col justify-center gap-0.5 rounded-card bg-surface/10 px-3 py-2 hover:bg-surface/15">
      <span className="text-[11px] font-bold text-surface/75">{label}</span>
      <span className="truncate text-[15px] font-black text-surface">{value}</span>
    </Link>
  );
}
