"use client";

import { useEffect, useRef, useState } from "react";

export type CaptureMode = "camera-app" | "webcam" | "file";

/**
 * 사진을 어떻게 받을지 고른다.
 * - 터치 화면(휴대폰·태블릿): `<input capture>`로 기기 카메라 앱을 연다.
 * - 노트북: 웹캠을 화면에 띄운다(`<input capture>`를 노트북 브라우저는 무시하고 파일 선택 창을 연다).
 * - 웹캠을 쓸 수 없는 브라우저: 파일 고르기.
 */
export function pickCaptureMode(env: { coarsePointer: boolean; hasGetUserMedia: boolean }): CaptureMode {
  if (env.coarsePointer) return "camera-app";
  return env.hasGetUserMedia ? "webcam" : "file";
}

export function detectCaptureMode(): CaptureMode {
  if (typeof window === "undefined") return "camera-app";
  return pickCaptureMode({
    coarsePointer: window.matchMedia?.("(pointer: coarse)").matches ?? false,
    hasGetUserMedia: typeof navigator.mediaDevices?.getUserMedia === "function",
  });
}

/** 웹캠 화면을 띄우고 [찍기]를 누른 순간의 장면을 캔버스로 넘긴다. 영상은 기기 밖으로 보내지 않는다. */
export function WebcamCapture({
  onCapture,
  onCancel,
  onPickFile,
}: {
  onCapture: (frame: HTMLCanvasElement) => void;
  onCancel: () => void;
  /** 웹캠을 못 쓸 때 사진 파일 고르기. 파일 선택 창은 사용자가 누른 순간에만 열리므로 버튼으로 받는다. */
  onPickFile: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    navigator.mediaDevices
      .getUserMedia({ video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false })
      .then((stream) => {
        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        streamRef.current = stream;
        const video = videoRef.current;
        if (video) {
          video.srcObject = stream;
          void video.play().catch(() => undefined);
        }
      })
      .catch(() => {
        // 권한 거부·웹캠 없음 → 파일 고르기 버튼을 보여 준다.
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
  }, []);

  const shoot = () => {
    const video = videoRef.current;
    if (!video || !video.videoWidth || !video.videoHeight) return;
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
    onCapture(canvas);
  };

  return (
    <div role="dialog" aria-modal="true" aria-label="웹캠으로 찍기" className="fixed inset-0 z-[110] flex flex-col items-center justify-center gap-4 bg-black/85 p-5">
      {/* 미리보기만 거울처럼 뒤집는다(저장되는 사진은 원래 방향). */}
      <video
        ref={videoRef}
        data-testid="webcam-preview"
        autoPlay
        playsInline
        muted
        onLoadedData={() => setReady(true)}
        className="max-h-[70vh] w-auto max-w-full -scale-x-100 rounded-card bg-black"
      />
      <p role="status" className="text-center text-sm font-bold text-white">
        {failed
          ? "웹캠을 쓸 수 없어요. 카메라 권한을 허용하거나 사진 파일을 골라 주세요."
          : ready ? "준비되면 [찍기]를 눌러 주세요." : "웹캠을 켜는 중…"}
      </p>
      <div className="flex w-full max-w-sm gap-2">
        {failed ? (
          <button
            type="button"
            onClick={onPickFile}
            className="flex-1 rounded-chip bg-brand px-4 py-3 text-sm font-extrabold text-surface"
          >
            사진 파일 고르기
          </button>
        ) : (
          <button
            type="button"
            onClick={shoot}
            disabled={!ready}
            className="flex-1 rounded-chip bg-brand px-4 py-3 text-sm font-extrabold text-surface disabled:opacity-60"
          >
            찍기
          </button>
        )}
        <button type="button" onClick={onCancel} className="rounded-chip bg-white px-4 py-3 text-sm font-extrabold text-black">
          취소
        </button>
      </div>
    </div>
  );
}
