/**
 * 화면에서 만든 그림(카드·사진)을 파일로 만들어 기기에 저장하거나 공유한다.
 * 서버로는 아무것도 보내지 않는다.
 */
export function canvasToBlob(canvas: HTMLCanvasElement, type = "image/jpeg", quality = 0.9): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("이미지를 만들지 못했어요."))), type, quality);
  });
}

/** 글꼴을 기다리되, 축제장처럼 통신이 느려 끝나지 않으면 있는 글꼴로 그린다. */
export async function fontsReady(limitMs = 1500): Promise<void> {
  await Promise.race([document.fonts?.ready, new Promise((resolve) => setTimeout(resolve, limitMs))]);
}

/** 항상 기기에 파일로 내려받는다(공유 창을 띄우지 않는다). */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** 파일 공유를 지원하는 기기인지(휴대폰 공유 창에서 "이미지 저장"으로 사진 앱에 넣을 수 있다). */
export function canShareFiles(): boolean {
  if (typeof navigator === "undefined" || !navigator.canShare) return false;
  try {
    return navigator.canShare({ files: [new File([""], "check.jpg", { type: "image/jpeg" })] });
  } catch {
    return false;
  }
}

export type ShareResult = "shared" | "cancelled" | "failed";

/** 공유 창을 연다. 닫으면 cancelled. */
export async function shareBlob(blob: Blob, filename: string): Promise<ShareResult> {
  try {
    await navigator.share({ files: [new File([blob], filename, { type: blob.type })] });
    return "shared";
  } catch (error) {
    return error instanceof DOMException && error.name === "AbortError" ? "cancelled" : "failed";
  }
}

/** 배경색 위 글자를 검정/흰색 중 잘 보이는 쪽으로 고른다. */
export function readableTextColor(hex: string): "#12101F" | "#FFFFFF" {
  const value = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(value.slice(i, i + 2), 16) / 255);
  const linear = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
  return luminance > 0.35 ? "#12101F" : "#FFFFFF";
}
