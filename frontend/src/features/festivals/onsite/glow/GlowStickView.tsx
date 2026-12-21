"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { composeFrame, formatStamp, loadPhoto } from "../frame/composeFrame";
import { WebcamCapture, detectCaptureMode } from "../frame/WebcamCapture";
import { canShareFiles, canvasToBlob, downloadBlob, shareBlob } from "../shared/canvasExport";
import { getGlowConfig, type GlowConfig } from "./api";
import {
  IDLE_COLOR,
  SEATS,
  breathDelayMs,
  colorAt,
  colorPeriodMs,
  crowdBarOffsetMs,
  waveOffsetMs,
  type Seat,
} from "./beat";
import { syncClock, type ServerClock } from "./clockSync";

const RESYNC_MS = 60_000;
const COLOR_TICK_MS = 1_000;
const CROWD_BARS = [26, 34, 30, 38, 32, 36, 28, 34, 26];

/** 숨쉬기 애니메이션. 움직임 줄이기 설정이면 멈추고 밝은 상태로 둔다. */
const GLOW_CSS = `
@keyframes glow-halo{0%,100%{opacity:.45;transform:scale(.92)}50%{opacity:1;transform:scale(1.05)}}
@keyframes glow-core{0%,100%{filter:brightness(.8)}50%{filter:brightness(1.12)}}
@keyframes glow-bar{0%,100%{opacity:.2}50%{opacity:1}}
.glow-halo{animation:glow-halo var(--beat) ease-in-out infinite}
.glow-core{animation:glow-core var(--beat) ease-in-out infinite}
.glow-bar{animation:glow-bar var(--beat) ease-in-out infinite}
@media (prefers-reduced-motion: reduce){.glow-halo,.glow-core,.glow-bar{animation:none}}
`;

type Phase = "loading" | "error" | "unavailable" | "intro" | "on";

interface Shot {
  url: string;
  blob: Blob;
}

export function GlowStickView({ festivalId }: { festivalId: string }) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [festival, setFestival] = useState<FestivalDetail | null>(null);
  const [config, setConfig] = useState<GlowConfig | null>(null);
  const [color, setColor] = useState(IDLE_COLOR);
  const [wakeLockOk, setWakeLockOk] = useState<boolean | null>(null);
  const [shot, setShot] = useState<Shot | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [shotNotice, setShotNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);
  const [webcamOpen, setWebcamOpen] = useState(false);
  /** 객석 물결 자리. null = 물결 끔(모두 같은 순간에 밝아짐). */
  const [seat, setSeat] = useState<Seat | null>(null);
  /** 숨쉬기 애니메이션을 마지막으로 서버 시각에 맞춘 순간. 바뀌면 애니메이션을 새로 붙인다. */
  const [anchorMs, setAnchorMs] = useState<number | null>(null);

  const clockRef = useRef<ServerClock | null>(null);
  const wakeLockRef = useRef<WakeLockSentinel | null>(null);
  const captureRef = useRef<{ color: string; serverMs: number } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([getFestivalDetail(festivalId, controller.signal), getGlowConfig(festivalId, controller.signal)])
      .then(([detail, glow]) => {
        setFestival(detail);
        setConfig(glow);
        setPhase(glow.onsite_available ? "intro" : "unavailable");
      })
      .catch(() => {
        if (!controller.signal.aborted) setPhase("error");
      });
    return () => controller.abort();
  }, [festivalId]);

  const resync = useCallback(async () => {
    try {
      clockRef.current = await syncClock(async () => (await getGlowConfig(festivalId)).server_now_ms);
    } catch {
      // 다시 맞추기에 실패하면 이전 값으로 계속 간다.
    }
  }, [festivalId]);

  const requestWakeLock = useCallback(async () => {
    if (!("wakeLock" in navigator)) {
      setWakeLockOk(false);
      return;
    }
    try {
      wakeLockRef.current = await navigator.wakeLock.request("screen");
      setWakeLockOk(true);
    } catch {
      setWakeLockOk(false);
    }
  }, []);

  // 켜져 있는 동안: 색 계산(약 3분에 한 번 바뀜), 1분마다 시각 다시 맞추기, 화면 꺼짐 방지
  useEffect(() => {
    if (phase !== "on" || !config) return;
    const period = colorPeriodMs(config.beat_ms);
    const update = () => {
      const clock = clockRef.current;
      if (clock) setColor(colorAt(clock(), period, config.palette));
    };
    update();
    const tick = window.setInterval(update, COLOR_TICK_MS);
    const realign = async () => {
      await resync();
      if (clockRef.current) setAnchorMs(clockRef.current());
    };
    const resyncTimer = window.setInterval(() => void realign(), RESYNC_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void realign();
        void requestWakeLock();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(tick);
      window.clearInterval(resyncTimer);
      document.removeEventListener("visibilitychange", onVisible);
      void wakeLockRef.current?.release().catch(() => undefined);
      wakeLockRef.current = null;
    };
  }, [phase, config, resync, requestWakeLock]);

  useEffect(() => () => {
    if (shot) URL.revokeObjectURL(shot.url);
  }, [shot]);

  const turnOn = async () => {
    // 전체 화면 요청은 버튼을 누른 그 순간에만 허용되므로 먼저 부른다.
    void document.documentElement.requestFullscreen?.().catch(() => undefined);
    setBusy(true);
    await resync();
    setBusy(false);
    if (!clockRef.current) {
      setNotice("서버 시각을 받지 못했어요. 잠시 뒤 다시 켜 주세요.");
      return;
    }
    setAnchorMs(clockRef.current());
    setPhase("on");
    void requestWakeLock();
  };

  const turnOff = () => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    setPhase("intro");
  };

  /** 찍는 순간의 색과 시각. 화면 색(state)은 0.1초마다 갱신되므로 서버 시각으로 바로 계산한다. */
  const markMoment = () => {
    const serverMs = clockRef.current?.() ?? Date.now();
    const shotColor = config && clockRef.current
      ? colorAt(serverMs, colorPeriodMs(config.beat_ms), config.palette)
      : color;
    captureRef.current = { color: shotColor, serverMs };
  };

  const startCapture = () => {
    setNotice(null);
    if (detectCaptureMode() === "webcam") {
      setWebcamOpen(true);
      return;
    }
    markMoment();
    inputRef.current?.click();
  };

  const onWebcamShot = (frame: HTMLCanvasElement) => {
    markMoment();
    setWebcamOpen(false);
    void makeShot(frame);
  };

  const pickFileInstead = () => {
    setWebcamOpen(false);
    markMoment();
    inputRef.current?.click();
  };

  const onPhoto = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setBusy(true);
    try {
      const photo = await loadPhoto(file);
      await makeShot(photo);
      photo.close?.();
    } catch {
      setNotice("사진을 합성하지 못했어요. 다른 사진으로 다시 해 주세요.");
    } finally {
      setBusy(false);
    }
  };

  const makeShot = async (photo: CanvasImageSource & { width: number; height: number }) => {
    const captured = captureRef.current;
    if (!captured || !festival) return;
    setBusy(true);
    setNotice(null);
    try {
      await document.fonts?.ready;
      const canvas = composeFrame(
        photo,
        {
          color: captured.color,
          title: festival.name,
          place: festival.venue_name ?? null,
          stamp: formatStamp(captured.serverMs),
        },
        getComputedStyle(document.body).fontFamily,
      );
      const blob = await canvasToBlob(canvas);
      setShotNotice(null);
      setShot({ url: URL.createObjectURL(blob), blob });
    } catch {
      setNotice("사진을 합성하지 못했어요. 다른 사진으로 다시 해 주세요.");
    } finally {
      setBusy(false);
    }
  };

  const shotName = () => `noldaga-${festivalId}-${Date.now()}.jpg`;

  const saveShot = () => {
    if (!shot) return;
    downloadBlob(shot.blob, shotName());
    setShotNotice("기기에 저장했어요. 다운로드 폴더(휴대폰은 파일 앱)에서 볼 수 있어요.");
  };

  const shareShot = async () => {
    if (!shot) return;
    const result = await shareBlob(shot.blob, shotName());
    if (result === "failed") setShotNotice("공유하지 못했어요. [저장]으로 기기에 남겨 주세요.");
  };

  if (phase === "loading") {
    return <div role="status" className="mx-auto mt-10 h-40 max-w-md animate-pulse rounded-card-lg bg-surface-muted" />;
  }

  if (phase === "error" || phase === "unavailable") {
    return (
      <div className="mx-auto mt-10 max-w-md space-y-4 rounded-card-lg border border-line-light bg-surface p-6 text-center">
        <p className="text-base font-extrabold">
          {phase === "error" ? "응원봉 정보를 불러오지 못했어요." : "응원봉 모드는 축제가 진행 중일 때만 켤 수 있어요."}
        </p>
        <Link href={`/festivals/${encodeURIComponent(festivalId)}`} className="inline-block text-sm font-extrabold text-brand">
          ‹ 축제 상세로
        </Link>
      </div>
    );
  }

  const beatMs = config?.beat_ms ?? 3000;
  const delayFor = (offsetMs: number) => `${anchorMs === null ? 0 : breathDelayMs(anchorMs, beatMs, offsetMs)}ms`;
  const glowVars = { "--beat": `${beatMs}ms` } as React.CSSProperties;
  const seatLabel = seat === null ? null : SEATS[seat].label;

  const seatPicker = seat !== null ? (
    <div role="group" aria-label="무대 기준 내 자리" className="grid grid-cols-3 gap-2">
      {SEATS.map((s) => (
        <button
          key={s.seat}
          type="button"
          aria-pressed={seat === s.seat}
          onClick={() => setSeat(s.seat)}
          className={`min-h-11 rounded-card border text-sm font-bold ${
            seat === s.seat ? "border-white bg-white text-black" : "border-white/25 text-white"
          }`}
        >
          {s.label}
        </button>
      ))}
    </div>
  ) : null;

  return (
    <>
      <style>{GLOW_CSS}</style>
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        capture="environment"
        className="hidden"
        aria-hidden="true"
        tabIndex={-1}
        onChange={onPhoto}
      />

      {phase === "intro" ? (
        <div className="mx-auto mt-6 max-w-md space-y-5 rounded-card-lg bg-zinc-950 p-6 text-white shadow-card">
          <div className="space-y-1">
            <p className="text-xs font-bold text-white/65">{festival?.name}</p>
            <h1 className="text-2xl font-black">응원봉 모드</h1>
          </div>
          <div className="relative flex h-44 items-center justify-center overflow-hidden rounded-card border border-white/10 bg-zinc-900" style={glowVars} aria-hidden="true">
            <div className="glow-halo absolute h-60 w-60 rounded-full" style={{ background: `radial-gradient(circle, ${config?.palette[0] ?? IDLE_COLOR} 0%, transparent 62%)` }} />
            <div className="glow-core relative h-20 w-20 rounded-full" style={{ background: `radial-gradient(circle at 50% 42%, #fff 0%, #fff 18%, ${config?.palette[0] ?? IDLE_COLOR} 60%)` }} />
          </div>
          <p className="text-sm leading-6">
            같은 축제에서 켠 사람들의 응원봉이 <b>같은 박자로 숨쉬듯</b> 빛나요. 공연을 볼 때 머리 위로 들어 보세요.
          </p>
          <div className="space-y-3 rounded-card border border-white/15 p-4">
            <div className="flex items-center justify-between gap-3">
              <div>
                <p className="text-sm font-black">객석 물결 같이 켜기</p>
                <p className="text-xs text-white/65">선택 · 자리 따라 빛이 파도처럼 지나가요</p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={seat !== null}
                aria-label="객석 물결 같이 켜기"
                onClick={() => setSeat(seat === null ? 1 : null)}
                className={`flex h-8 w-[52px] shrink-0 rounded-full p-[3px] ${seat !== null ? "justify-end bg-brand" : "justify-start bg-white/25"}`}
              >
                <span className="h-[26px] w-[26px] rounded-full bg-white" />
              </button>
            </div>
            {seatPicker}
          </div>
          <div role="note" className="rounded-card bg-white/10 p-4 text-xs leading-5 text-white/85">
            빛이 천천히 밝아졌다 어두워지고, 색은 3분쯤에 한 번 바뀌어요. 깜빡이지 않지만 빛에 민감하다면 쓰지 마세요. [찍기]로 지금 색 프레임 사진을 남길 수 있고, 사진은 기기에만 저장돼요.
          </div>
          {notice ? <p role="alert" className="text-sm font-bold text-rose-300">{notice}</p> : null}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void turnOn()}
              disabled={busy}
              className="flex-1 rounded-chip bg-white px-4 py-3 text-sm font-extrabold text-black disabled:opacity-60"
            >
              {busy ? "시각 맞추는 중…" : "응원봉 켜기"}
            </button>
            <Link
              href={`/festivals/${encodeURIComponent(festivalId)}`}
              className="rounded-chip border border-white/25 px-4 py-3 text-sm font-extrabold text-white"
            >
              돌아가기
            </Link>
          </div>
        </div>
      ) : null}

      {phase === "on" ? (
        <div
          data-testid="glow-surface"
          className="fixed inset-0 z-[100] flex flex-col gap-4 overflow-hidden bg-zinc-950 p-5 text-white"
          style={glowVars}
        >
          <div className="relative z-10 flex items-start justify-between gap-3">
            <span className="text-base font-extrabold">{festival?.name}</span>
            <span className="flex items-center gap-1.5 rounded-full border border-white/15 px-2.5 py-1.5 text-xs font-bold">
              <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} />
              {seatLabel ? `물결 · ${seatLabel}` : "박자 맞춤"}
            </span>
          </div>
          {wakeLockOk === false ? <p className="relative z-10 text-xs font-bold text-white/70">화면 자동 꺼짐을 잠시 꺼 주세요</p> : null}

          <div key={`stick-${anchorMs}-${seat}`} data-testid="glow-stick" className="relative flex flex-1 flex-col items-center justify-center" aria-hidden="true">
            <div
              className="glow-halo absolute left-1/2 top-1/2 h-[400px] w-[400px] rounded-full"
              style={{ marginTop: -280, marginLeft: -200, /* 숨쉬기 애니메이션이 transform을 쓰므로 가운데 맞춤은 margin으로 */ background: `radial-gradient(circle, ${color} 0%, transparent 62%)`, animationDelay: delayFor(waveOffsetMs(seat)), transition: "background 2s ease" }}
            />
            <div
              className="glow-core relative flex h-44 w-44 items-center justify-center rounded-full"
              style={{
                background: `radial-gradient(circle at 50% 42%, #fff 0%, #fff 18%, ${color} 58%, ${color}aa 100%)`,
                boxShadow: `0 0 40px ${color}, inset 0 -18px 40px rgba(0,0,0,.25)`,
                animationDelay: delayFor(waveOffsetMs(seat)),
                transition: "background 2s ease, box-shadow 2s ease",
              }}
            >
              <svg width="80" height="80" viewBox="0 0 92 92" className="opacity-90">
                <path d="M46 10 L55 36 L82 36 L60 52 L68 78 L46 62 L24 78 L32 52 L10 36 L37 36 Z" fill="none" stroke="#fff" strokeWidth="3" strokeLinejoin="round" />
              </svg>
            </div>
            <div className="relative -mt-1.5 h-40 w-8 rounded-b-2xl rounded-t-md bg-gradient-to-r from-zinc-900 via-zinc-700 to-zinc-900 ring-1 ring-zinc-800" />
          </div>

          {seat !== null ? (
            <div key={`crowd-${anchorMs}`} className="relative z-10 flex flex-col items-center gap-2">
              <div className="flex items-end gap-2" aria-hidden="true">
                {CROWD_BARS.map((h, i) => (
                  <span
                    key={i}
                    className={`glow-bar w-3 rounded-t-md rounded-b-sm ${Math.floor(i / 3) === seat && i % 3 === 1 ? "outline outline-2 outline-offset-[3px] outline-white" : ""}`}
                    style={{ height: h, backgroundColor: color, animationDelay: delayFor(crowdBarOffsetMs(i)) }}
                  />
                ))}
              </div>
              <span className="text-xs font-bold text-white/80">왼쪽부터 빛이 지나가요 · 테두리가 나</span>
              <div className="w-full max-w-sm">{seatPicker}</div>
            </div>
          ) : null}

          {notice ? <p role="status" className="relative z-10 text-center text-sm font-bold">{notice}</p> : null}
          <div className="relative z-10 flex justify-center">
            <button
              type="button"
              aria-pressed={seat !== null}
              onClick={() => setSeat(seat === null ? 1 : null)}
              className={`min-h-10 rounded-full border px-4 text-sm font-bold ${seat !== null ? "border-white" : "border-white/25"}`}
            >
              {seat !== null ? "물결 끄기" : "객석 물결 켜기"}
            </button>
          </div>
          <div className="relative z-10 mx-auto flex w-full max-w-md gap-3">
            <button
              type="button"
              onClick={startCapture}
              disabled={busy}
              className="flex-1 rounded-chip bg-white px-4 py-4 text-base font-extrabold text-black disabled:opacity-60"
            >
              {busy ? "합성 중…" : "찍기"}
            </button>
            <button
              type="button"
              onClick={turnOff}
              className="rounded-chip border border-white/30 px-5 py-4 text-base font-extrabold text-white"
            >
              끄기
            </button>
          </div>
        </div>
      ) : null}

      {webcamOpen ? (
        <WebcamCapture onCapture={onWebcamShot} onCancel={() => setWebcamOpen(false)} onPickFile={pickFileInstead} />
      ) : null}
      {shot ? (
        <div role="dialog" aria-modal="true" aria-label="포토 프레임 미리보기" className="fixed inset-0 z-[110] flex flex-col items-center justify-center gap-4 bg-black/85 p-5">
          {/* eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL */}
          <img src={shot.url} alt={`${festival?.name ?? "축제"} 포토 프레임`} className="max-h-[70vh] w-auto rounded-card" />
          {shotNotice ? <p role="status" className="text-center text-sm font-bold text-white">{shotNotice}</p> : null}
          <div className="flex w-full max-w-sm gap-2">
            <button type="button" onClick={saveShot} className="flex-1 rounded-chip bg-brand px-4 py-3 text-sm font-extrabold text-surface">
              저장
            </button>
            {shareable ? (
              <button type="button" onClick={() => void shareShot()} className="rounded-chip bg-white px-4 py-3 text-sm font-extrabold text-black">
                공유
              </button>
            ) : null}
            <button type="button" onClick={() => setShot(null)} className="rounded-chip bg-white px-4 py-3 text-sm font-extrabold text-black">
              닫기
            </button>
          </div>
        </div>
      ) : null}
    </>
  );
}
