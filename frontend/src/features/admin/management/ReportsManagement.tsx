"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api/client";
import {
  ManagementScreen, Pagination, ResourceView, SubmitForm, displayTime,
  inputClass, panelClass, secondaryButton, useAdminResource,
} from "./ManagementControls";

const statuses = { received: "접수", reviewing: "검토 중", actioned: "조치 완료", dismissed: "기각" };
const reasons: Record<string, string> = {
  spam: "스팸", abuse: "욕설·비방", harassment: "괴롭힘", fraud: "사기", privacy: "개인정보", other: "기타",
};
const targets = {
  companion_post: { title: "동행 모집글", action: "hide_post", label: "모집글 숨기기" },
  chat_message: { title: "채팅 메시지", action: "hide_message", label: "메시지 숨기기" },
  chat_room: { title: "채팅방", action: "close_room", label: "채팅방 닫기" },
  user: { title: "회원", action: "block_user", label: "계정 정지" },
};

type Report = {
  report_id: string; target_type: keyof typeof targets; target_id: string;
  reason: string; status: keyof typeof statuses; created_at: string;
};
type ReportDetail = {
  report: Report; room: { room_id: string; name: string | null } | null;
  message: { body: string | null } | null; access_id: number | null;
};

export function ReportsManagement() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const list = useAdminResource<{ items: Report[] }>("/admin/reports", { status: status || undefined, page });
  const detail = useAdminResource<ReportDetail>(selected ? "/admin/reports" : null, { report_id: selected });

  return (
    <ManagementScreen title="신고 관리">
      {notice && <p role="status" className="text-sm font-semibold text-emerald-700">{notice}</p>}
      <section className={panelClass}>
        <label className="flex flex-wrap items-center gap-2 text-sm font-semibold">
          처리 상태
          <select className={inputClass} value={status} onChange={event => {
            setStatus(event.target.value);
            setPage(1);
            setSelected(null);
          }}>
            <option value="">전체</option>
            {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <ResourceView {...list}>{({ items }) => (
          <>
            {items.length === 0 && <p className="text-sm text-slate-600">조회된 신고가 없습니다.</p>}
            <ul className="divide-y divide-slate-100">
              {items.map(report => (
                <li key={report.report_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div>
                    <p className="font-semibold">{targets[report.target_type].title} · {reasons[report.reason]}</p>
                    <p className="text-sm text-slate-600">{statuses[report.status]} · {displayTime(report.created_at)} · {report.report_id}</p>
                  </div>
                  <button type="button" className={secondaryButton} aria-pressed={selected === report.report_id} onClick={() => {
                    setSelected(report.report_id);
                    setNotice("");
                  }}>상세 보기</button>
                </li>
              ))}
            </ul>
            <Pagination page={page} hasNext={items.length === 20} onChange={next => { setPage(next); setSelected(null); }} />
          </>
        )}</ResourceView>
      </section>
      {selected && <section className={panelClass} aria-label="신고 상세">
        <ResourceView {...detail}>{({ report, room, message, access_id }) => {
          const target = targets[report.target_type];
          return (
            <>
              <h2 className="text-lg font-bold">신고 상세</h2>
              <p className="break-all text-sm">{target.title} · {report.target_id} · {reasons[report.reason]}</p>
              {room && <p className="text-sm">채팅방 {room.name ?? room.room_id}</p>}
              {message && <blockquote className="whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm">{message.body ?? "표시할 메시지 내용이 없습니다."}</blockquote>}
              {access_id !== null && <p className="text-xs text-slate-600">열람 기록 {access_id}</p>}
              {report.status === "received" || report.status === "reviewing" ? (
                <SubmitForm key={report.report_id} label="신고 처리" perform={async fields => {
                  const result = await apiPost<{ status: "actioned" | "dismissed" }>("/admin/reports", {
                    report_id: report.report_id, action: fields.get("action"), note: String(fields.get("note")).trim(),
                  });
                  setNotice(`${report.report_id} 신고를 ${statuses[result.status]} 처리했습니다.`);
                  setSelected(null);
                  list.reload();
                }}>
                  <label className="block text-sm font-semibold">조치
                    <select className={`ml-2 ${inputClass}`} name="action" defaultValue="" required>
                      <option value="" disabled>선택</option>
                      <option value={target.action}>{target.label}</option>
                      <option value="dismiss">기각</option>
                    </select>
                  </label>
                  <label className="grid gap-1 text-sm font-semibold">처리 사유
                    <textarea name="note" className={inputClass} required maxLength={500} />
                  </label>
                </SubmitForm>
              ) : <p className="text-sm font-semibold">{statuses[report.status]}</p>}
            </>
          );
        }}</ResourceView>
      </section>}
    </ManagementScreen>
  );
}
