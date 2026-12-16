"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api/client";
import {
  ManagementScreen, Pagination, ResourceView, SourceLink, SubmitForm, displayTime,
  inputClass, panelClass, secondaryButton, useAdminResource,
} from "./ManagementControls";

const route = "/admin/rag-documents";
const statuses = { pending: "검토 대기", approved: "승인", rejected: "반려" };
const categories: Record<string, string> = {
  operation_notice: "운영 공지", safety: "안전", transport_guide: "이동 안내",
  faq: "자주 묻는 질문", tip: "이용 팁", app_guide: "앱 이용 안내",
};

type DocumentItem = {
  document_id: string; title: string; category: string; source_url: string; publisher: string | null;
  festival_id: string | null; approval_status: keyof typeof statuses; checksum: string; chunk_count: number;
  effective_from: string | null; effective_to: string | null; recheck_at: string | null; recheck_overdue: boolean;
};
type DocumentDetail = DocumentItem & {
  chunks: { chunk_index: number; preview: string; embedding_version: string }[];
  events: { action: "approve" | "reject" | "supersede"; reason: string | null; created_at: string }[];
  basis_sources: { title?: string | null; url?: string | null; publisher?: string | null }[] | null;
};
const eventLabels = { approve: "승인", reject: "반려", supersede: "개정본으로 대체" };

export function RagDocumentsManagement() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("pending");
  const [selected, setSelected] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const list = useAdminResource<{ items: DocumentItem[]; total: number; page_size: number }>(route, { approval_status: status || undefined, page });
  const detail = useAdminResource<DocumentDetail>(selected ? `${route}/${encodeURIComponent(selected)}` : null);

  return (
    <ManagementScreen title="RAG 문서 관리">
      {notice && <p role="status" className="text-sm font-semibold text-emerald-700">{notice}</p>}
      <section className={panelClass}>
        <label className="flex flex-wrap items-center gap-2 text-sm font-semibold">검토 상태
          <select className={inputClass} value={status} onChange={event => {
            setStatus(event.target.value);
            setPage(1);
            setSelected(null);
          }}>
            <option value="">전체</option>
            {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <ResourceView {...list}>{({ items, total, page_size }) => (
          <>
            {items.length === 0 && <p className="text-sm text-slate-600">조회된 문서가 없습니다.</p>}
            <ul className="divide-y divide-slate-100">
              {items.map(item => <li key={item.document_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div>
                  <p className="font-semibold">{item.title}</p>
                  <p className="text-sm text-slate-600">{categories[item.category] ?? item.category} · {statuses[item.approval_status]} · 청크 {item.chunk_count}개</p>
                </div>
                <button type="button" className={secondaryButton} aria-pressed={selected === item.document_id} onClick={() => {
                  setSelected(item.document_id);
                  setNotice("");
                }}>상세 보기</button>
              </li>)}
            </ul>
            <Pagination page={page} hasNext={page * page_size < total} onChange={next => { setPage(next); setSelected(null); }} />
          </>
        )}</ResourceView>
      </section>
      {selected && <section className={panelClass} aria-label="문서 상세">
        <ResourceView {...detail}>{document => (
          <>
            <h2 className="text-lg font-bold">{document.title}</h2>
            <div className="space-y-1 text-sm">
              <p>{statuses[document.approval_status]} · {document.festival_id ?? "공통 문서"}</p>
              <p><SourceLink url={document.source_url}>{document.publisher ?? document.source_url}</SourceLink></p>
              <p>효력 기간 {displayTime(document.effective_from)} ~ {displayTime(document.effective_to)}</p>
              <p>재검수 {displayTime(document.recheck_at)}{document.recheck_overdue && " · 기한 지남"}</p>
            </div>
            {!!document.basis_sources?.length && <details className="text-sm">
              <summary className="cursor-pointer font-semibold">검수 근거</summary>
              <ul className="mt-2 space-y-1">
                {document.basis_sources.map((source, index) => <li key={index}><SourceLink url={source.url ?? ""}>{source.title ?? source.publisher ?? source.url ?? "출처"}</SourceLink></li>)}
              </ul>
            </details>}
            <details className="text-sm" open>
              <summary className="cursor-pointer font-semibold">청크 미리보기</summary>
              <ol className="mt-2 space-y-2">
                {document.chunks.map(chunk => <li key={chunk.chunk_index} className="rounded-lg bg-slate-50 p-3">
                  <p className="text-xs font-semibold text-slate-600">청크 {chunk.chunk_index} · {chunk.embedding_version}</p>
                  <p className="mt-1 whitespace-pre-wrap break-words">{chunk.preview}</p>
                </li>)}
              </ol>
            </details>
            {!!document.events.length && <details className="text-sm">
              <summary className="cursor-pointer font-semibold">검토 이력</summary>
              <ul className="mt-2 space-y-1">
                {document.events.map((event, index) => <li key={index}>{displayTime(event.created_at)} · {eventLabels[event.action]}{event.reason && ` · ${event.reason}`}</li>)}
              </ul>
            </details>}
            {document.approval_status === "pending" && <DocumentReview key={document.checksum} document={document} onSaved={label => {
              setNotice(`${document.title} 문서를 ${label}했습니다.`);
              setSelected(null);
              list.reload();
            }} />}
          </>
        )}</ResourceView>
      </section>}
    </ManagementScreen>
  );
}

function DocumentReview({ document, onSaved }: { document: DocumentDetail; onSaved: (label: string) => void }) {
  const [decision, setDecision] = useState("");
  return (
    <SubmitForm label="검토 결과 저장" perform={async fields => {
      const reason = String(fields.get("reason")).trim();
      const result = await apiPost<{ approval_status: keyof typeof statuses }>(
        `${route}/${encodeURIComponent(document.document_id)}/review`,
        { decision, checksum: document.checksum, reason: reason || undefined },
      );
      onSaved(statuses[result.approval_status]);
    }}>
      <label className="block text-sm font-semibold">판정
        <select className={`ml-2 ${inputClass}`} value={decision} onChange={event => setDecision(event.target.value)} required>
          <option value="" disabled>선택</option>
          <option value="approve">승인</option>
          <option value="reject">반려</option>
        </select>
      </label>
      <label className="grid gap-1 text-sm font-semibold">검토 사유
        <textarea name="reason" className={inputClass} maxLength={300} required={decision === "reject"} />
      </label>
    </SubmitForm>
  );
}
