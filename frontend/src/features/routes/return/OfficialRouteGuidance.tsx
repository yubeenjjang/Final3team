export function OfficialRouteGuidance() {
  return <section aria-label="공식 교통 안내" className="space-y-2 text-sm text-muted">
    <p>경로를 확인하지 못했어요. 출발 전 이용할 교통수단의 운행 시간·막차·교통통제는 공식 안내에서 직접 확인해 주세요.</p>
    <ul className="flex flex-wrap gap-x-4 gap-y-2 text-xs font-semibold text-brand">
      <li><a href="https://tago.go.kr/v5/main.jsp" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">전국 대중교통 안내 · TAGO (새 창)</a></li>
      <li><a href="https://www.its.go.kr/" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">전국 도로 교통정보 · 국가교통정보센터 (새 창)</a></li>
    </ul>
  </section>;
}
