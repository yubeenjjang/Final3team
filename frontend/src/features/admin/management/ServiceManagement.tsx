"use client";

import Link from "next/link";
import { useState, type FormEvent, type ReactNode } from "react";
import {
  ManagementScreen, Pagination, ResourceView, displayTime, inputClass, panelClass,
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
  festival: "축제 변경", report: "신고 처리", chat_access: "채팅 열람", rag_document: "RAG 문서", notice: "운영 공지",
};
const activityLabels: Record<string, string> = {
  dismiss: "기각", hide_message: "메시지 숨김", hide_post: "모집글 숨김", close_room: "채팅방 닫기",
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
  title, path, empty, filters, columns, row, getKey,
}: {
  title: string; path: string; empty: string; filters: ReactNode; columns: string[];
  row: (item: T) => ReactNode; getKey: (item: T) => string;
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
                    {data.items.map(item => <tr key={getKey(item)}>{row(item)}</tr>)}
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
  return (
    <ManagementList<Member> title="회원 관리" path="/admin/members" empty="조건에 맞는 회원이 없습니다."
      filters={<>
        <label className="grid gap-1 text-sm font-semibold">닉네임 또는 회원 ID<input name="q" maxLength={100} className={inputClass} /></label>
        <StatusFilter title="계정 상태" values={memberStatuses} />
      </>}
      columns={["회원", "역할", "계정 상태", "가입일", "최근 로그인"]}
      getKey={item => item.user_id} row={item => <>
        <td><p className="font-semibold">{item.display_name ?? "닉네임 없음"}</p><p className="break-all text-xs text-slate-600">{item.user_id}</p></td>
        <td>{memberRoles[item.role]}</td>
        <td>{memberStatuses[item.status]}</td>
        <td>{displayTime(item.created_at)}</td>
        <td>{displayTime(item.last_login_at)}</td>
      </>}
    />
  );
}

export function CompanionsManagement() {
  return (
    <ManagementList<Companion> title="동행 모집글 관리" path="/admin/companions" empty="조건에 맞는 모집글이 없습니다."
      filters={<>
        <label className="grid gap-1 text-sm font-semibold">축제명·작성자·게시글 ID<input name="q" maxLength={100} className={inputClass} /></label>
        <StatusFilter title="모집 상태" values={companionStatuses} />
        <StatusFilter name="hidden" title="공개 상태" values={{ false: "공개", true: "숨김" }} />
      </>}
      columns={["축제·모집글", "작성자", "모집 일시", "모집 상태", "처리"]}
      getKey={item => item.post_id} row={item => <>
        <td>
          <p className="font-semibold">{item.festival_name}</p>
          <p className="break-all text-xs text-slate-600">{item.post_id}</p>
          {item.memo && <details className="mt-1"><summary className="cursor-pointer">모집 내용</summary>
            <p className="mt-1 whitespace-pre-wrap break-words">{item.memo}</p>
          </details>}
        </td>
        <td><p>{item.author_name ?? "닉네임 없음"}</p><p className="break-all text-xs text-slate-600">{item.author_id}</p></td>
        <td>{displayTime(item.meet_at)}</td>
        <td>{companionStatuses[item.status]} · {item.approved_count}/{item.capacity}{item.hidden_at && <p>숨김</p>}</td>
        <td><Link href="/admin/reports" className="font-semibold text-rose-700 underline">신고 관리</Link></td>
      </>}
    />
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
