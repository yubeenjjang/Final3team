export function FestivalImageCredit({ credit }: { credit?: string | null }) {
  if (!credit?.trim()) return null;
  return <p className="break-words px-2.5 py-1 text-[11px] leading-relaxed text-muted">사진 출처: {credit.trim()}</p>;
}
