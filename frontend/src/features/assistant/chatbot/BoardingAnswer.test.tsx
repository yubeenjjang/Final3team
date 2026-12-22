import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiGet, ApiError } from "@/lib/api/client";
import { BoardingAnswer } from "./BoardingAnswer";
import { FirstBoardingComparison } from "@/features/routes/return/FirstBoardingComparison";

vi.mock("@/lib/api/client", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/client")>(), apiGet: vi.fn(),
}));
vi.mock("next/link", () => ({default: ({children,onClick}:React.ComponentProps<"a">) =>
  <a href="#boarding" onClick={e=>{e.preventDefault();onClick?.(e);}}>{children}</a>}));

const data = {automatic:null,rows:["c1","c2"].map((candidate_id,i)=>({
  candidate_id, number:i+1, minutes:30+i, transfers:i, extra_min:i,
})), options:[
  {label:"평일 8시00분", values:{c1:76.6,c2:61.8}, lowest:["c2"]},
  {label:"토요일 8시30분", values:{c1:43,c2:56}, lowest:["c1"]},
]};
afterEach(()=>{ cleanup(); sessionStorage.clear(); location.hash=""; vi.resetAllMocks(); });
function handoff(){
  sessionStorage.setItem("noldaga.return-route.r","mock");
  const view=render(<FirstBoardingComparison data={data} current="c2" requestId="r" order={["c2","c1"]}/>);
  fireEvent.change(screen.getByRole("combobox"),{target:{value:"평일 8시00분"}});
  fireEvent.click(screen.getByRole("link"));
  expect(sessionStorage.getItem("return.boarding")).not.toContain("mock");
  view.unmount();
  location.hash="#boarding";
  render(<BoardingAnswer/>);
}
it("keeps sorted identity and switches weekday without another request",async()=>{
  vi.mocked(apiGet).mockResolvedValue({route_request_id:"r",subway_onboard_reference:{comparison:data}});
  handoff();
  const selected=await screen.findByText(/1번 경로.*선택 중/);
  expect(selected.closest("li")).toHaveTextContent("61.8% · 비교 중 최저");
  fireEvent.change(screen.getByRole("combobox"),{target:{value:"토요일 8시30분"}});
  expect(selected.closest("li")).toHaveTextContent("56%");
  expect(screen.getByText(/43%/)).toHaveTextContent("비교 중 최저");
  expect(apiGet).toHaveBeenCalledTimes(1);
  expect(apiGet).toHaveBeenCalledWith("/routes/return/r",expect.objectContaining({
    headers:{"X-Route-Access-Token":"mock"},query:{candidate_id:"c2",subway_only:"true"}}));
});
it("rejects expired selections without displaying cached values",async()=>{
  vi.mocked(apiGet).mockRejectedValue(Object.assign(Object.create(ApiError.prototype),{status:410}));
  handoff();
  expect(await screen.findByRole("status")).toHaveTextContent("만료");
  expect(screen.queryByText(/61.8%/)).toBeNull();
  expect(apiGet).toHaveBeenCalledTimes(1);
});
it("rejects a different request",async()=>{
  vi.mocked(apiGet).mockResolvedValue({route_request_id:"other",subway_onboard_reference:{comparison:data}});
  handoff();
  expect(await screen.findByText(/같은 경로와 시간대/)).toBeTruthy();
  expect(screen.queryByText(/61.8%/)).toBeNull();
});
