"use client";

import { rememberAssistantRouteLabels, type AssistantRouteLabels } from "@/features/routes/return/assistantRouteLabels";
import { AssistantAnswerContent } from "./AssistantAnswerContent";

import Link from "next/link";
import { BoardingAnswer } from "./BoardingAnswer";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  ArrowUp,
  Bot,
  CalendarDays,
  CloudSun,
  MapPin,
  MessageCircleHeart,
  Route,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { BrandLogo } from "@/components/BrandLogo";
import { createRouteRequestId, rememberAssistantReturn } from "@/features/routes/return/returnRouteNavigation";
import { storeRouteAccess } from "@/features/routes/return/api";
import { rememberChatReturnDestination } from "@/features/routes/return/chatReturnDestination";
import { FestivalPicker, type SelectedFestival } from "@/features/routes/return/FestivalPicker";
import { listFestivals } from "@/features/festivals/explore/api";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { AssistantSources } from "./AssistantSources";
import { takeHomeAssistantQuestion } from "./assistantQuestionHandoff";
import {
  askAssistant,
  type AssistantAnswer,
  type AssistantConversation,
  type AssistantRouteContext,
} from "./api";

type ConversationTurn =
  | { id: number; status: "running"; question: string }
  | { id: number; status: "succeeded"; question: string; answer: Pick<AssistantAnswer, "text" | "sources"> }
  | { id: number; status: "failed"; question: string; message: string; routeContext: AssistantRouteContext | null };

type ReturnAction = {
  href: string;
  destination?: string;
  needsFestival?: boolean;
  routeLabels?: AssistantRouteLabels;
  autoRequest?: { id: string; festivalId: string; destination: string; originName?: string };
};

const homeConversations = new Map<string, {
  turns: ConversationTurn[];
  conversation?: AssistantConversation;
  routeId?: string;
  returnAction?: ReturnAction;
  selectedFestival: SelectedFestival | null;
}>();
let homeConversationSequence = 0;

const QUICK_QUESTIONS = [
  { kind: "recommend", label: "이번 주말 서울 축제 추천해줘", icon: CalendarDays },
  { kind: "companion", label: "놀다가에서 동행 모집에 어떻게 신청해?", icon: Users },
  { kind: "route", label: "출발 축제와 목적지를 넣어 귀가 경로 찾기", icon: Route },
  { kind: "crowd", label: "축제를 골라 지금 혼잡도 확인하기", icon: ShieldCheck },
  { kind: "region", label: "지금 부산에서 열리는 축제 알려줘", icon: MapPin },
  { kind: "weather", label: "축제를 골라 오늘 날씨 확인하기", icon: CloudSun },
] as const;
type QuickQuestion = (typeof QUICK_QUESTIONS)[number];
type FestivalQuestion = "route" | "crowd" | "weather";

function festivalQuestion(kind: FestivalQuestion, name = "선택한 축제"): string {
  if (kind === "route") return `${name}에서 귀가하는 경로를 알려줘.`;
  if (kind === "crowd") return `${name} 주변의 현재 혼잡도를 알려줘.`;
  return `${name} 주변의 오늘 날씨를 알려줘.`;
}

function festivalIdFromPage() {
  return new URLSearchParams(window.location.search).get("festival_id") || undefined;
}

async function findNamedFestival(question: string, signal: AbortSignal): Promise<string | undefined> {
  const name = question.match(/^([\p{L}\p{N} ()·-]{2,40}?(?:축제|페스티벌|마켓))(?=$|\s|에서|로|에|은|는|을|를|[?.!])/u)?.[1];
  if (!name) return;
  const compare = (value: string) => value.normalize("NFC").replace(/\s+/g, "").toLowerCase();
  try {
    const result = await listFestivals({ q: name, page_size: 20 }, signal);
    const matches = result.items.filter((festival) => compare(festival.name) === compare(name));
    if (result.total <= result.items.length && matches.length === 1) return matches[0].festival_id;
  } catch {
    // If the festival cannot be verified, let the user select it in the return form.
  }
}

const CAPABILITIES = [
  "내 상황에 맞는 축제 추천",
  "동행 모집글·동행방 연결",
  "교통·귀가 경로 안내",
  "축제 일정·장소·유의사항 요약",
] as const;

export function AssistantHub() {
  const router = useRouter();
  const [question, setQuestion] = useState("");
  const [destination, setDestination] = useState("");
  const [quickKind, setQuickKind] = useState<FestivalQuestion | null>(null);
  const [entryFestivalId, setEntryFestivalId] = useState<string>();
  const [selectedFestival, setSelectedFestival] = useState<SelectedFestival | null>(null);
  const questionInput = useRef<HTMLInputElement>(null);
  const destinationInput = useRef<HTMLInputElement>(null);
  const [turns, setTurns] = useState<ConversationTurn[]>([]);
  const activeRequest = useRef<AbortController | null>(null);
  const conversationAccess = useRef<AssistantConversation | undefined>(undefined);
  const routeRequestId = useRef<string | undefined>(undefined);
  const [returnAction, setReturnAction] = useState<ReturnAction>();
  const homeConversationKey = useRef<string | undefined>(undefined);
  const nextTurnId = useRef(0);
  const composer = useRef<HTMLFormElement | null>(null);
  const pendingReply = useRef<HTMLDivElement | null>(null);
  const conversationEnd = useRef<HTMLDivElement | null>(null);
  const running = turns.some((turn) => turn.status === "running");
  const latestTurn = turns[turns.length - 1];
  const departureDestination = returnAction?.needsFestival ? returnAction.destination : undefined;
  const needsFestival = quickKind !== null && !selectedFestival && !entryFestivalId;
  const needsDestination = quickKind === "route" && !destination.trim();

  useEffect(() => () => activeRequest.current?.abort(), []);
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("from") !== "home") return;
    const previousKey = window.history.state?.noldagaHomeAssistant as string | undefined;
    const key = previousKey ?? `${Date.now()}-${++homeConversationSequence}`;
    if (!previousKey) {
      window.history.replaceState({ ...window.history.state, noldagaHomeAssistant: key }, "");
    }
    homeConversationKey.current = key;

    const saved = homeConversations.get(key);
    if (!saved) return;
    conversationAccess.current = saved.conversation;
    routeRequestId.current = saved.routeId;
    nextTurnId.current = saved.turns.at(-1)?.id ?? 0;
    setTurns(saved.turns);
    setReturnAction(saved.returnAction);
    setSelectedFestival(saved.selectedFestival);
  }, []);

  useEffect(() => {
    const key = homeConversationKey.current;
    if (!key || running || turns.length === 0) return;
    // Keep the conversation in memory. Browser history stores only a reference to it.
    homeConversations.set(key, {
      turns,
      conversation: conversationAccess.current,
      routeId: routeRequestId.current,
      returnAction,
      selectedFestival,
    });
    if (homeConversations.size > 8) {
      const oldestKey = homeConversations.keys().next().value;
      if (oldestKey !== undefined) homeConversations.delete(oldestKey);
    }
  }, [returnAction, running, selectedFestival, turns]);
  useEffect(() => {
    if (quickKind === "route" && (selectedFestival || entryFestivalId)) {
      destinationInput.current?.focus();
    }
  }, [quickKind, selectedFestival, entryFestivalId]);
  useLayoutEffect(() => {
    const target = pendingReply.current ?? conversationEnd.current;
    if (!target) return;
    const composerHeight = composer.current?.getBoundingClientRect().height ?? 0;
    target.style.scrollMarginBottom = `${composerHeight + 12}px`;
    target.scrollIntoView?.({ block: "end", behavior: "instant" });
  }, [latestTurn]);

  async function runQuery(
    rawQuestion: string,
    routeContext: AssistantRouteContext | null = routeRequestId.current
      ? { route_request_id: routeRequestId.current }
      : null,
    retryTurnId?: number,
    festivalOverride?: SelectedFestival,
  ) {
    const message = rawQuestion.trim();
    if (!message || activeRequest.current) return;

    if (routeContext?.destination) {
      routeRequestId.current = undefined;
      setReturnAction(undefined);
    }

    const controller = new AbortController();
    const turnId = retryTurnId ?? ++nextTurnId.current;
    activeRequest.current = controller;
    setQuestion("");
    setTurns((current) => retryTurnId === undefined
      ? [...current, { id: turnId, status: "running", question: message }]
      : current.map((turn) => turn.id === turnId
        ? { id: turnId, status: "running", question: message }
        : turn));

    try {
      const festival = festivalOverride ?? selectedFestival;
      const festivalId = festival?.festival_id ?? festivalIdFromPage();
      const answer = await askAssistant(
        message,
        festivalId,
        controller.signal,
        conversationAccess.current,
        routeContext ?? undefined,
      );
      if (controller.signal.aborted) return;
      conversationAccess.current = answer.conversation;
      const nextRouteId = answer.routeRequestId ?? answer.route?.id;
      const returnDestination = routeContext?.destination?.query ?? answer.inferredDestination;
      let originName = festival?.festival_id === (answer.routeFestivalId ?? festivalId) ? festival?.name : undefined;
      if (!originName && answer.routeFestivalId) {
        try {
          const detail = await getFestivalDetail(answer.routeFestivalId, controller.signal);
          if (controller.signal.aborted) return;
          originName = detail.name?.trim() || undefined;
        } catch {
          if (controller.signal.aborted) return;
          // Keep the route available when its optional display name cannot be loaded.
        }
      }
      const changedRoute = nextRouteId && nextRouteId !== routeRequestId.current;
      if (returnDestination || nextRouteId) {
        routeRequestId.current = nextRouteId;
      }
      if (answer.route) {
        try {
          storeRouteAccess(answer.route);
          const routeId = answer.route.id;
          setReturnAction(previous => {
            const saved = previous?.routeLabels?.routeId === routeId ? previous.routeLabels : undefined;
            return { href: `/routes/return?${new URLSearchParams({ id: routeId })}`, routeLabels: {
              routeId, originName: originName ?? saved?.originName,
              destinationName: returnDestination ?? saved?.destinationName,
            } };
          });
        } catch {
          setReturnAction({ href: "/routes/return?direction=return" });
        }
      } else {
        const params = new URLSearchParams({ direction: "return" });
        const knownFestival = answer.routeFestivalId ?? festivalId;
        const namedFestival = !knownFestival && !nextRouteId
          ? await findNamedFestival(message, controller.signal)
          : undefined;
        const returnFestival = knownFestival ?? namedFestival;
        if (controller.signal.aborted) return;
        if (returnFestival) params.set("festivalId", returnFestival);
        const autoRequest = returnFestival && returnDestination
          ? { id: createRouteRequestId(), festivalId: returnFestival, destination: returnDestination, originName }
          : undefined;
        const action = { href: `/routes/return?${params}`, destination: returnDestination, needsFestival: !returnFestival, autoRequest };
        setReturnAction((previous) =>
          returnDestination || changedRoute || namedFestival ? action : previous ?? action,
        );
      }
      const { text, sources } = answer;
      setTurns((current) => current.map((turn) => turn.id === turnId
        ? { id: turnId, status: "succeeded", question: message, answer: { text, sources } }
        : turn));
    } catch (error) {
      if (controller.signal.aborted) return;
      setTurns((current) => current.map((turn) => turn.id === turnId
        ? {
            id: turnId,
            status: "failed",
            routeContext,
            question: message,
            message: error instanceof Error ? error.message : "질문을 처리하지 못했어요.",
          }
        : turn));
    } finally {
      if (activeRequest.current === controller) activeRequest.current = null;
    }
  }

  const sendHomeQuestion = useEffectEvent(() => {
    if (new URLSearchParams(window.location.search).get("from") !== "home") return;
    const message = takeHomeAssistantQuestion();
    if (message) void runQuery(message);
  });

  useEffect(() => {
    // Let the initial effect cleanup run before consuming the one-time question in Strict Mode.
    const timer = window.setTimeout(() => sendHomeQuestion(), 0);
    return () => window.clearTimeout(timer);
  }, []);

  function chooseDepartureFestival(festival: SelectedFestival, returnDestination: string) {
    setSelectedFestival(festival);
    void runQuery(
      `${festival.name}에서 ${returnDestination}까지 귀가하는 경로를 알려줘.`,
      { destination: { type: "place", query: returnDestination } },
      undefined,
      festival,
    );
  }

  function chooseExample({ kind, label }: QuickQuestion) {
    if (kind === "route" || kind === "crowd" || kind === "weather") {
      const festivalId = festivalIdFromPage();
      setEntryFestivalId(festivalId);
      setQuickKind(kind);
      setQuestion(festivalQuestion(kind, selectedFestival?.name));
      if (kind !== "route") setDestination("");
      if (selectedFestival || festivalId) {
        (kind === "route" ? destinationInput : questionInput).current?.focus();
      }
    } else {
      setQuickKind(null);
      setSelectedFestival(null);
      setDestination("");
      setQuestion(label);
      questionInput.current?.focus();
    }
  }

  function selectExampleFestival(festival: SelectedFestival) {
    setSelectedFestival(festival);
    if (!quickKind) return;
    setQuestion(festivalQuestion(quickKind, festival.name));
    (quickKind === "route" ? destinationInput : questionInput).current?.focus();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (needsFestival || needsDestination || activeRequest.current) return;

    const query = destination.trim();
    let message = question.trim();
    if (query) {
      if (quickKind === "route" && message === festivalQuestion("route", selectedFestival?.name)) {
        message = `${selectedFestival?.name ?? "선택한 축제"}에서 ${query}까지 귀가하는 경로를 알려줘.`;
      }
      void runQuery(message || "귀가 경로를 알려주세요.", {
        destination: { type: "place", query },
      });
      setDestination("");
    } else {
      void runQuery(question, quickKind ? null : undefined);
    }
    setQuickKind(null);
  }

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-3xl flex-col bg-surface">
      <header className="flex h-[72px] shrink-0 items-center justify-between border-b border-line-light px-4 md:px-6">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => router.back()}
            aria-label="이전 화면으로 돌아가기"
            className="grid h-10 w-10 place-items-center rounded-full text-ink transition-colors hover:bg-surface-soft hover:text-brand"
          >
            <ArrowLeft size={22} aria-hidden="true" />
          </button>
          <Link href="/" aria-label="놀다가 홈">
            <BrandLogo className="h-9 w-auto md:h-10" priority />
          </Link>
        </div>
      </header>

      <main className="flex-1 px-5 pb-[calc(10rem+var(--safe-area-bottom))] pt-7 md:px-10 md:pt-10">
        <BoardingAnswer />
        <section className="relative overflow-hidden rounded-panel bg-gradient-to-br from-surface via-surface to-brand-soft/75 px-1 pb-5">
          <div className="relative z-10 max-w-[520px]">
            <h1 className="text-[30px] font-black tracking-[-0.045em] text-ink md:text-4xl">
              <span className="text-brand">AI</span>에게 물어보세요!
            </h1>
            <p className="mt-2 text-sm font-medium leading-6 text-ink/75 md:text-base">
              축제 추천부터 동행 찾기, 귀가 방법까지<br className="sm:hidden" /> 놀다가 AI가 한 번에 도와드려요.
            </p>
          </div>
          <div className="absolute -right-2 top-0 grid h-28 w-28 place-items-center rounded-full bg-brand-soft/80 text-brand md:right-6 md:h-32 md:w-32">
            <Bot size={68} strokeWidth={1.7} aria-hidden="true" />
            <Sparkles className="absolute -left-1 top-3 h-7 w-7" aria-hidden="true" />
          </div>
        </section>

        {turns.length > 0 ? (
          <section aria-live="polite" className="mt-7 space-y-4">
            {turns.map((turn) => (
              <div key={turn.id} className="space-y-4">
                <div className="ml-auto max-w-[88%] rounded-[22px] rounded-br-md bg-brand-soft px-4 py-3 text-sm font-semibold leading-6 text-ink">
                  {turn.question}
                </div>
                <div
                  ref={turn === latestTurn && turn.status === "running" ? pendingReply : undefined}
                  className="flex items-start gap-2.5"
                >
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-brand text-surface">
                    <Bot size={20} aria-hidden="true" />
                  </span>
                  <div className="max-w-[88%] rounded-[22px] rounded-tl-md bg-surface-muted px-4 py-3 text-sm leading-6 text-ink">
                    {turn.status === "running" ? (
                      <p role="status" className="font-semibold text-ink/70">답변을 준비하고 있어요…</p>
                    ) : turn.status === "succeeded" ? (
                      <>
                        <AssistantAnswerContent text={turn.answer.text} />
                        <AssistantSources sources={turn.answer.sources} />
                      </>
                    ) : (
                      <div>
                        <p role="alert">{turn.message}</p>
                        <button
                          type="button"
                          onClick={() => void runQuery(turn.question, turn.routeContext, turn.id)}
                          className="mt-2 font-bold text-brand"
                        >
                          다시 물어보기
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ))}

            {latestTurn?.status === "succeeded" && departureDestination && (
              <div className="rounded-card border border-line-light px-3 py-2">
                <p className="text-sm font-semibold">출발할 축제를 선택해 주세요.</p>
                <FestivalPicker festival={null} loading={false} error={null}
                  onChange={(festival) => chooseDepartureFestival(festival, departureDestination)} />
              </div>
            )}
            {latestTurn?.status === "succeeded" ? (
              <div className="grid grid-cols-3 gap-2 pt-3">
                <Link href="/festivals" className="assistant-action-link">
                  <CalendarDays size={20} aria-hidden="true" />
                  축제 보기
                </Link>
                <Link href="/companions" className="assistant-action-link">
                  <Users size={20} aria-hidden="true" />
                  동행 찾기
                </Link>
                <Link
                  href={returnAction?.href ?? "/routes/return?direction=return"}
                  onClick={(event) => {
                    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                    if (returnAction?.routeLabels) rememberAssistantRouteLabels(returnAction.routeLabels);
                    const request = returnAction?.autoRequest;
                    if (!request || !returnAction) return;
                    try {
                      rememberAssistantReturn(request);
                    } catch {
                      return;
                    }
                    event.preventDefault();
                    router.push(`${returnAction.href}&assistantRequest=${encodeURIComponent(request.id)}`);
                  }}
                  onNavigate={() => {
                    if (returnAction?.destination) {
                      rememberChatReturnDestination(returnAction.href, returnAction.destination);
                    }
                  }}
                  prefetch={false}
                  className="assistant-action-link"
                >
                  <Route size={20} aria-hidden="true" />
                  귀가 보기
                </Link>
              </div>
            ) : null}
            <div ref={conversationEnd} aria-hidden="true" />
          </section>
        ) : (
          <>
            <section className="mt-7">
              <h2 className="text-xl font-black tracking-[-0.03em] text-ink">이런 질문을 많이 해요 👀</h2>
              <div className="mt-3 grid grid-cols-2 gap-2">
                {QUICK_QUESTIONS.map((example) => {
                  const { label, kind, icon: Icon } = example;
                  return <button
                    key={kind}
                    type="button"
                    onClick={() => chooseExample(example)}
                    className="flex min-h-14 items-center gap-2.5 rounded-card bg-gradient-to-r from-brand-soft/75 to-surface-soft/55 px-3 text-left text-[13px] font-bold leading-5 text-ink transition-transform hover:-translate-y-0.5"
                  >
                    <Icon className="h-6 w-6 shrink-0 text-brand" strokeWidth={2.3} aria-hidden="true" />
                    {label}
                  </button>;
                })}
              </div>
              {quickKind && (
                <div className="mt-3 rounded-card border border-line-light px-3 py-2">
                  <p className="text-sm font-semibold text-ink" role="status">
                    {needsFestival ? (quickKind === "route" ? "먼저 출발할 축제를 선택해 주세요." : "먼저 질문할 축제를 선택해 주세요.")
                      : needsDestination ? "아래에서 귀가 목적지를 입력해 주세요."
                      : "아래 질문을 확인한 뒤 전송해 주세요."}
                  </p>
                  {(!entryFestivalId || selectedFestival) && (
                    <FestivalPicker festival={selectedFestival} loading={false} error={null} onChange={selectExampleFestival} />
                  )}
                  {quickKind === "route" && (
                    <label className="mt-3 flex flex-col gap-1.5 text-sm font-medium text-ink">
                      귀가 목적지
                      <input
                        ref={destinationInput}
                        value={destination}
                        onChange={(event) => setDestination(event.target.value)}
                        disabled={running}
                        maxLength={100}
                        placeholder="예: 서울역"
                        className="min-w-0 rounded-input bg-surface-muted px-3 py-2"
                      />
                    </label>
                  )}
                </div>
              )}
            </section>

            <section className="mt-7 overflow-hidden rounded-card-lg bg-gradient-to-br from-surface-soft to-brand-soft px-5 py-5">
              <h2 className="flex items-center gap-2 text-lg font-black text-ink">
                <Sparkles className="h-6 w-6 fill-brand text-brand" aria-hidden="true" />
                <span><span className="text-brand">AI 검색</span>으로 이렇게 도와드려요!</span>
              </h2>
              <ul className="mt-3 space-y-2.5">
                {CAPABILITIES.map((item) => (
                  <li key={item} className="flex items-center gap-2.5 text-sm font-bold text-ink">
                    <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-brand text-surface">✓</span>
                    {item}
                  </li>
                ))}
              </ul>
            </section>
          </>
        )}
      </main>

      <form
        ref={composer}
        onSubmit={submit}
        className="assistant-chat-composer fixed inset-x-0 bottom-0 z-20 mx-auto grid grid-cols-[auto_1fr_auto] items-center gap-2 border-t border-line-light bg-surface/95 px-4 pb-[calc(14px+var(--safe-area-bottom))] pt-3 backdrop-blur md:px-8"
      >
        <MessageCircleHeart className="h-6 w-6 shrink-0 text-brand" aria-hidden="true" />
        <input
          ref={questionInput}
          value={question}
          onChange={(event) => {
            setQuestion(event.target.value);
            if (!event.target.value.trim()) setQuickKind(null);
          }}
          disabled={running}
          maxLength={500}
          aria-label="AI 질문 입력"
          placeholder="추가로 궁금한 점을 물어보세요!"
          className="h-12 min-w-0 flex-1 rounded-input bg-surface-muted px-4 text-sm font-medium text-ink outline-none ring-brand/30 placeholder:text-muted focus:ring-2"
        />
        <button
          type="submit"
          disabled={running || needsFestival || needsDestination || (!question.trim() && !destination.trim())}
          aria-label="AI에게 질문하기"
          className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-brand text-surface transition-opacity disabled:opacity-40"
        >
          <ArrowUp size={20} aria-hidden="true" />
        </button>
      </form>
    </div>
  );
}
