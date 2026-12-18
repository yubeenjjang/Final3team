"use client";

import { Camera } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { OnsiteGate, OnsiteHeading, type OnsiteContext } from "../OnsiteGate";
import { canShareFiles, canvasToBlob, downloadBlob, shareBlob } from "../shared/canvasExport";
import { composeFrame, formatStamp, loadPhoto } from "./composeFrame";
import { FRAME_COLORS } from "./frameColors";
import { WebcamCapture, detectCaptureMode } from "./WebcamCapture";

interface Photo {
  source: ImageBitmap | HTMLCanvasElement;
  stamp: string;
}

interface Shot {
  url: string;
  blob: Blob;
}

const COMPOSE_FAILED = "사진을 합성하지 못했어요. 다른 사진으로 다시 해 주세요.";

export function PhotoFrameView({ festivalId }: { festivalId: string }) {
  return (
    <OnsiteGate festivalId={festivalId} title="포토 프레임">
      {(context) => <PhotoFrame festivalId={festivalId} {...context} />}
    </OnsiteGate>
  );
}

/** 사진을 축제 이름 프레임에 넣는다. 사진은 기기 안에서만 다루고 서버로 보내지 않는다. */
function PhotoFrame({ festivalId, festival, serverNow }: OnsiteContext & { festivalId: string }) {
  const [color, setColor] = useState<string>(FRAME_COLORS[0].hex);
  const [photo, setPhoto] = useState<Photo | null>(null);
  const [shot, setShot] = useState<Shot | null>(null);
  const [webcamOpen, setWebcamOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);
  const inputRef = useRef<HTMLInputElement>(null);

  // 사진이나 색이 바뀌면 다시 합성한다. 색을 빠르게 바꾸면 마지막 것만 남긴다.
  useEffect(() => {
    if (!photo) return;
    let cancelled = false;
    void (async () => {
      try {
        await document.fonts?.ready;
        if (cancelled) return;
        const canvas = composeFrame(
          photo.source,
          { color, title: festival.name, place: festival.venue_name ?? null, stamp: photo.stamp },
          getComputedStyle(document.body).fontFamily,
        );
        const blob = await canvasToBlob(canvas);
        if (!cancelled) setShot({ url: URL.createObjectURL(blob), blob });
      } catch {
        if (!cancelled) setNotice(COMPOSE_FAILED);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [photo, color, festival]);

  useEffect(() => () => {
    if (shot) URL.revokeObjectURL(shot.url);
  }, [shot]);

  useEffect(() => () => {
    if (photo && "close" in photo.source) photo.source.close();
  }, [photo]);

  const applyPhoto = (source: Photo["source"]) => {
    setNotice(null);
    setPhoto({ source, stamp: formatStamp(serverNow()) });
  };

  const startCapture = () => {
    if (detectCaptureMode() === "webcam") setWebcamOpen(true);
    else inputRef.current?.click();
  };

  const onFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      applyPhoto(await loadPhoto(file));
    } catch {
      setNotice(COMPOSE_FAILED);
    }
  };

  const fileName = () => `noldaga-${festivalId}-${Date.now()}.jpg`;

  const save = () => {
    if (!shot) return;
    downloadBlob(shot.blob, fileName());
    setNotice("기기에 저장했어요. 다운로드 폴더(휴대폰은 파일 앱)에서 볼 수 있어요.");
  };

  const share = async () => {
    if (!shot) return;
    if ((await shareBlob(shot.blob, fileName())) === "failed") setNotice("공유하지 못했어요. [저장]으로 기기에 남겨 주세요.");
  };

  return (
    <div className="mx-auto max-w-md space-y-4 px-4 py-3 pb-6">
      <OnsiteHeading festivalId={festivalId} title="포토 프레임" sub="사진에 축제 이름과 날짜를 넣어요" />
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        capture="environment"
        className="hidden"
        aria-hidden="true"
        tabIndex={-1}
        onChange={onFile}
      />

      {shot ? (
        // eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL
        <img src={shot.url} alt={`${festival.name} 포토 프레임`} className="mx-auto max-h-[44vh] w-auto rounded-card border border-line-light shadow-card" />
      ) : (
        <button
          type="button"
          onClick={startCapture}
          className="mx-auto flex aspect-[4/5] w-full max-w-[280px] flex-col rounded-card border border-line-light p-3 shadow-card"
          style={{ backgroundColor: color }}
        >
          <span className="flex w-full flex-1 flex-col items-center justify-center gap-2 rounded-control bg-surface-muted text-sm font-extrabold text-ink">
            <Camera className="h-8 w-8 text-brand" aria-hidden="true" />
            눌러서 사진 찍기
          </span>
          <span className="mt-3 w-full truncate rounded-control bg-surface px-3 py-2 text-left text-sm font-black text-ink">{festival.name}</span>
        </button>
      )}

      <div role="group" aria-label="프레임 색" className="flex justify-center gap-4">
        {FRAME_COLORS.map((c) => (
          <button
            key={c.hex}
            type="button"
            aria-label={c.name}
            aria-pressed={color === c.hex}
            onClick={() => setColor(c.hex)}
            className={`h-11 w-11 rounded-full border-4 border-surface ring-2 ${color === c.hex ? "ring-ink" : "ring-line-strong"}`}
            style={{ backgroundColor: c.hex }}
          />
        ))}
      </div>

      {notice ? <p role="status" className="text-center text-sm font-bold text-ink">{notice}</p> : null}

      {shot ? (
        <div className="flex gap-2">
          <button type="button" onClick={save} className="min-h-12 flex-1 rounded-chip bg-brand px-4 text-base font-extrabold text-surface">저장</button>
          {shareable ? (
            <button type="button" onClick={() => void share()} className="min-h-12 rounded-chip border border-line-strong px-5 text-sm font-extrabold text-ink">공유</button>
          ) : null}
          <button type="button" onClick={startCapture} className="min-h-12 rounded-chip border border-line-strong px-5 text-sm font-extrabold text-ink">다시 찍기</button>
        </div>
      ) : (
        <button type="button" onClick={startCapture} className="min-h-12 w-full rounded-chip bg-brand px-4 text-base font-extrabold text-surface">찍기</button>
      )}
      <p className="text-center text-xs font-medium leading-5 text-muted">사진은 서버로 보내지 않고 이 기기에서만 만들어요.</p>

      {webcamOpen ? (
        <WebcamCapture
          onCapture={(frame) => {
            setWebcamOpen(false);
            applyPhoto(frame);
          }}
          onCancel={() => setWebcamOpen(false)}
          onPickFile={() => {
            setWebcamOpen(false);
            inputRef.current?.click();
          }}
        />
      ) : null}
    </div>
  );
}
