"use client";

import { Camera, Images } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ApiError } from "@/lib/api/client";

import { OnsiteGate, OnsiteHeading, type OnsiteContext } from "../OnsiteGate";
import { getBingo, getMyBingo } from "../bingo/api";
import { returnRouteHref } from "../bingo/bingoLines";
import { brandLogoSrc } from "../shared/brandLogo";
import { canShareFiles, canvasToBlob, downloadBlob, fontsReady, shareBlob } from "../shared/canvasExport";
import { composeCuts, formatStamp, loadFrameArt, loadPhoto, shrinkPhoto } from "./composeCuts";
import { clearCuts, loadCuts, saveCut } from "./cutStore";
import { FRAME, FRAME_THEMES, themeForFestival, type FrameTheme, type FrameThemeId } from "./frameThemes";
import { WebcamCapture, detectCaptureMode } from "./WebcamCapture";

const SLOTS = ["도착", "먹거리", "공연", "마무리"] as const;
interface Cut {
  blob: Blob;
  url: string;
  takenAt: number;
}

type Cuts = (Cut | null)[];
const EMPTY: Cuts = [null, null, null, null];

const day = (ms: number) => formatStamp(ms).split(" ")[0];

/** 빙고 9칸을 채운 사람에게만 열리는 숨은 네컷 */
export function FourCutView({ festivalId, boardId }: { festivalId: string; boardId?: string }) {
  return (
    <OnsiteGate festivalId={festivalId} title="축제 네컷">
      {(context) => (
        <BingoLock festivalId={festivalId} boardId={boardId}>
          <FourCut festivalId={festivalId} {...context} />
        </BingoLock>
      )}
    </OnsiteGate>
  );
}

type Lock = "loading" | "login" | "locked" | "error" | "open";

/** 빙고판에서 오면 그 판을, 주소로 바로 오면 이 축제의 내 판(A91)을 확인한다. */
function BingoLock({ festivalId, boardId, children }: { festivalId: string; boardId?: string; children: ReactNode }) {
  const [lock, setLock] = useState<Lock>("loading");

  useEffect(() => {
    const controller = new AbortController();
    const boards = boardId
      ? getBingo(boardId, controller.signal).then((board) => [board])
      : getMyBingo(festivalId, controller.signal).then((mine) => mine.boards);
    boards
      .then((list) => setLock(list.some((board) => board.festival_id === festivalId && board.done >= 9) ? "open" : "locked"))
      .catch((error) => {
        if (!controller.signal.aborted) setLock(error instanceof ApiError && error.status === 401 ? "login" : "error");
      });
    return () => controller.abort();
  }, [festivalId, boardId]);

  if (lock === "open") return children;
  if (lock === "loading") return <Skeleton />;
  const base = `/festivals/${encodeURIComponent(festivalId)}`;
  const [message, href, label] =
    lock === "login" ? ["로그인하면 축제 빙고를 하고 숨은 네컷을 열 수 있어요.", `/auth/login?next=${encodeURIComponent(`${base}/bingo`)}`, "로그인"]
    : lock === "locked" ? ["빙고 9칸을 다 채우면 열려요.", `${base}/bingo`, "빙고 하러 가기"]
    : ["빙고 기록을 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.", `${base}/live`, "현장 모드로"];
  return (
    <div className="mx-4 mt-10 max-w-md space-y-4 sm:mx-auto rounded-card-lg border border-line-light bg-surface p-6 text-center">
      <p className="break-keep text-base font-extrabold">{message}</p>
      <Link href={href} className="inline-flex min-h-12 items-center rounded-chip bg-brand px-6 text-sm font-extrabold text-surface">{label}</Link>
    </div>
  );
}

function Skeleton() {
  return <div role="status" aria-label="불러오는 중" className="mx-auto mt-10 h-40 max-w-md animate-pulse rounded-card-lg bg-surface-muted" />;
}

/** 네 칸을 채워 축제 이름이 들어간 프레임 한 장으로 만든다. 사진은 이 기기에만 있고 서버로 보내지 않는다. */
function FourCut({ festivalId, festival, serverNow }: OnsiteContext & { festivalId: string }) {
  const [cuts, setCuts] = useState<Cuts | null>(null);
  const [themeId, setThemeId] = useState<FrameThemeId>(() => themeForFestival(festival.name, serverNow()));
  /** 다시 찍거나 먼저 찍으려고 고른 칸. 없으면 비어 있는 첫 칸 */
  const [picked, setPicked] = useState<number | null>(null);
  const [today] = useState(() => day(serverNow()));
  const [done, setDone] = useState(false);
  const [webcamOpen, setWebcamOpen] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const albumRef = useRef<HTMLInputElement>(null);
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

  if (!cuts) return <Skeleton />;

  const left = cuts.filter((cut) => !cut).length;
  const target = picked ?? cuts.indexOf(null);
  const theme = FRAME_THEMES.find((t) => t.id === themeId) ?? FRAME_THEMES[0];

  const startCapture = (slot: number) => {
    slotRef.current = slot;
    setNotice(null);
    setConfirmClear(false);
    if (detectCaptureMode() === "webcam") setWebcamOpen(true);
    else inputRef.current?.click();
  };

  const startAlbum = (slot: number) => {
    slotRef.current = slot;
    setNotice(null);
    setConfirmClear(false);
    albumRef.current?.click();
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
    setPicked(null);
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
    return <FourCutResult cuts={cuts as Cut[]} theme={theme} title={festival.name} festivalId={festivalId} onBack={() => setDone(false)} />;
  }

  return (
    <div className="mx-auto max-w-md space-y-4 px-4 py-3 pb-6">
      <OnsiteHeading
        festivalId={festivalId}
        title="숨은 네컷"
        sub={left === 4 ? "네 칸에 오늘 하루를 담아요" : left ? `${left}컷만 더 찍으면 완성돼요` : "네 컷을 다 모았어요"}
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
      {/* capture가 없으면 앨범이 열린다. 빙고를 하며 찍어 둔 사진을 넣을 때 쓴다. */}
      <input ref={albumRef} type="file" accept="image/*" data-testid="album-input" className="hidden" aria-hidden="true" tabIndex={-1} onChange={onFile} />

      <FramePreview theme={theme} title={festival.name} date={today}>
        {SLOTS.map((name, slot) => {
          const cut = cuts[slot];
          return (
            <button
              key={name}
              type="button"
              aria-pressed={slot === target}
              aria-label={cut ? `${name} 바꾸기` : `${name} 칸 고르기`}
              onClick={() => setPicked(picked === slot ? null : slot)}
              style={cellStyle(slot)}
              className={`absolute flex flex-col items-center justify-center gap-1.5 overflow-hidden bg-surface pb-[8%] text-sm font-extrabold text-ink ${cut ? "!pb-0" : ""}`}
            >
              {cut ? (
                // eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL
                <img src={cut.url} alt={`${name} 사진`} className="h-full w-full object-cover" />
              ) : (
                <>
                  <Camera className="h-7 w-7 text-brand" aria-hidden="true" />
                  {name}
                </>
              )}
              {slot === target ? <span aria-hidden="true" className="absolute inset-0 border-4 border-brand" /> : null}
            </button>
          );
        })}
      </FramePreview>

      <div role="group" aria-label="프레임 고르기" className="grid grid-cols-4 gap-2">
        {FRAME_THEMES.map((t) => (
          <button
            key={t.id}
            type="button"
            aria-pressed={t.id === themeId}
            onClick={() => setThemeId(t.id)}
            className={`flex min-h-12 items-center justify-center gap-1.5 whitespace-nowrap rounded-control border-2 text-xs font-extrabold text-ink ${t.id === themeId ? "border-ink" : "border-line-light"}`}
          >
            <span aria-hidden="true" className="h-3 w-3 shrink-0 rounded-full" style={{ backgroundColor: t.swatch }} />
            {t.name}
          </button>
        ))}
      </div>

      {notice ? <p role="status" className="text-center text-sm font-bold text-ink">{notice}</p> : null}

      {target >= 0 ? (
        // 오른쪽은 떠 있는 챗봇 버튼 자리로 비운다.
        <div className="flex gap-2.5 pr-[72px]">
          <button
            type="button"
            onClick={() => startCapture(target)}
            className="flex min-h-14 flex-1 items-center justify-center gap-2 rounded-chip bg-ink px-4 text-lg font-extrabold text-surface"
          >
            <Camera className="h-5 w-5" aria-hidden="true" />
            {SLOTS[target]} {cuts[target] ? "다시 찍기" : "찍기"}
          </button>
          <button
            type="button"
            onClick={() => startAlbum(target)}
            aria-label={`${SLOTS[target]} 앨범에서 고르기`}
            className="flex min-h-14 w-24 shrink-0 items-center justify-center gap-2 rounded-chip border border-line-strong text-base font-extrabold text-ink"
          >
            <Images className="h-5 w-5" aria-hidden="true" />
            앨범
          </button>
        </div>
      ) : null}
      {left === 0 ? (
        <button type="button" onClick={() => setDone(true)} className="min-h-14 w-[calc(100%-72px)] rounded-chip bg-brand px-4 text-lg font-extrabold text-surface">
          네컷 완성하기
        </button>
      ) : null}

      <p className="pr-16 text-xs font-medium leading-5 text-muted">
        칸을 누르면 그 칸부터 찍거나 바꿀 수 있어요. 사진은 서버로 보내지 않고 이 기기에만 두며, 하루가 지나면 지워져요.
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

const percent = (value: number, total: number) => `${(value / total) * 100}%`;
const cellStyle = (slot: number) => {
  const { x, y, w, h } = FRAME.cells[slot];
  return {
    left: percent(x, FRAME.width), top: percent(y, FRAME.height), width: percent(w, FRAME.width), height: percent(h, FRAME.height),
  };
};

/** 저장 이미지와 같은 모양의 화면 프레임. 글자 크기도 프레임 너비를 따라간다(cqw). */
function FramePreview({ theme, title, date, children }: { theme: FrameTheme; title: string; date: string; children: ReactNode }) {
  const layer = "pointer-events-none absolute inset-0 h-full w-full";
  const text = (box: { top: number; size: number }) => ({
    left: percent(FRAME.pad, FRAME.width), right: percent(FRAME.pad, FRAME.width), top: percent(box.top, FRAME.height),
    fontSize: `${(box.size / FRAME.width) * 100}cqw`, color: theme.ink,
  });
  return (
    <div
      className="relative mx-auto overflow-hidden shadow-card"
      // 찍기 버튼이 하단 메뉴에 가리지 않게 화면 높이에 맞춰 줄인다.
      style={{ width: "clamp(220px, calc((100dvh - 448px) * 2 / 3), 320px)", aspectRatio: `${FRAME.width} / ${FRAME.height}`, containerType: "inline-size", backgroundColor: theme.swatch }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- 직접 그린 SVG */}
      <img src={theme.back} alt="" className={layer} />
      {children}
      {/* eslint-disable-next-line @next/next/no-img-element -- 직접 그린 SVG */}
      <img src={theme.front} alt="" className={layer} />
      <p className="pointer-events-none absolute truncate font-black leading-tight" style={text(FRAME.title)}>{title}</p>
      <p className="pointer-events-none absolute font-extrabold leading-tight" style={text(FRAME.date)}>{date}</p>
      {/* eslint-disable-next-line @next/next/no-img-element -- 앱 로고 */}
      <img
        src={brandLogoSrc(theme.footer)}
        alt=""
        className="pointer-events-none absolute w-auto"
        style={{
          right: percent(FRAME.pad, FRAME.width), top: percent(FRAME.logo.centerY - FRAME.logo.height / 2, FRAME.height),
          height: percent(FRAME.logo.height, FRAME.height),
        }}
      />
    </div>
  );
}

function FourCutResult({ festivalId, cuts, theme, title, onBack }: {
  festivalId: string; cuts: Cut[]; theme: FrameTheme; title: string; onBack: () => void;
}) {
  const fileName = `noldaga-4cut-${festivalId}.jpg`;
  const [result, setResult] = useState<{ url: string; blob: Blob } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [shareable] = useState(canShareFiles);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await fontsReady();
        const art = await loadFrameArt(theme);
        const photos = await Promise.all(cuts.map((cut) => createImageBitmap(cut.blob)));
        const date = day(Math.max(...cuts.map((cut) => cut.takenAt)));
        const canvas = composeCuts(photos, { theme, title, date }, getComputedStyle(document.body).fontFamily, art);
        photos.forEach((photo) => photo.close());
        const blob = await canvasToBlob(canvas);
        if (!cancelled) setResult({ url: URL.createObjectURL(blob), blob });
      } catch {
        if (!cancelled) setNotice("네컷을 만들지 못했어요. [다시 고르기]로 돌아가 다시 해 주세요.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [cuts, theme, title]);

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
      <div className="flex h-[56vh] min-h-[380px] items-center justify-center rounded-card-lg bg-surface-muted p-3">
        {result ? (
          // eslint-disable-next-line @next/next/no-img-element -- 기기 안에서 만든 blob URL
          <img src={result.url} alt={`${title} 네컷 사진`} className="max-h-full max-w-full shadow-card" />
        ) : (
          <span role="status" className="text-sm font-bold text-muted">네컷 만드는 중…</span>
        )}
      </div>
      <div className="flex gap-2.5">
        <button type="button" onClick={save} disabled={!result} className="min-h-12 flex-1 rounded-chip bg-brand px-4 text-lg font-extrabold text-surface disabled:opacity-50">저장</button>
        {shareable ? (
          <button type="button" onClick={() => void share()} disabled={!result} className="min-h-12 w-28 rounded-chip border border-line-strong text-base font-extrabold text-ink disabled:opacity-50">공유</button>
        ) : null}
      </div>
      {notice ? <p role="status" className="pr-16 text-sm font-bold text-ink">{notice}</p> : null}
      <Link href={returnRouteHref(festivalId)} className="flex min-h-11 items-center justify-center text-sm font-extrabold text-ink underline">
        귀가 경로 보기
      </Link>
    </div>
  );
}
