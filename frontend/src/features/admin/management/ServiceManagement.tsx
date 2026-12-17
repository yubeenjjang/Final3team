"use client";

import Link from "next/link";
import { apiPatch } from "@/lib/api/client";
import styles from "./InlineDetails.module.css";
import { Fragment, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  ManagementScreen, Pagination, ResourceView, SubmitForm, displayTime, inputClass, panelClass,
  secondaryButton, useAdminResource,
} from "./ManagementControls";

type Page<T> = { items: T[]; page: number; has_next: boolean };
type Member = {
  user_id: string; display_name: string | null; role: string; status: string;
  created_at: string; last_login_at: string | null;
};
type Companion = {
  post_id: string; festival_name: string; festival_id: string; author_name: string | null; author_id: string;
  status: string; meet_at: string; approved_count: number; capacity: number;
  memo: string | null; hidden_at: string | null; created_at: string;
};
type Activity = {
  record_id: string; kind: string; actor_id: string | null; target: string; action: string;
  reason: string | null; occurred_at: string;
};
const memberStatuses: Record<string, string> = { active: "활성", disabled: "정지", deleted: "탈퇴" };
const memberRoles: Record<string, string> = { user: "회원", operator: "운영자", admin: "관리자" };
const companionStatuses: Record<string, string> = { open: "모집 중", full: "정원 마감", ended: "종료", cancelled: "취소" };
const activityKinds: Record<string, string> = {
  member: "회원 변경", festival: "축제 변경", report: "신고 처리", chat_access: "채팅 열람", rag_document: "RAG 문서", notice: "운영 공지",
};
const activityLabels: Record<string, string> = {
  role_changed: "역할 변경", status_changed: "계정 상태 변경", dismiss: "기각", hide_message: "메시지 숨김", hide_post: "모집글 숨김", close_room: "채팅방 닫기",
  block_user: "계정 정지", read_chat: "신고 관련 채팅 열람", approve: "승인", reject: "반려",
  supersede: "개정본으로 대체", create: "등록", update: "수정", title: "축제명 변경",
  review_status: "공개 상태 변경", published_at: "공개 시각 변경",
};

function StatusFilter({ name = "status", title, values }: { name?: string; title: string; values: Record<string, string> }) {
  return (
    <label className="grid gap-1 text-sm font-semibold">{title}
      <select name={name} className={inputClass}>
        <option value="">전체</option>
        {Object.entries(values).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
  );
}

function ManagementList<T>({
  title, path, empty, filters, columns, row, getKey, expandedRow,
}: {
  title: string; path: string; empty: string; filters: ReactNode; columns: string[];
  row: (item: T) => ReactNode; getKey: (item: T) => string; expandedRow?: (item: T) => ReactNode;
}) {
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState<Record<string, string>>({});
  const resource = useAdminResource<Page<T>>(path, { ...query, page });

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const next: Record<string, string> = {};
    for (const [key, raw] of values) {
      const value = String(raw).trim();
      if (value) next[key] = value;
    }
    setPage(1);
    setQuery(next);
  }

  return (
    <ManagementScreen title={title}>
      <section className={panelClass}>
        <form className="flex flex-wrap items-end gap-3" onSubmit={search}>
          {filters}
          <button type="submit" className={secondaryButton}>조회</button>
        </form>
        <ResourceView {...resource}>{data => (
          <>
            {data.items.length === 0 ? <p className="text-sm text-slate-600">{empty}</p> : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="bg-slate-50 text-slate-700"><tr>
                    {columns.map(column => <th key={column} scope="col" className="whitespace-nowrap p-3">{column}</th>)}
                  </tr></thead>
                  <tbody className="divide-y divide-slate-100 [&_td]:p-3 [&_td]:align-top">
                    {data.items.map(item => {
                      const expanded = expandedRow?.(item);
                      return <Fragment key={getKey(item)}>
                        <tr>{row(item)}</tr>
                        {expanded && <tr><td colSpan={columns.length}><div className={styles.expand}><div>{expanded}</div></div></td></tr>}
                      </Fragment>;
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <Pagination page={page} hasNext={data.has_next} onChange={setPage} />
          </>
        )}</ResourceView>
      </section>
    </ManagementScreen>
  );
}

export function MembersManagement() {
  const [selected, setSelected] = useState<string | null>(null);
  const [updated, setUpdated] = useState<Record<string, Member>>({});
  const detailButton = useRef<HTMLButtonElement | null>(null);
  function closeDetails() {
    setSelected(null);
    detailButton.current?.focus({ preventScroll: true });
  }
  return (
    <ManagementList<Member> title="회원 관리" path="/admin/members" empty="조건에 맞는 회원이 없습니다."
      filters={<>
        <label className="grid gap-1 text-sm font-semibold">닉네임 또는 회원 ID<input name="q" maxLength={100} className={inputClass} /></label>
        <StatusFilter title="계정 상태" values={memberStatuses} />
      </>}
      columns={["회원", "역할", "계정 상태", "가입일", "최근 로그인", "관리"]}
      expandedRow={item => selected === item.user_id && <MemberDetails key={item.user_id} id={item.user_id} close={closeDetails}
        onChange={member => setUpdated(previous => ({ ...previous, [member.user_id]: member }))} />}
      getKey={item => item.user_id} row={item => <>
        <td><p className="font-semibold">{item.display_name ?? "닉네임 없음"}</p><p className="break-all text-xs text-slate-600">{item.user_id}</p></td>
        <td>{memberRoles[(updated[item.user_id] ?? item).role]}</td>
        <td>{memberStatuses[(updated[item.user_id] ?? item).status]}</td>
        <td>{displayTime(item.created_at)}</td>
        <td>{displayTime(item.last_login_at)}</td>
        <td><button type="button" className={secondaryButton} aria-expanded={selected === item.user_id}
          aria-controls={selected === item.user_id ? "member-details" : undefined}
          onClick={event => {
            detailButton.current = event.currentTarget;
            if (selected === item.user_id) {
              closeDetails();
            } else {
              setSelected(item.user_id);
            }
          }}>{selected === item.user_id ? "상세 닫기" : "회원 상세"}</button></td>
      </>}
    />
  );
}

type MemberReport = {
  report_id: string; target_type: string; status: string; reason: string; action: string | null; created_at: string;
};
type MemberEvent = {
  event_id: number; actor_id: string; action: string; previous_value: string; new_value: string;
  reason: string; report_id: string | null; created_at: string;
};
type MemberDetail = { member: Member; reports: MemberReport[]; open_report_count: number; events: MemberEvent[] };

const reportStatuses: Record<string, string> = { received: "접수", reviewing: "검토 중", actioned: "조치 완료", dismissed: "기각" };
const reportTargets: Record<string, string> = { user: "회원", companion_post: "모집글", chat_message: "채팅 메시지" };

function reportHref(id: string) {
  return "/admin/reports?report_id=" + encodeURIComponent(id);
}

function MemberDetails({ id, close, onChange }: { id: string; close: () => void; onChange: (member: Member) => void }) {
  const path = "/admin/members/" + encodeURIComponent(id);
  const detail = useAdminResource<MemberDetail>(path);
  const [notice, setNotice] = useState("");
  const [action, setAction] = useState<"role" | "status">("role");
  return (
    <section id="member-details" aria-label="회원 상세" className={panelClass}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-bold">회원 상세</h2>
        <button type="button" className={secondaryButton} onClick={close}>닫기</button>
      </div>
      {notice && <p role="status">{notice}</p>}
      <ResourceView {...detail}>{({ member, reports, open_report_count, events }) => <>
        <p className="font-semibold">{member.display_name ?? "닉네임 없음"} · {memberRoles[member.role]} · {memberStatuses[member.status]}</p>
        <p className="break-all text-sm">{member.user_id} · 가입 {displayTime(member.created_at)} · 최근 로그인 {displayTime(member.last_login_at)}</p>
        {member.status !== "deleted" && <SubmitForm label="회원 변경 저장" perform={async data => {
          const value = String(data.get("value"));
          const reportId = action === "status" ? String(data.get("report_id") || "") : "";
          const saved = await apiPatch<Member>(path, {
            [action]: value,
            reason: String(data.get("reason")).trim(),
            ...(reportId ? { report_id: reportId } : {}),
          });
          onChange(saved);
          setNotice("회원 변경을 저장했습니다.");
          detail.reload();
        }}>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">변경 항목
              <select value={action} className={inputClass} onChange={event => setAction(event.target.value === "status" ? "status" : "role")}>
                <option value="role">역할 변경</option>
                <option value="status">계정 정지·해제</option>
              </select>
            </label>
            <label className="grid gap-1 text-sm">새 값
              <select key={action} name="value" className={inputClass} defaultValue="" required>
                <option value="" disabled>선택하세요</option>
                {Object.entries(action === "role" ? memberRoles : { active: "정지 해제", disabled: "정지" })
                  .filter(([value]) => value !== member[action])
                  .map(([value, title]) => <option key={value} value={value}>{title}</option>)}
              </select>
            </label>
            {action === "status" && reports.length > 0 && <label className="grid gap-1 text-sm">조치에 연결할 신고 (선택)
              <select name="report_id" className={inputClass}>
                <option value="">신고 연결 안 함</option>
                {reports.map(report => <option key={report.report_id} value={report.report_id}>
                  {reportTargets[report.target_type] ?? report.target_type} · {report.report_id}
                </option>)}
              </select>
            </label>}
            <label className="grid gap-1 text-sm">변경 사유
              <textarea name="reason" required maxLength={300} className={inputClass} />
            </label>
          </div>
        </SubmitForm>}
        <div className="space-y-2">
          <h3 className="font-bold">관련 신고 · 미처리 {open_report_count}건</h3>
          {reports.length ? <ul className="divide-y text-sm">
            {reports.map(report => <li key={report.report_id} className="flex flex-wrap justify-between gap-2 py-2">
              <span>{reportTargets[report.target_type] ?? report.target_type} · {reportStatuses[report.status] ?? report.status}
                {report.action && " · " + (activityLabels[report.action] ?? report.action)} · {displayTime(report.created_at)}</span>
              <Link href={reportHref(report.report_id)} className="font-semibold text-rose-700 underline">신고 상세</Link>
            </li>)}
          </ul> : <p className="text-sm">관련 신고가 없습니다.</p>}
        </div>
        <div className="space-y-2">
          <h3 className="font-bold">계정 변경 이력</h3>
          {events.length ? <ul className="divide-y text-sm">
            {events.map(event => {
              const labels = event.action === "role_changed" ? memberRoles : memberStatuses;
              return <li key={event.event_id} className="space-y-1 py-2">
                <p>{labels[event.previous_value]} → {labels[event.new_value]} · {displayTime(event.created_at)}</p>
                <p>{event.reason}</p>
                <p className="break-all">처리 관리자 {event.actor_id}</p>
                {event.report_id && <Link href={reportHref(event.report_id)} className="font-semibold text-rose-700 underline">연결된 신고</Link>}
              </li>;
            })}
          </ul> : <p className="text-sm">저장된 회원 변경 이력이 없습니다.</p>}
        </div>
      </>}</ResourceView>
    </section>
  );
}

export function CompanionsManagement() {
  const [selected, setSelected] = useState<string | null>(null);
  return (
    <ManagementList<Companion> title="동행 모집글 관리" path="/admin/companions" empty="조건에 맞는 모집글이 없습니다."
      filters={<>
        <label className="grid gap-1 text-sm font-semibold">축제명·작성자·게시글 ID<input name="q" maxLength={100} className={inputClass} /></label>
        <StatusFilter title="모집 상태" values={companionStatuses} />
        <StatusFilter name="hidden" title="공개 상태" values={{ false: "공개", true: "숨김" }} />
      </>}
      columns={["축제·모집글", "작성자", "모집 일시", "모집 상태", "관리"]}
      expandedRow={item => selected === item.post_id && <CompanionDetails key={item.post_id} item={item} />}
      getKey={item => item.post_id} row={item => <>
        <td>
          <p className="font-semibold">{item.festival_name}</p>
          <p className="break-all text-xs text-slate-600">{item.post_id}</p>

        </td>
        <td><p>{item.author_name ?? "닉네임 없음"}</p><p className="break-all text-xs text-slate-600">{item.author_id}</p></td>
        <td>{displayTime(item.meet_at)}</td>
        <td>{companionStatuses[item.status]} · {item.approved_count}/{item.capacity}{item.hidden_at && <p>숨김</p>}</td>
        <td><button type="button" className={secondaryButton} aria-expanded={selected === item.post_id}
          aria-controls={selected === item.post_id ? "companion-details" : undefined}
          onClick={() => setSelected(previous => previous === item.post_id ? null : item.post_id)}>
          {selected === item.post_id ? "상세 닫기" : "모집글 상세"}
        </button></td>
      </>}
    />
  );
}

function CompanionDetails({ item }: { item: Companion }) {
  const [page, setPage] = useState(1);
  const reports = useAdminResource<Page<MemberReport>>(
    "/admin/companions/" + encodeURIComponent(item.post_id) + "/reports", { page },
  );
  return (
    <section id="companion-details" aria-label="모집글 상세" className={panelClass}>
      <h2 className="text-base font-bold">{item.festival_name} 모집글</h2>
      <p className="text-sm">{item.author_name ?? "닉네임 없음"} · {displayTime(item.meet_at)} · {companionStatuses[item.status]}</p>
      <div className="space-y-1 rounded-lg bg-slate-50 p-3">
        <h3 className="text-sm font-semibold">모집 내용</h3>
        <p className="whitespace-pre-wrap break-words text-sm">{item.memo || "작성자가 입력한 모집 내용이 없습니다."}</p>
      </div>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold">이 모집글의 신고</h3>
        <ResourceView {...reports}>{({ items, has_next }) => <>
          {items.length ? <ul className="divide-y text-sm">
            {items.map(report => <li key={report.report_id} className="flex flex-wrap justify-between gap-2 py-2">
              <span>{reportStatuses[report.status] ?? report.status}
                {report.action && " · " + (activityLabels[report.action] ?? report.action)} · {displayTime(report.created_at)}</span>
              <Link href={reportHref(report.report_id)} className="font-semibold text-rose-700 underline">신고 상세</Link>
            </li>)}
          </ul> : <p className="text-sm text-slate-600">이 모집글에 접수된 신고가 없습니다.</p>}
          {(page > 1 || has_next) && <Pagination page={page} hasNext={has_next} onChange={setPage} />}
        </>}</ResourceView>
      </div>
    </section>
  );
}

export function AuditLogsManagement() {
  return (
    <ManagementList<Activity> title="관리자 활동 기록" path="/admin/audit-logs" empty="조회된 활동 기록이 없습니다."
      filters={<StatusFilter name="kind" title="활동 종류" values={activityKinds} />}
      columns={["시각", "활동", "대상", "담당자 ID", "사유"]}
      getKey={item => item.record_id} row={item => <>
        <td>{displayTime(item.occurred_at)}</td>
        <td><p className="font-semibold">{activityKinds[item.kind]}</p><p>{activityLabels[item.action] ?? item.action}</p></td>
        <td className="break-all">{item.target}</td>
        <td className="break-all">{item.actor_id ?? "—"}</td>
        <td className="whitespace-pre-wrap break-words">{item.reason ?? "—"}</td>
      </>}
    />
  );
}
