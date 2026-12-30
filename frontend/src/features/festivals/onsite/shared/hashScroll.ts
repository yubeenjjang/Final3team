const STOP_EVENTS = ["pointerdown", "wheel", "touchstart", "keydown"] as const;
const FOLLOW_MS = 4000;

/**
 * 주소의 #칸으로 화면을 옮긴다. 내용이 늦게 그려지는 화면에서는 브라우저가 칸을 못 찾기 때문에 직접 옮긴다.
 * 위쪽 내용이 뒤늦게 늘어나면 다시 맞추고, 사용자가 화면을 만지면 바로 멈춘다. 돌려주는 함수는 정리용이다.
 */
export function scrollToHash(hash: string): () => void {
  const target = hash.length > 1 ? document.getElementById(hash.slice(1)) : null;
  if (!target) return () => undefined;
  const move = () => target.scrollIntoView?.({ block: "start" });
  move();
  if (typeof ResizeObserver === "undefined") return () => undefined;

  const observer = new ResizeObserver(move);
  observer.observe(document.body);
  const stop = () => {
    observer.disconnect();
    window.clearTimeout(timer);
    STOP_EVENTS.forEach((name) => window.removeEventListener(name, stop));
  };
  const timer = window.setTimeout(stop, FOLLOW_MS);
  STOP_EVENTS.forEach((name) => window.addEventListener(name, stop, { passive: true }));
  return stop;
}
