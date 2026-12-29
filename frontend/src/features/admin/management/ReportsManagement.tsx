"use client";

import { useState } from "react";
import { REPORT_REASONS, type ReportReason } from "@/features/community/reports/reasons";
import { apiPost } from "@/lib/api/client";
import styles from "./InlineDetails.module.css";
import {
  ManagementScreen, Pagination, ResourceView, SubmitForm, displayTime,
  inputClass, panelClass, secondaryButton, useAdminResource,
} from "./ManagementControls";

const statuses = { received: "접수", reviewing: "검토 중", actioned: "조치 완료", dismissed: "기각" };
const postStatuses = { open: "모집 중", full: "모집 마감", ended: "모집 종료", cancelled: "모집 취소" };
const targets = {
  companion_post: { title: "동행 모집글", action: "hide_post", label: "모집글 숨기기" },
  chat_message: { title: "채팅 메시지", action: "hide_message", label: "메시지 숨기기" },
  chat_room: { title: "채팅방", action: "close_room", label: "채팅방 닫기" },
  user: { title: "회원", action: "block_user", label: "계정 정지" },
};

type Report = {
  report_id: string; target_type: keyof typeof targets; target_id: string;
  reason: ReportReason; status: keyof typeof statuses; created_at: string;
};
type ReportDetail = {
  report: Report; room: { room_id: string; name: string | null } | null;
  message: { body: string | null } | null; access_id: number | null;
  companion_post?: {
    post_id: string; festival_name: string | null; author_name: string | null;
    memo: string | null; meet_at: string; status: keyof typeof postStatuses; hidden: boolean;
  } | null;
  moderation?: {
    action: string | null; note: string | null; handled_by: string | null;
    handler_name: string | null; handled_at: string | null;
  } | null;
};

export function ReportsManagement({ initialReportId = null }: { initialReportId?: string | null }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [selected, setSelected] = useState<string | null>(initialReportId);
  const [notice, setNotice] = useState("");
  const list = useAdminResource<{ items: Report[] }>("/admin/reports", { status: status || undefined, page });
  const detail = useAdminResource<ReportDetail>(selected ? "/admin/reports" : null, { report_id: selected });

  const expanded = selected && <div key={selected} className={styles.expand}><div>
    <section id="report-details" className={panelClass} aria-label="신고 상세">
        <ResourceView {...detail}>{({ report, room, message, access_id, companion_post: post, moderation }) => {
          const target = targets[report.target_type];
          return (
            <>
              <h2 className="text-lg font-bold">신고 상세</h2>
              <p className="break-all text-sm">{target.title} · {report.target_id} · {REPORT_REASONS[report.reason]}</p>
              {report.target_type === "companion_post" && <section aria-label="신고된 모집글" className="space-y-3 rounded-lg bg-slate-50 p-4 text-sm">
                <h3 className="font-bold">신고된 모집글</h3>
                {post ? <>
                  <dl className="grid gap-2 sm:grid-cols-2">
                    <div><dt className="font-semibold">축제</dt><dd>{post.festival_name ?? "확인할 수 없음"}</dd></div>
                    <div><dt className="font-semibold">작성자</dt><dd>{post.author_name ?? "확인할 수 없음"}</dd></div>
                    <div><dt className="font-semibold">모임 시각</dt><dd>{displayTime(post.meet_at)}</dd></div>
                    <div><dt className="font-semibold">모집 상태</dt><dd>{postStatuses[post.status]}{post.hidden ? " · 숨김 처리됨" : ""}</dd></div>
                  </dl>
                  <h4 className="font-semibold">모집글 내용</h4>
                  <blockquote className="whitespace-pre-wrap break-words">{post.memo?.trim() ? post.memo : "작성된 내용이 없거나 보관 기간이 지나 내용을 확인할 수 없어요."}</blockquote>
                  <p className="text-xs text-slate-600">신고 당시의 별도 저장본이 아닌 현재 저장된 내용입니다. 신고 후 수정된 내용이 표시될 수 있어요.</p>
                </> : <p>모집글이 삭제되었거나 조회할 수 없어 내용을 표시하지 못했어요.</p>}
              </section>}
              {room && <p className="text-sm">채팅방 {room.name ?? room.room_id}</p>}
              {message && <blockquote className="whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm">{message.body ?? "표시할 메시지 내용이 없습니다."}</blockquote>}
              {access_id !== null && <p className="text-xs text-slate-600">열람 기록 {access_id}</p>}
              {report.status === "received" || report.status === "reviewing" ? (
                <SubmitForm key={report.report_id} label="신고 처리" perform={async fields => {
                  const result = await apiPost<{ status: "actioned" | "dismissed" }>("/admin/reports", {
                    report_id: report.report_id, action: fields.get("action"), note: String(fields.get("note")).trim(),
                  });
                  setNotice(`${report.report_id} 신고를 ${statuses[result.status]} 처리했습니다.`);
                  detail.reload();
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
              ) : <dl className="grid gap-3 rounded-lg bg-slate-50 p-4 text-sm sm:grid-cols-2">
                <div><dt className="font-semibold">처리 결과</dt><dd>{statuses[report.status]}</dd></div>
                <div><dt className="font-semibold">실제 조치</dt><dd>{moderation?.action === "dismiss" ? "기각"
                  : moderation?.action === target.action ? target.label : moderation?.action ?? "기록 없음"}</dd></div>
                <div><dt className="font-semibold">처리자</dt><dd className="break-all">{moderation?.handler_name ?? moderation?.handled_by ?? "기록 없음"}</dd></div>
                <div><dt className="font-semibold">처리 시각</dt><dd>{moderation?.handled_at ? displayTime(moderation.handled_at) : "기록 없음"}</dd></div>
                <div className="sm:col-span-2"><dt className="font-semibold">처리 사유</dt>
                  <dd className="whitespace-pre-wrap break-words">{moderation?.note ?? "기록 없음"}</dd>
                </div>
              </dl>}
            </>
          );
        }}</ResourceView>
    </section>
  </div></div>;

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
            {selected && !items.some(report => report.report_id === selected) && expanded}
            {items.length === 0 && <p className="text-sm text-slate-600">조회된 신고가 없습니다.</p>}
            <ul className="divide-y divide-slate-100">
              {items.map(report => (
                <li key={report.report_id} className="space-y-3 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="font-semibold">{targets[report.target_type].title} · {REPORT_REASONS[report.reason]}</p>
                      <p className="text-sm text-slate-600">{statuses[report.status]} · {displayTime(report.created_at)} · {report.report_id}</p>
                    </div>
                    <button type="button" className={secondaryButton} aria-expanded={selected === report.report_id}
                      aria-controls={selected === report.report_id ? "report-details" : undefined} onClick={() => {
                        setSelected(selected === report.report_id ? null : report.report_id);
                        setNotice("");
                      }}>{selected === report.report_id ? "상세 닫기" : "상세 보기"}</button>
                  </div>
                  {selected === report.report_id && expanded}
                </li>
              ))}
            </ul>
            <Pagination page={page} hasNext={items.length === 20} onChange={next => { setPage(next); setSelected(null); }} />
          </>
        )}</ResourceView>
      </section>

    </ManagementScreen>
  );
}
