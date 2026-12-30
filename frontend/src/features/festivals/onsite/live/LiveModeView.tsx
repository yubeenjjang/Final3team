"use client";

import Link from "next/link";
import { ChevronLeft, ChevronRight, Megaphone, MessageCircle } from "lucide-react";
import { useEffect, useState, type ComponentType, type ReactNode } from "react";

import { SafeReturnBanner } from "@/components/SafeReturnBanner";
import { listChatRooms, type ChatRoomItem } from "@/features/community/chats/api";
import { ApiError } from "@/lib/api/client";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { getFestivalCrowd, getFestivalWeather, type CrowdArea } from "../../live-info/api";
import { getPrecipitationLabel } from "../../live-info/liveInfoUtils";
import { getMyBingo, type BingoBoard } from "../bingo/api";
import { fourCutHref } from "../bingo/bingoLines";

/** 빙고 칸: 불러오는 중 · 로그인 필요 · 판 없음 · 판 있음 */
type BingoState = { kind: "loading" } | { kind: "login" } | { kind: "none" } | { kind: "board"; board: BingoBoard };

interface Summary {
  crowd: { level: string; color: CrowdArea["congest_color"]; stale: boolean } | null;
  weather: string | null;
}

const CROWD_DOT: Record<CrowdArea["congest_color"], string> = {
  green: "bg-crowd-green",
  yellow: "bg-crowd-yellow",
  orange: "bg-crowd-orange",
  red: "bg-crowd-red",
};

const card = "rounded-card-lg border border-line-light bg-surface shadow-card transition-colors hover:border-brand/40";

/**
 * 축제장에 온 사람을 위한 현장 모드. 자주 쓰는 것만 카드로 모은다.
 * 앱의 다른 화면과 같은 짜임(흰 바탕, 분홍 막대 제목, 흰 카드, 회색 칩, 안심 귀가 배너)을 쓴다.
 * 새 API는 A91(내 빙고판 목록) 하나이고 나머지는 기존 API를 다시 쓴다.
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

  // 진행 중일 때만 나머지를 부른다. 하나가 실패해도 다른 칸은 그대로 보인다.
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
        const primary = res.areas?.[0];
        const nearby = primary ? undefined : res.nearby_areas?.find(({ status, data }) => status === "ok" && data)
          ?? res.nearby_areas?.find(({ status, data }) => status === "stale" && data);
        const area = primary ?? nearby?.data;
        const stale = res.status === "stale" || nearby?.status === "stale";
        if (!signal.aborted) {
          setSummary((prev) => ({
            ...prev,
            crowd: area ? { level: area.congest_level, color: area.congest_color, stale } : null,
          }));
        }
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
        <p className="rounded-card-lg bg-surface-muted p-4 text-sm font-bold text-muted">축제 정보를 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>
      </Shell>
    );
  }
  if (!festival) {
    return (
      <Shell base={base}>
        <div role="status" aria-label="불러오는 중" className="h-96 animate-pulse rounded-card-lg bg-surface-muted" />
      </Shell>
    );
  }
  if (!ongoing) {
    return (
      <Shell base={base} subtitle={festival.name}>
        <p className="rounded-card-lg bg-surface-muted p-4 text-sm font-bold text-muted">
          현장 모드는 축제가 진행 중일 때만 열려요.
        </p>
      </Shell>
    );
  }

  return (
    <Shell base={base} subtitle={festival.name} live>
      <BingoCard base={base} festivalId={festivalId} state={bingo} />

      <section aria-labelledby="live-now-heading" className="space-y-2">
        <h2 id="live-now-heading" className="flex items-center gap-2 text-[15px] font-black text-ink">
          <span className="h-4 w-1.5 rounded-chip bg-brand" aria-hidden="true" />
          지금 현장
        </h2>
        <div className="grid grid-cols-3 gap-1.5">
          <InfoChip href={`${base}#live-info`} label="주변 혼잡">
            {summary.crowd?.stale ? "정보가 오래됐어요" : summary.crowd ? (
              <>
                <span className={`h-2 w-2 shrink-0 rounded-full ${CROWD_DOT[summary.crowd.color]}`} aria-hidden="true" />
                {summary.crowd.level}
              </>
            ) : "확인하기"}
          </InfoChip>
          <InfoChip href={`${base}#live-weather`} label="날씨">{summary.weather ?? "확인하기"}</InfoChip>
          <InfoChip href={`${base}#nearby`} label="화장실·편의">화장실 찾기</InfoChip>
        </div>
      </section>

      {/* 작은 휴대폰에서 챗봇 버튼에 가리지 않게 귀가 버튼을 위쪽에 둔다. */}
      <SafeReturnBanner festivalId={festivalId} />

      {/* 9칸을 채우면 위 카드가 네컷으로 바뀌므로 판으로 가는 길을 따로 남긴다. */}
      {bingo.kind === "board" && bingo.board.done >= 9 ? (
        <Link href={`${base}/bingo?board=${encodeURIComponent(bingo.board.board_id)}`} className={`${card} flex min-h-12 items-center justify-between gap-3 px-3.5 text-sm font-black text-ink`}>
          {bingo.board.status === "active" ? "빙고판 보기" : "오늘의 카드 보기"}
          <ChevronRight className="h-4 w-4 text-muted" aria-hidden="true" />
        </Link>
      ) : null}

      {room ? (
        <Link href={`/chats/${encodeURIComponent(room.room_id)}`} className={`${card} flex min-h-12 items-center justify-between gap-3 px-3.5`}>
          <span className="flex items-center gap-2 text-sm font-black text-ink">
            <MessageCircle className="h-[18px] w-[18px] text-brand" aria-hidden="true" />
            동행 채팅방
          </span>
          {room.unread_count > 0 ? (
            <span className="rounded-chip bg-brand-soft px-2.5 py-0.5 text-[11px] font-black text-ink">새 메시지 {room.unread_count}</span>
          ) : (
            <ChevronRight className="h-4 w-4 text-muted" aria-hidden="true" />
          )}
        </Link>
      ) : null}

      <FeatureCard href={`${base}/board`} icon={Megaphone} title="전광판" sub="문구를 크게 띄우기" />
    </Shell>
  );
}

function Shell({ base, subtitle, live, children }: { base: string; subtitle?: string; live?: boolean; children: ReactNode }) {
  return (
    <div className="mx-auto max-w-md space-y-3 px-4 pb-24 pt-3">
      <Link href={base} className="-ml-1 inline-flex min-h-11 items-center gap-0.5 text-xs font-bold text-muted hover:text-brand">
        <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        축제 상세
      </Link>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <h1 className="flex items-center gap-2 text-2xl font-black leading-tight tracking-tight text-ink">
            <span className="h-6 w-1.5 shrink-0 rounded-chip bg-brand" aria-hidden="true" />
            현장 모드
          </h1>
          {subtitle ? <p className="truncate text-xs font-medium text-muted" title={subtitle}>{subtitle}</p> : null}
        </div>
        {live ? (
          <span className="mt-1 flex shrink-0 items-center gap-1.5 rounded-chip bg-brand-soft px-2.5 py-1 text-[11px] font-black text-ink">
            <span className="h-1.5 w-1.5 rounded-full bg-brand" aria-hidden="true" />
            진행 중
          </span>
        ) : null}
      </div>
      {children}
    </div>
  );
}

function BingoCard({ base, festivalId, state }: { base: string; festivalId: string; state: BingoState }) {
  const board = state.kind === "board" ? state.board : null;
  const complete = board !== null && board.done >= 9;
  const href = complete ? fourCutHref(festivalId, board.board_id)
    : board ? `${base}/bingo?board=${encodeURIComponent(board.board_id)}` : `${base}/bingo`;
  const title = complete ? "숨은 네컷이 열렸어요" : !board ? "축제 빙고 시작" : board.status === "active" ? "축제 빙고 이어하기" : "오늘의 카드 보기";
  const sub =
    state.kind === "loading" ? "불러오는 중…"
    : state.kind === "login" ? "로그인하면 미션 9칸을 채울 수 있어요"
    : !board ? "먹거리·공연·포토 미션 9칸"
    : `${board.lines}줄 완성 · ${board.done}/9칸 · ${board.room_id ? "동행과 같은 판" : "혼자 하는 판"}`;
  const cta = complete ? "네컷 찍기" : state.kind === "login" ? "로그인" : !board ? "시작" : board.status === "active" ? "이어하기" : "카드";
  const marked = new Set(board?.cells.filter((c) => c.marked).map((c) => c.no) ?? []);

  return (
    <Link href={href} className={`${card} block space-y-2.5 p-3.5`}>
      <span className="flex items-center gap-3">
        <span aria-hidden="true" className="grid w-14 shrink-0 grid-cols-3 gap-[3px]">
          {Array.from({ length: 9 }, (_, no) => (
            <span
              key={no}
              className={`aspect-square rounded-[4px] border ${marked.has(no) ? "border-brand bg-brand" : "border-line-light bg-surface-muted"}`}
            />
          ))}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-base font-black text-ink">{title}</span>
          <span className="mt-0.5 block text-xs font-medium text-muted">{sub}</span>
        </span>
        <span className="shrink-0 rounded-chip bg-brand-soft px-3 py-1.5 text-xs font-black text-ink">{cta} ›</span>
      </span>
      {board ? (
        <span className="block h-1.5 overflow-hidden rounded-chip bg-surface-muted" aria-hidden="true">
          <span className="block h-full rounded-chip bg-brand" style={{ width: `${Math.round((board.done / 9) * 100)}%` }} />
        </span>
      ) : null}
    </Link>
  );
}

function FeatureCard({ href, icon: Icon, title, sub }: {
  href: string; icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>; title: string; sub: string;
}) {
  return (
    <Link href={href} className={`${card} flex min-h-16 items-center gap-3 p-3.5`}>
      <span className="flex h-9 w-9 items-center justify-center rounded-2xl bg-surface-soft">
        <Icon className="h-5 w-5 text-brand" aria-hidden={true} />
      </span>
      <span>
        <span className="block text-sm font-black text-ink">{title}</span>
        <span className="block text-[11px] font-medium text-muted">{sub}</span>
      </span>
    </Link>
  );
}

function InfoChip({ href, label, children }: { href: string; label: string; children: ReactNode }) {
  return (
    <Link href={href} className="flex min-h-14 flex-col justify-center gap-0.5 rounded-card bg-surface-muted px-2.5 py-2 hover:bg-surface-soft">
      <span className="text-[10px] font-bold text-muted">{label}</span>
      <span className="flex min-w-0 items-center gap-1 truncate text-[13px] font-black text-ink">{children}</span>
    </Link>
  );
}
