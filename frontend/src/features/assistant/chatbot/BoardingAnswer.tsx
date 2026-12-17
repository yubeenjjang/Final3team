import { useEffect, useState } from "react";
import { getBoardingReference, type BoardingComparison } from "@/features/routes/return/api";
import { FirstBoardingComparison } from "@/features/routes/return/FirstBoardingComparison";
import { ApiError } from "@/lib/api/client";

export function BoardingAnswer() {
  const [answer, setAnswer] = useState<{data: BoardingComparison; current:string; initial:string; order:string[]}>();
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (location.hash !== "#boarding") return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setMessage("선택한 경로를 확인하고 있어요.");
      try {
        const raw = sessionStorage.getItem("return.boarding");
        sessionStorage.removeItem("return.boarding");
        const {id,current,label,order,at} = JSON.parse(raw ?? "{}");
        const token = sessionStorage.getItem(`noldaga.return-route.${id}`);
        if (!token || !Number.isFinite(at) || Date.now()-at > 60000 || at > Date.now() ||
            !Array.isArray(order) || !order.includes(current) || new Set(order).size !== order.length) {
          setMessage("선택 정보가 만료됐어요. 귀갓길에서 경로를 다시 선택해 주세요.");
          return;
        }
        const result = await getBoardingReference({id,token},current,controller.signal);
        if (controller.signal.aborted) return;
        const data = result.subway_onboard_reference?.comparison;
        if (result.route_request_id !== id || !data?.options.some(o => o.label === label) ||
            order.length !== data.rows.length || !data.rows.every(r => order.includes(r.candidate_id))) {
          setMessage("같은 경로와 시간대를 확인할 수 없어요. 경로를 다시 선택해 주세요.");
          return;
        }
        setAnswer({data,current,initial:label,order});
      } catch (e) {
        if (!controller.signal.aborted) setMessage(e instanceof ApiError && e.status === 410
          ? "조회 기간이 만료됐어요. 귀갓길을 다시 검색해 주세요." : "비교 정보를 확인할 수 없어요. 경로를 다시 선택해 주세요.");
      }
    }, 0);
    return () => {clearTimeout(timer); controller.abort();};
  }, []);
  if (!answer) return message ? <p role="status">{message}</p> : null;
  return <aside aria-label="귀갓길 비교 답변" className="min-w-0 break-words">
    서울교통공사 2026년 3분기 · 30분 단위 과거 평균 · 실시간 정보가 아닙니다.
    <FirstBoardingComparison {...answer}/>
  </aside>;
}
