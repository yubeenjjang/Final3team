"use client";

import Link from "next/link";
import { createPortal } from "react-dom";
import { MapPin, Search, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { handleAuthError } from "@/components/RequireAuth";
import {
  getMeetingPlace,
  isMeetingPlaceUndecided,
  setMeetingPlace,
  type MeetingPlaceDetail,
  type MeetingPlaceInput,
} from "@/features/community/companions/api";
import { ApiError } from "@/lib/api/client";
import { findMeetingPlaces, getDirectMeetingPlace, setDirectMeetingPlace } from "./api";

const EMPTY_PLACE: MeetingPlaceInput = { name: "", address: "", guide: "" };

interface MeetingPlacePanelProps {
  roomId: string;
  postId?: string;
  canEdit: boolean;
  active: boolean;
  revision: number;
  autoMessageSeqs?: string;
  suggestionSlot?: HTMLDivElement | null;
  selectedMessage?: { seq: number } | null;
  onPlaceFound?: (seq: number) => void;
}

export function MeetingPlacePanel({
  roomId, postId, canEdit, active, revision, autoMessageSeqs, suggestionSlot, selectedMessage, onPlaceFound,
}: MeetingPlacePanelProps) {
  const [place, setPlace] = useState<MeetingPlaceDetail | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<MeetingPlaceInput[]>([]);
  const [draft, setDraft] = useState<MeetingPlaceInput>(EMPTY_PLACE);
  const [notice, setNotice] = useState("");
  const [searching, setSearching] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reload, setReload] = useState(0);
  const [candidateSuggestion, setSuggestion] = useState<{
    revision: number; query: string; items: MeetingPlaceInput[];
  } | null>(null);
  const [candidateStatus, setSuggestionStatus] = useState<{ revision: number; message: string } | null>(null);
  const suggestion = candidateSuggestion?.revision === revision ? candidateSuggestion : null;
  const suggestionStatus = candidateStatus?.revision === revision ? candidateStatus.message : null;
  const lastSuggestedSeq = useRef(0);
  const lastSelectedMessage = useRef<typeof selectedMessage>(null);
  const searchRef = useRef<AbortController | null>(null);
  const queryRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const dialogOpen = active && open;

  useEffect(() => {
    const controller = new AbortController();
    const request = postId ? getMeetingPlace(postId, controller.signal) : getDirectMeetingPlace(roomId, controller.signal);
    request.then((result) => {
      if (controller.signal.aborted) return;
      setLoadError("");
      setPlace(isMeetingPlaceUndecided(result) ? null : result);
      setLoaded(true);
    }).catch((error: unknown) => {
      if (controller.signal.aborted || handleAuthError(error)) return;
      setPlace(null);
      setLoadError(error instanceof ApiError ? error.message : "만남 장소를 불러오지 못했어요.");
    });
    return () => controller.abort();
  }, [postId, roomId, revision, reload]);

  const search = useCallback(async (input: { query: string } | { message_seq: number }) => {
    searchRef.current?.abort();
    const controller = new AbortController();
    searchRef.current = controller;
    setSearching(true);
    setCandidates([]);
    setNotice("");
    try {
      const result = await findMeetingPlaces(roomId, input, controller.signal);
      if (controller.signal.aborted) return;
      if (result.query) setQuery(result.query);
      setCandidates(result.items);
      if (result.unavailable) {
        setNotice(result.query
          ? "지도 검색에 연결하지 못했어요. 다시 검색하거나 장소를 직접 입력해 주세요."
          : "메시지에서 장소를 추출하지 못했어요. 검색어를 직접 입력해 주세요.");
      }
      else if (!result.query) setNotice("메시지에서 공개 장소를 찾지 못했어요. 검색어를 직접 입력해 주세요.");
      else if (!result.items.length) setNotice("검색 결과가 없어요. 장소명이나 지역을 바꿔 보세요.");
    } catch (error) {
      if (controller.signal.aborted || handleAuthError(error)) return;
      setNotice(error instanceof ApiError ? error.message : "장소 검색에 실패했어요. 다시 시도해 주세요.");
    } finally {
      if (!controller.signal.aborted) setSearching(false);
    }
  }, [roomId]);

  useEffect(() => {
    if (!active || dialogOpen || !autoMessageSeqs) return;
    const seqs = autoMessageSeqs.split(",").map(Number).filter((seq) => seq > Math.max(lastSuggestedSeq.current, revision));
    if (seqs.length === 0) return;
    const newest = seqs[seqs.length - 1];
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      // A greeting, a missing message, or an unsuccessful lookup should not hide another proposal.
      let problem: string | null = null;
      for (const seq of seqs.reverse()) {
        try {
          const result = await findMeetingPlaces(roomId, { message_seq: seq }, controller.signal);
          if (controller.signal.aborted) return;
          if (result.query && result.items.length) {
            setSuggestion({ revision, query: result.query, items: result.items });
            onPlaceFound?.(seq);
            setSuggestionStatus(null);
            lastSuggestedSeq.current = newest;
            return;
          }
          if (result.unavailable) {
            problem ??= "자동 장소 검색을 사용할 수 없어요. 장소 이름을 직접 검색할 수 있어요.";
          } else if (result.query) {
            problem ??= "지도에서 장소 후보를 찾지 못했어요. 장소 이름을 직접 검색해 보세요.";
          }
        } catch (error) {
          if (controller.signal.aborted || handleAuthError(error)) return;
          problem ??= "자동 장소 검색에 실패했어요. 메시지에서 다시 찾거나 장소 이름을 입력해 주세요.";
        }
      }
      lastSuggestedSeq.current = newest;
      if (problem) setSuggestionStatus({ revision, message: problem });
    }, 350);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [active, autoMessageSeqs, dialogOpen, onPlaceFound, revision, roomId]);

  useEffect(() => {
    if (dialogOpen) queryRef.current?.focus();
  }, [dialogOpen]);

  useEffect(() => () => searchRef.current?.abort(), []);

  const openManual = useCallback(() => {
    searchRef.current?.abort();
    setSearching(false);
    setQuery("");
    setCandidates([]);
    setNotice("");
    setSuggestionStatus(null);
    setDraft(place ? { name: place.name, address: place.address, lat: place.lat, lng: place.lng, guide: place.guide } : EMPTY_PLACE);
    setOpen(true);
  }, [place]);

  useEffect(() => {
    if (!active || !selectedMessage || lastSelectedMessage.current === selectedMessage) return;
    lastSelectedMessage.current = selectedMessage;
    openManual();
    void search({ message_seq: selectedMessage.seq });
  }, [active, openManual, search, selectedMessage]);

  function closeDialog() {
    searchRef.current?.abort();
    setSearching(false);
    setOpen(false);
    triggerRef.current?.focus();
  }

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canEdit || !active || !draft.name.trim() || saving) return;
    setSaving(true);
    setNotice("");
    const payload = {
      ...draft, name: draft.name.trim(), address: draft.address?.trim() || null,
      guide: draft.guide?.trim() || null,
    };
    try {
      const result = await (postId ? setMeetingPlace(postId, payload) : setDirectMeetingPlace(roomId, payload));
      setSuggestion(null);
      setPlace({ ...payload, updated_at: result.updated_at });
      setLoaded(true);
      setReload((value) => value + 1);
      closeDialog();
    } catch (error) {
      if (handleAuthError(error)) return;
      setNotice(error instanceof ApiError ? error.message : "만남 장소를 저장하지 못했어요.");
    } finally {
      setSaving(false);
    }
  }

  const mapLink = place?.lat != null && place.lng != null
    ? "/map?" + new URLSearchParams({ meeting_name: place.name, meeting_address: place.address ?? "", meeting_lat: String(place.lat), meeting_lng: String(place.lng) }).toString()
    : null;

  return (
    <>
      <section aria-label="만남 장소" className="mt-2 flex shrink-0 items-start justify-between gap-3 rounded-card border border-line-light bg-surface-soft px-3 py-2.5">
        <div className="flex min-w-0 items-start gap-2">
          <MapPin className="mt-0.5 h-4 w-4 shrink-0 text-brand" aria-hidden="true" />
          <div className="min-w-0 text-xs">
            <p className="font-bold text-ink">만남 장소</p>
            {loadError ? (
              <p role="status" className="text-muted">{loadError}{" "}<button type="button" className="underline" onClick={() => setReload((value) => value + 1)}>다시 조회</button></p>
            ) : place ? (
              <>
                <p className="break-words font-bold text-ink">{place.name}</p>
                {place.address ? <p className="break-words text-muted">{place.address}</p> : null}
                {place.guide ? <p className="break-words text-muted">{place.guide}</p> : null}
                {mapLink ? <Link href={mapLink} className="font-semibold text-brand underline">지도 보기</Link> : null}
              </>
            ) : <p className="text-muted">{loaded ? "아직 만남 장소가 정해지지 않았어요." : "장소를 불러오는 중이에요."}</p>}
          </div>
        </div>
        {active ? (
          <button ref={triggerRef} type="button" onClick={openManual} className="shrink-0 rounded-chip border border-line-light bg-surface px-3 py-1.5 text-xs font-bold text-ink">
            {canEdit ? (place ? "장소 변경" : "장소 설정") : "장소 찾기"}
          </button>
        ) : null}
      </section>

      {suggestionSlot ? createPortal(
        <>
          {active && suggestionStatus && !dialogOpen ? (
            <p role="status" className="my-2 shrink-0 px-3 text-xs text-muted">{suggestionStatus}</p>
          ) : null}
          {active && suggestion && !dialogOpen ? (
            <section aria-label="자동 장소 후보" className="my-2 shrink-0 rounded-card border border-line-light bg-surface px-3 py-2">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-bold text-ink">채팅에서 찾은 장소 후보</p>
                <button type="button" aria-label="자동 장소 후보 닫기" className="p-1 text-muted" onClick={() => setSuggestion(null)}>
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
              <ul className="max-h-28 space-y-1 overflow-y-auto">
                {suggestion.items.map((candidate, index) => (
                  <li key={index}>
                    {canEdit ? <button type="button" className="block w-full rounded-input px-2 py-1.5 text-left hover:bg-surface-soft"
                      onClick={() => {
                        openManual();
                        setQuery(suggestion.query);
                        setCandidates(suggestion.items);
                        setDraft(candidate);
                      }}>
                      <span className="block text-xs font-bold text-ink">{candidate.name}</span>
                      <span className="block text-xs text-muted">{candidate.address}</span>
                    </button> : (
                      <div className="px-2 py-1.5">
                        <p className="text-xs font-bold text-ink">{candidate.name}</p>
                        <p className="text-xs text-muted">{candidate.address}</p>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

        </>,
        suggestionSlot,
      ) : null}

      {dialogOpen ? (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/45 px-3 sm:items-center" onClick={closeDialog}>
          <section role="dialog" aria-modal="true" aria-label="만남 장소 찾기" onClick={(event) => event.stopPropagation()} onKeyDown={(event) => { if (event.key === "Escape") closeDialog(); }}
            className="max-h-[90dvh] w-full max-w-md space-y-3 overflow-y-auto rounded-t-card bg-surface p-4 sm:rounded-card">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-black text-ink">만남 장소 찾기</h2>
              <button type="button" aria-label="장소 검색 닫기" onClick={closeDialog} className="p-2 text-ink"><X className="h-4 w-4" /></button>
            </div>
            <form onSubmit={(event) => { event.preventDefault(); if (query.trim()) void search({ query: query.trim() }); }} className="flex gap-2">
              <input ref={queryRef} aria-label="장소 검색어" value={query} onChange={(event) => setQuery(event.target.value)} maxLength={80}
                placeholder="예: 여의나루역 2번 출구" className="min-w-0 flex-1 rounded-input border border-line-light px-3 py-2 text-sm text-ink" />
              <button type="submit" disabled={searching || !query.trim()} className="flex items-center gap-1 rounded-input bg-brand px-3 text-sm font-bold text-surface disabled:opacity-50">
                <Search className="h-4 w-4" aria-hidden="true" />검색
              </button>
            </form>
            {searching ? <p role="status" className="text-xs text-muted">장소를 찾는 중이에요…</p> : null}
            {notice ? <p role="status" className="text-xs font-semibold text-muted">{notice}</p> : null}
            {candidates.length ? (
              <ul aria-label="검색 결과" className="max-h-56 space-y-1 overflow-y-auto">
                {candidates.map((candidate) => (
                  <li key={JSON.stringify([candidate.name, candidate.lat, candidate.lng])}>
                    {canEdit ? (
                      <button type="button" onClick={() => setDraft({ ...candidate, guide: draft.guide })}
                        className="block w-full rounded-input border border-line-light px-3 py-2 text-left hover:border-brand">
                        <span className="block text-sm font-bold text-ink">{candidate.name}</span>
                        <span className="block text-xs text-muted">{candidate.address}</span>
                      </button>
                    ) : (
                      <div className="rounded-input border border-line-light px-3 py-2">
                        <p className="text-sm font-bold text-ink">{candidate.name}</p><p className="text-xs text-muted">{candidate.address}</p>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            ) : null}
            {canEdit ? (
              <form onSubmit={confirm} className="space-y-2 border-t border-line-light pt-3">
                <label className="block text-xs font-semibold text-ink">장소 이름
                  <input value={draft.name} maxLength={60} required
                    onChange={(event) => setDraft({ ...draft, name: event.target.value, lat: null, lng: null })}
                    className="mt-1 w-full rounded-input border border-line-light px-3 py-2 text-sm" />
                </label>
                <label className="block text-xs font-semibold text-ink">주소
                  <input value={draft.address ?? ""} onChange={(event) => setDraft({ ...draft, address: event.target.value, lat: null, lng: null })}
                    className="mt-1 w-full rounded-input border border-line-light px-3 py-2 text-sm" />
                </label>
                <label className="block text-xs font-semibold text-ink">만남 안내
                  <input value={draft.guide ?? ""} maxLength={300} onChange={(event) => setDraft({ ...draft, guide: event.target.value })}
                    placeholder="예: 출구 옆 안내판 앞" className="mt-1 w-full rounded-input border border-line-light px-3 py-2 text-sm" />
                </label>
                <button type="submit" disabled={saving || !draft.name.trim()} className="w-full rounded-input bg-brand px-4 py-2.5 text-sm font-bold text-surface disabled:opacity-50">
                  {saving ? "저장 중…" : place ? "변경한 장소 저장" : "만남 장소로 확정"}
                </button>
              </form>
            ) : <p className="text-xs text-muted">동행 참여자가 만남 장소를 확정하면 채팅방에 표시됩니다.</p>}
          </section>
        </div>
      ) : null}
    </>
  );
}
