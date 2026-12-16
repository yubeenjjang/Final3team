"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { getFestivalDetail, type FestivalDetail } from "../../detail/api";
import { composeFrame, formatStamp, loadPhoto } from "../frame/composeFrame";
import { WebcamCapture, detectCaptureMode } from "../frame/WebcamCapture";
import { canShareFiles, canvasToBlob, downloadBlob, readableTextColor, shareBlob } from "../shared/canvasExport";
import { getGlowConfig, type GlowConfig } from "./api";
import { IDLE_COLOR, colorAt, effectiveBeatMs } from "./beat";
import { syncClock, type ServerClock } from "./clockSync";

const RESYNC_MS = 60_000;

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

  // 켜져 있는 동안: 색 계산, 1분마다 시각 다시 맞추기, 화면 꺼짐 방지
  useEffect(() => {
    if (phase !== "on" || !config) return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const beatMs = effectiveBeatMs(config.beat_ms, reduced);
    const tick = window.setInterval(() => {
      const clock = clockRef.current;
      if (clock) setColor(colorAt(clock(), beatMs, config.palette));
    }, 100);
    const resyncTimer = window.setInterval(() => void resync(), RESYNC_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void resync();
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
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const shotColor = config && clockRef.current
      ? colorAt(serverMs, effectiveBeatMs(config.beat_ms, reduced), config.palette)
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

  const ink = readableTextColor(color);

  return (
    <>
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
        <div className="mx-auto mt-6 max-w-md space-y-5 rounded-card-lg border border-line-light bg-surface p-6 shadow-card">
          <div className="space-y-1">
            <p className="text-xs font-bold text-muted">{festival?.name}</p>
            <h1 className="text-2xl font-black">응원봉 모드</h1>
          </div>
          <p className="text-sm leading-6">
            같은 축제에서 응원봉을 켠 사람들의 휴대폰이 <b>같은 박자에 같은 색</b>으로 바뀌어요. 공연을 볼 때 머리 위로 들어 보세요.
          </p>
          <div role="note" className="rounded-card bg-brand-soft p-4 text-sm leading-6">
            <b>화면 전체의 색이 천천히 바뀝니다.</b> 빛에 민감하다면 쓰지 마세요. 끄기 버튼으로 언제든 끌 수 있어요.
          </div>
          <p className="text-xs text-muted">화면 밝기를 올리면 더 잘 보여요. [찍기]로 지금 색 프레임 사진을 남길 수 있고, 사진은 기기에만 저장돼요.</p>
          {notice ? <p role="alert" className="text-sm font-bold text-brand">{notice}</p> : null}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void turnOn()}
              disabled={busy}
              className="flex-1 rounded-chip bg-brand px-4 py-3 text-sm font-extrabold text-surface disabled:opacity-60"
            >
              {busy ? "시각 맞추는 중…" : "응원봉 켜기"}
            </button>
            <Link
              href={`/festivals/${encodeURIComponent(festivalId)}`}
              className="rounded-chip border border-line-light px-4 py-3 text-sm font-extrabold"
            >
              돌아가기
            </Link>
          </div>
        </div>
      ) : null}

      {phase === "on" ? (
        <div
          data-testid="glow-surface"
          className="fixed inset-0 z-[100] flex flex-col justify-between p-5"
          style={{ backgroundColor: color, color: ink, transition: "background-color 400ms ease, color 400ms ease" }}
        >
          <div className="flex items-start justify-between gap-3 text-sm font-extrabold">
            <span>{festival?.name}</span>
            {wakeLockOk === false ? <span className="text-xs font-bold opacity-80">화면 자동 꺼짐을 잠시 꺼 주세요</span> : null}
          </div>
          {notice ? <p role="status" className="text-center text-sm font-bold">{notice}</p> : null}
          <div className="flex gap-3">
            <button
              type="button"
              onClick={startCapture}
              disabled={busy}
              className="flex-1 rounded-chip bg-black/80 px-4 py-4 text-base font-extrabold text-white disabled:opacity-60"
            >
              {busy ? "합성 중…" : "찍기"}
            </button>
            <button
              type="button"
              onClick={turnOff}
              className="rounded-chip bg-white/85 px-5 py-4 text-base font-extrabold text-black"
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
