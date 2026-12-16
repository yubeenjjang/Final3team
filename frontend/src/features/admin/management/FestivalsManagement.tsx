"use client";

import { useState, type FormEvent } from "react";
import { apiPatch, apiPost } from "@/lib/api/client";
import type { FestivalDetail } from "@/features/festivals/detail/api";
import type { FestivalPage } from "@/features/festivals/explore/api";
import { REGION_LABELS, getRegionLabel } from "@/features/festivals/explore/regions";
import {
  ManagementScreen, Pagination, ResourceView, SourceLink, SubmitForm, displayTime,
  inputClass, panelClass, secondaryButton, useAdminResource,
} from "./ManagementControls";

const route = "/admin/festivals";
const queueRoute = `${route}/review-queue`;
const festivalIdPattern = "fst_[0-9A-Za-z]{6,26}";
const reviewStatuses = { pending: "검토 대기", approved: "승인", rejected: "반려" };
const reviewReasons: Record<string, string> = {
  duplicate: "중복", conflict: "정보 충돌", missing_location: "장소 미확인", date_unclear: "날짜 미확인",
  not_festival_class: "행사 분류 불일치", class_unverified: "행사 분류 미확인",
  missing_from_source: "공급원에서 누락", coords_out_of_range: "좌표 범위 오류",
};
const phases = { upcoming: "예정", ongoing: "진행 중", ended: "종료", cancelled: "취소", needs_review: "검토 필요" };
const fields = [
  { name: "name", label: "축제명", required: true },
  { name: "venue_name", label: "장소", required: true },
  { name: "start_date", label: "시작일", required: true, type: "date" },
  { name: "end_date", label: "종료일", required: true, type: "date" },
  { name: "lat", label: "위도", required: true, type: "number", min: 33, max: 39 },
  { name: "lng", label: "경도", required: true, type: "number", min: 124, max: 132 },
  { name: "address", label: "주소", required: false },
  { name: "overview", label: "소개", required: false },
  { name: "fee_text", label: "이용 요금", required: false },
  { name: "homepage_url", label: "공식 페이지 URL", required: false, type: "url" },
] as const;

type QueueItem = {
  queue_id: number; festival_id: string; festival_name: string; reason: string;
  proposed_value: Record<string, unknown> | null; approval_status: keyof typeof reviewStatuses; created_at: string;
};
type QueuePage = { items: QueueItem[]; total: number; page_size: number };
type PublicFilters = { q?: string; region?: string; date_from?: string; date_to?: string };

export function FestivalsManagement() {
  const [tab, setTab] = useState<"list" | "queue" | "register" | "edit">("list");
  const [selected, setSelected] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const tabs = { list: "공개 축제", queue: "수집 검토", register: "새 축제 등록", edit: "축제 수정" };

  function edit(id: string) {
    setSelected(id);
    setTab("edit");
  }

  return (
    <ManagementScreen title="축제·행사 관리">
      <nav className="flex flex-wrap gap-2" aria-label="축제 관리 메뉴">
        {Object.entries(tabs).map(([value, label]) => (
          <button type="button" key={value} className={secondaryButton} aria-pressed={tab === value}
            onClick={() => { setNotice(""); setTab(value as keyof typeof tabs); }}>{label}</button>
        ))}
      </nav>
      {notice && <p role="status" className="text-sm font-semibold text-emerald-700">{notice}</p>}
      {tab === "list" && <PublicFestivals onEdit={edit} />}
      {tab === "queue" && <FestivalQueue onEdit={edit} onSaved={setNotice} />}
      {tab === "register" && <section className={panelClass}>
        <FestivalEditor onSaved={id => { edit(id); setNotice(`검토 대기 상태로 등록했습니다. ${id}`); }} />
      </section>}
      {tab === "edit" && <FestivalEditPanel key={selected} initialId={selected} onSaved={setNotice} />}
    </ManagementScreen>
  );
}

function PublicFestivals({ onEdit }: { onEdit: (id: string) => void }) {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<PublicFilters>({});
  const [selected, setSelected] = useState<string | null>(null);
  const list = useAdminResource<FestivalPage>("/festivals", { ...filters, page });
  const detail = useAdminResource<FestivalDetail>(selected ? `/festivals/${encodeURIComponent(selected)}` : null);
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setFilters({
      q: String(data.get("q")).trim() || undefined,
      region: String(data.get("region")) || undefined,
      date_from: String(data.get("date_from")) || undefined,
      date_to: String(data.get("date_to")) || undefined,
    });
    setSelected(null);
    setPage(1);
  }

  return (
    <section className={panelClass}>
      <form onSubmit={search} className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm font-semibold">축제명<input name="q" className={inputClass} maxLength={50} /></label>
        <label className="grid gap-1 text-sm font-semibold">지역<select name="region" className={inputClass}>
          <option value="">전체</option>
          {Object.entries(REGION_LABELS).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
        </select></label>
        <label className="grid gap-1 text-sm font-semibold">기간 시작<input name="date_from" type="date" className={inputClass} /></label>
        <label className="grid gap-1 text-sm font-semibold">기간 종료<input name="date_to" type="date" className={inputClass} /></label>
        <button type="submit" className={secondaryButton}>검색</button>
      </form>
      <ResourceView {...list}>{({ items, total, page_size }) => (
        <>
          {items.length === 0 && <p className="text-sm text-slate-600">조회된 축제가 없습니다.</p>}
          <ul className="divide-y divide-slate-100">
            {items.map(item => <li key={item.festival_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <p className="font-semibold">{item.name}</p>
                <p className="text-sm text-slate-600">{getRegionLabel(item.region_code)} · {item.start_date ?? "미정"} ~ {item.end_date ?? "미정"} · {item.venue_name ?? "장소 미정"}</p>
              </div>
              <div className="flex gap-2">
                <button type="button" className={secondaryButton} aria-pressed={selected === item.festival_id} onClick={() => setSelected(item.festival_id)}>상세</button>
                <button type="button" className={secondaryButton} onClick={() => onEdit(item.festival_id)}>수정</button>
              </div>
            </li>)}
          </ul>
          <Pagination page={page} hasNext={page * page_size < total} onChange={next => { setPage(next); setSelected(null); }} />
        </>
      )}</ResourceView>
      {selected && <div className="space-y-2 rounded-lg bg-slate-50 p-4">
        <ResourceView {...detail}>{item => <>
          <h2 className="font-semibold">{item.name}</h2>
          <p className="text-sm">{item.address ?? "주소 미등록"} · {item.festival_id}</p>
          {item.homepage_url && <SourceLink url={item.homepage_url}>공식 페이지</SourceLink>}
          <p className="whitespace-pre-wrap text-sm">{item.overview}</p>
        </>}</ResourceView>
      </div>}
    </section>
  );
}

function FestivalQueue({ onEdit, onSaved }: { onEdit: (id: string) => void; onSaved: (message: string) => void }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("pending");
  const [selected, setSelected] = useState<number>();
  const list = useAdminResource<QueuePage>(queueRoute, { approval_status: status, page });
  return (
    <section className={panelClass}>
      <label className="flex items-center gap-2 text-sm font-semibold">검토 상태
        <select className={inputClass} value={status} onChange={event => {
          setStatus(event.target.value);
          setSelected(undefined);
          setPage(1);
        }}>
          {Object.entries(reviewStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <ResourceView {...list}>{({ items, total, page_size }) => <>
        {items.length === 0 && <p className="text-sm text-slate-600">조회된 검토 항목이 없습니다.</p>}
        <ul className="divide-y divide-slate-100">
          {items.map(item => <li className="space-y-3 py-3" key={item.queue_id}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="font-semibold">{item.festival_name}</p>
                <p className="text-sm text-slate-600">{reviewReasons[item.reason] ?? item.reason} · {displayTime(item.created_at)} · {item.festival_id}</p>
              </div>
              <button type="button" className={secondaryButton} aria-expanded={selected === item.queue_id}
                onClick={() => setSelected(selected === item.queue_id ? undefined : item.queue_id)}>검토 내용</button>
            </div>
            {selected === item.queue_id && <div className="space-y-3 rounded-xl bg-slate-50 p-4">
              {item.proposed_value && <dl className="grid gap-2 break-words text-sm sm:grid-cols-2">
                {Object.entries(item.proposed_value).map(([key, value]) => <div key={key}><dt className="font-semibold">{key}</dt><dd>{typeof value === "string" ? value : (JSON.stringify(value) ?? "—")}</dd></div>)}
              </dl>}
              <button type="button" className={secondaryButton} onClick={() => onEdit(item.festival_id)}>축제 정보 수정</button>
              {item.approval_status === "pending" && <SubmitForm label="검토 결과 저장" perform={async data => {
                const result = await apiPost<{ approval_status: "approved" | "rejected" }>(queueRoute, {
                  queue_id: item.queue_id, decision: data.get("decision"), note: String(data.get("note")).trim(),
                });
                onSaved(`${item.festival_name} 검토를 처리했습니다. ${reviewStatuses[result.approval_status]}`);
                setSelected(undefined);
                list.reload();
              }}>
                <label className="block text-sm font-semibold">판정
                  <select name="decision" className={`ml-2 ${inputClass}`} defaultValue="" required>
                    <option value="" disabled>선택</option><option value="approve">제안 승인</option>
                    <option value="reject">반려</option><option value="hide">축제 숨기기</option>
                  </select>
                </label>
                <label className="grid gap-1 text-sm font-semibold">검토 사유
                  <textarea name="note" className={inputClass} maxLength={200} required />
                </label>
              </SubmitForm>}
            </div>}
          </li>)}
        </ul>
        <Pagination page={page} hasNext={page * page_size < total} onChange={next => { setPage(next); setSelected(undefined); }} />
      </>}</ResourceView>
    </section>
  );
}

function FestivalEditPanel({ initialId, onSaved }: { initialId: string | null; onSaved: (notice: string) => void }) {
  const [id, setId] = useState(initialId);
  const [savedId, setSavedId] = useState<string | null>(null);
  return (
    <section className={panelClass}>
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
        event.preventDefault();
        setId(String(new FormData(event.currentTarget).get("id")).trim());
        setSavedId(null);
      }}>
        <label className="grid gap-1 text-sm font-semibold">축제 ID
          <input name="id" defaultValue={initialId ?? ""} className={inputClass} required pattern={festivalIdPattern} />
        </label>
        <button className={secondaryButton} type="submit">수정 대상 선택</button>
      </form>
      {id && <div className="space-y-3">
        <p className="text-sm font-semibold">수정 대상 {id}</p>
        <p className="text-sm text-slate-600">수정할 항목에만 값을 입력하세요.</p>
        <FestivalEditor key={savedId === id ? `saved-${id}` : id} id={id} onSaved={() => {
          setSavedId(savedId === id ? null : id);
          onSaved(`${id} 변경을 저장했습니다.`);
        }} />
      </div>}
    </section>
  );
}

function FestivalEditor({ id, onSaved }: { id?: string; onSaved: (id: string) => void }) {
  return (
    <SubmitForm label={id ? "변경 저장" : "축제 등록"} perform={async data => {
      const body: Record<string, string | number | boolean> = { reason: String(data.get("reason")).trim() };
      for (const [name, rawValue] of data.entries()) {
        const value = String(rawValue).trim();
        if (!value || name === "reason") continue;
        if (name === "lat" || name === "lng") body[name] = Number(value);
        else if (name === "published") body[name] = value === "true";
        else body[name] = value;
      }
      if (id) {
        await apiPatch(`${route}/${encodeURIComponent(id)}`, body);
        onSaved(id);
      } else {
        const result = await apiPost<{ festival_id: string }>(route, body);
        onSaved(result.festival_id);
      }
    }}>
      <div className="grid gap-3 sm:grid-cols-2">
        {fields.map(field => <label className="grid gap-1 text-sm font-semibold" key={field.name}>{field.label}
          <input name={field.name} className={inputClass} required={!id && field.required}
            type={"type" in field ? field.type : "text"}
            {...("min" in field ? { min: field.min, max: field.max, step: "0.000001" } : {})} />
        </label>)}
        <label className="grid gap-1 text-sm font-semibold">지역
          <select name="region_code" className={inputClass} defaultValue="" required={!id}>
            <option value="">{id ? "변경하지 않음" : "선택"}</option>
            {Object.entries(REGION_LABELS).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-sm font-semibold">행사 상태
          <select name="event_status" className={inputClass} defaultValue="">
            <option value="">{id ? "변경하지 않음" : "자동 판정"}</option>
            {Object.entries(phases).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        {id && <label className="grid gap-1 text-sm font-semibold">게시 상태
          <select name="published" className={inputClass} defaultValue="">
            <option value="">변경하지 않음</option><option value="true">공개</option><option value="false">비공개</option>
          </select>
        </label>}
      </div>
      <label className="grid gap-1 text-sm font-semibold">작업 사유
        <textarea name="reason" className={inputClass} required />
      </label>
    </SubmitForm>
  );
}
