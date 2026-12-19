"use client";

import { Camera } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { OnsiteGate, OnsiteHeading, type OnsiteContext } from "../OnsiteGate";
import { loadBrandLogo } from "../shared/brandLogo";
import { canShareFiles, canvasToBlob, downloadBlob, shareBlob } from "../shared/canvasExport";
import { composeCuts, formatStamp, loadPhoto, shrinkPhoto, type CutShape } from "./composeCuts";
import { clearCuts, loadCuts, saveCut } from "./cutStore";
import { PAPER_COLORS } from "./frameColors";
import { WebcamCapture, detectCaptureMode } from "./WebcamCapture";

const SLOTS = ["도착", "먹거리", "공연", "마무리"] as const;
const SHAPES: readonly { shape: CutShape; label: string }[] = [
  { shape: "strip", label: "세로 띠" },
  { shape: "square", label: "네모" },
];

interface Cut {
  blob: Blob;
  url: string;
  takenAt: number;
}

type Cuts = (Cut | null)[];
const EMPTY: Cuts = [null, null, null, null];

export function FourCutView({ festivalId }: { festivalId: string }) {
  return (
    <OnsiteGate festivalId={festivalId} title="축제 네컷">
      {(context) => <FourCut festivalId={festivalId} {...context} />}
    </OnsiteGate>
  );
}

/** 도착부터 마무리까지 네 장을 모아 한 장으로 만든다. 사진은 이 기기에만 있고 서버로 보내지 않는다. */
function FourCut({ festivalId, festival, serverNow }: OnsiteContext & { festivalId: string }) {
  const [cuts, setCuts] = useState<Cuts | null>(null);
  const [done, setDone] = useState(false);
  const [webcamOpen, setWebcamOpen] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  /** 지금 찍는 칸 */
  const slotRef = useRef(0);
  const urlsRef = useRef(new Set<string>());

  const toUrl = (blob: Blob) => {
    const url = URL.createObjectURL(blob);
    urlsRef.current.add(url);
    return url;
  };

  useEffect(() => {
    let cancelled = false;
    const urls = urlsRef.current;
    loadCuts(festivalId, serverNow())
      .catch(() => []) // 저장소를 못 쓰는 브라우저(비공개 창 등)는 빈 칸에서 시작한다.
      .then((stored) => {
        if (cancelled) return;
        const next = [...EMPTY];
        for (const { slot, blob, takenAt } of stored) next[slot] = { blob, takenAt, url: toUrl(blob) };
        setCuts(next);
      });
    return () => {
      cancelled = true;
      urls.forEach((url) => URL.revokeObjectURL(url));
      urls.clear();
    };
  }, [festivalId, serverNow]);

  if (!cuts) return <div role="status" aria-label="불러오는 중" className="mx-auto mt-10 h-40 max-w-md animate-pulse rounded-card-lg bg-surface-muted" />;

  const left = cuts.filter((cut) => !cut).length;
  const nextSlot = cuts.indexOf(null);

  const startCapture = (slot: number) => {
    slotRef.current = slot;
    setNotice(null);
    setConfirmClear(false);
    if (detectCaptureMode() === "webcam") setWebcamOpen(true);
    else inputRef.current?.click();
  };

  const addPhoto = async (open: () => Promise<ImageBitmap | HTMLCanvasElement>) => {
    const slot = slotRef.current;
    let blob: Blob;
    try {
      const photo = await open();
      blob = await shrinkPhoto(photo);
      if ("close" in photo) photo.close();
    } catch {
      setNotice("사진을 불러오지 못했어요. 다른 사진으로 다시 해 주세요.");
      return;
    }
    const takenAt = serverNow();
    const cut = { blob, takenAt, url: toUrl(blob) };
    setCuts((prev) => (prev ?? EMPTY).map((old, i) => (i === slot ? cut : old)));
    try {
      await saveCut(festivalId, { slot, blob, takenAt });
    } catch {
      setNotice("이 브라우저에는 사진을 보관할 수 없어요. 화면을 닫기 전에 네컷을 완성해 주세요.");
    }
  };

  const onFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void addPhoto(() => loadPhoto(file));
  };

  const clearAll = async () => {
    setConfirmClear(false);
    try {
      await clearCuts(festivalId);
      setCuts(EMPTY);
      setNotice(null);
    } catch {
      setNotice("사진을 지우지 못했어요. 잠시 뒤 다시 해 주세요.");
    }
  };

  if (done && left === 0) {
    return <FourCutResult cuts={cuts as Cut[]} title={festival.name} fileName={`noldaga-4cut-${festivalId}.jpg`} onBack={() => setDone(false)} />;
  }

  return (
    <div className="mx-auto max-w-md space-y-4 px-4 py-3 pb-6">
      <OnsiteHeading
        festivalId={festivalId}
        title="축제 네컷"
        sub={left === 4 ? "도착부터 마무리까지, 하루를 한 장으로" : left ? `${left}컷만 더 찍으면 완성돼요` : "네 컷을 다 모았어요"}
      />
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

      <div className="grid grid-cols-2 gap-2.5">
        {SLOTS.map((name, slot) => {
          const cut = cuts[slot];
          return cut ? (
            <div key={name} className="relative h-44 overflow-hidden rounded-card bg-surface-muted">
              {/* eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL */}
              <img src={cut.url} alt={`${name} 사진`} className="h-full w-full object-cover" />
              <button
                type="button"
                onClick={() => startCapture(slot)}
                aria-label={`${name} 다시 찍기`}
                className="absolute inset-x-2 bottom-2 flex min-h-11 items-center justify-between rounded-control bg-surface px-3 text-sm font-extrabold text-ink"
              >
                <span>{name}</span>
                <span className="text-xs font-bold text-muted">다시 찍기</span>
              </button>
            </div>
          ) : (
            <button
              key={name}
              type="button"
              onClick={() => startCapture(slot)}
              className="flex h-44 flex-col items-center justify-center gap-2 rounded-card border-2 border-dashed border-line-strong bg-surface-muted text-base font-extrabold text-ink"
            >
              <Camera className="h-7 w-7 text-brand" aria-hidden="true" />
              {name} 찍기
            </button>
          );
        })}
      </div>

      {notice ? <p role="status" className="text-center text-sm font-bold text-ink">{notice}</p> : null}

      {left === 0 ? (
        <button type="button" onClick={() => setDone(true)} className="min-h-14 w-full rounded-chip bg-brand px-4 text-lg font-extrabold text-surface">
          네컷 완성하기
        </button>
      ) : (
        <button
          type="button"
          onClick={() => startCapture(nextSlot)}
          aria-label={`다음 컷: ${SLOTS[nextSlot]}`}
          className="flex min-h-14 w-full items-center justify-center gap-2 rounded-chip bg-ink px-4 text-lg font-extrabold text-surface"
        >
          <Camera className="h-5 w-5" aria-hidden="true" />
          {SLOTS[nextSlot]} 찍기
        </button>
      )}

      <p className="pr-16 text-xs font-medium leading-5 text-muted">
        순서는 상관없어요. 사진은 서버로 보내지 않고 이 기기에만 두며, 하루가 지나면 지워져요.
      </p>
      {left === 4 ? null : confirmClear ? (
        <div className="flex items-center gap-2 text-sm font-bold text-ink">
          <span>사진을 모두 지울까요?</span>
          <button type="button" onClick={() => void clearAll()} className="min-h-11 rounded-chip bg-ink px-4 text-surface">지우기</button>
          <button type="button" onClick={() => setConfirmClear(false)} className="min-h-11 rounded-chip border border-line-strong px-4">취소</button>
        </div>
      ) : (
        <button type="button" onClick={() => setConfirmClear(true)} className="min-h-11 text-sm font-bold text-muted underline">모두 지우기</button>
      )}

      {webcamOpen ? (
        <WebcamCapture
          onCapture={(frame) => {
            setWebcamOpen(false);
            void addPhoto(async () => frame);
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

function FourCutResult({ cuts, title, fileName, onBack }: { cuts: Cut[]; title: string; fileName: string; onBack: () => void }) {
  const [shape, setShape] = useState<CutShape>("strip");
  const [paper, setPaper] = useState<string>(PAPER_COLORS[0].hex);
  const [result, setResult] = useState<{ url: string; blob: Blob } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);

  // 모양이나 색이 바뀌면 다시 합성한다. 빠르게 바꾸면 마지막 것만 남긴다.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await document.fonts?.ready;
        const logo = await loadBrandLogo(paper);
        const photos = await Promise.all(cuts.map((cut) => createImageBitmap(cut.blob)));
        const date = formatStamp(Math.max(...cuts.map((cut) => cut.takenAt))).split(" ")[0];
        const canvas = composeCuts(photos, { paper, shape, title, date }, getComputedStyle(document.body).fontFamily, logo);
        photos.forEach((photo) => photo.close());
        const blob = await canvasToBlob(canvas);
        if (!cancelled) setResult({ url: URL.createObjectURL(blob), blob });
      } catch {
        if (!cancelled) setNotice("네컷을 만들지 못했어요. [다시 고르기]에서 사진을 바꿔 주세요.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [cuts, paper, shape, title]);

  useEffect(() => () => {
    if (result) URL.revokeObjectURL(result.url);
  }, [result]);

  const save = () => {
    if (!result) return;
    downloadBlob(result.blob, fileName);
    setNotice("기기에 저장했어요. 다운로드 폴더(휴대폰은 파일 앱)에서 볼 수 있어요.");
  };

  const share = async () => {
    if (!result) return;
    if ((await shareBlob(result.blob, fileName)) === "failed") setNotice("공유하지 못했어요. [저장]으로 기기에 남겨 주세요.");
  };

  return (
    <div className="mx-auto max-w-md space-y-4 px-4 py-3 pb-6">
      <div>
        <button type="button" onClick={onBack} className="-ml-1 inline-flex min-h-11 items-center text-xs font-bold text-muted hover:text-brand">‹ 다시 고르기</button>
        <h1 className="text-2xl font-black leading-tight tracking-tight text-ink">오늘의 네컷이 나왔어요</h1>
      </div>
      <div className="flex h-[43vh] min-h-[340px] items-center justify-center rounded-card-lg bg-surface-muted p-3">
        {result ? (
          // eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL
          <img src={result.url} alt={`${title} 네컷 사진`} className="max-h-full max-w-full shadow-card" />
        ) : (
          <span role="status" className="text-sm font-bold text-muted">네컷 만드는 중…</span>
        )}
      </div>
      <div className="flex items-center justify-between gap-3">
        <div role="group" aria-label="네컷 모양" className="grid grid-cols-2 gap-1 rounded-control bg-surface-muted p-[3px]">
          {SHAPES.map((s) => (
            <button
              key={s.shape}
              type="button"
              aria-pressed={shape === s.shape}
              onClick={() => setShape(s.shape)}
              className={`min-h-11 w-20 rounded-[10px] text-sm font-extrabold text-ink ${shape === s.shape ? "bg-surface shadow-card" : ""}`}
            >
              {s.label}
            </button>
          ))}
        </div>
        <div role="group" aria-label="종이 색" className="flex gap-2.5">
          {PAPER_COLORS.map((c) => (
            <button
              key={c.hex}
              type="button"
              aria-label={c.name}
              aria-pressed={paper === c.hex}
              onClick={() => setPaper(c.hex)}
              className={`h-11 w-11 rounded-full border-4 border-surface ring-2 ${paper === c.hex ? "ring-ink" : "ring-line-strong"}`}
              style={{ backgroundColor: c.hex }}
            />
          ))}
        </div>
      </div>
      <div className="flex gap-2.5">
        <button type="button" onClick={save} disabled={!result} className="min-h-12 flex-1 rounded-chip bg-brand px-4 text-lg font-extrabold text-surface disabled:opacity-50">저장</button>
        {shareable ? (
          <button type="button" onClick={() => void share()} disabled={!result} className="min-h-12 w-28 rounded-chip border border-line-strong text-base font-extrabold text-ink disabled:opacity-50">공유</button>
        ) : null}
      </div>
      {notice ? <p role="status" className="pr-16 text-sm font-bold text-ink">{notice}</p> : null}
    </div>
  );
}
