"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import Image from "next/image";
import { ArrowDownUp, House, LoaderCircle, MapPinned } from "lucide-react";
import { KakaoMap } from "@/components/KakaoMap";
import { TabPageHero } from "@/components/TabPageHero";
import { ApiError } from "@/lib/api/client";
import { takeBoardingView } from "./boardingReturn";
import { takeChatReturnDestination } from "./chatReturnDestination";
import { getFestivalDetail } from "@/features/festivals/detail/api";
import { MOCK_SCENARIOS, readRouteAccess, storeRouteAccess, submitRoute, type FailedRoute, type MockScenario, type ReadyRoute, type RouteAccess, type ReturnRouteRequest, type RouteDirection, type RouteStatus } from "./api";
import type { SelectedFestival } from "./FestivalPicker";
import { pollRoute } from "./pollRoute";
import { RETURN_FORM_ID, ReturnRouteForm, type RouteInputs } from "./ReturnRouteForm";
import { OfficialRouteGuidance } from "./OfficialRouteGuidance";
import { rememberAssistantRouteLabels } from "./assistantRouteLabels";
import { ReturnRouteResults, RouteNotices } from "./ReturnRouteResults";
import { clearAssistantReturn, createRouteRequestId, readAssistantReturn, RETURN_ROUTE_RESET_EVENT } from "./returnRouteNavigation";

const DEFAULT_RETURN_FESTIVAL_ID = "fst_01M835BMB1QD1DFYQEN3GR8FVK";

type ViewState =
  | { kind: "input" }
  | { kind: "pending" }
  | { kind: "ready"; route: ReadyRoute; fromLink: boolean; restoredCandidate?: string }
  | { kind: "failed"; message: string; notices?: string[]; retry?: "submit" | "input" | RouteAccess };

function isFailedRoute(response: RouteStatus): response is FailedRoute {
  return (
    response.route_status === "unavailable" ||
    response.route_status === "timed_out" ||
    response.route_status === "rejected"
  );
}

function failedRouteState(
  response: FailedRoute,
  retry: "submit" | "input" | RouteAccess,
): ViewState {
  const fallback = response.route_status === "timed_out"
    ? "경로를 찾는 시간이 초과됐어요."
    : response.route_status === "rejected"
      ? "경로 요청을 처리할 수 없어요."
      : "경로 정보를 가져오지 못했어요.";
  return {
    kind: "failed",
    message: response.error?.message || fallback,
    notices: response.notices,
    retry,
  };
}

function outcome(result: Awaited<ReturnType<typeof pollRoute>>, fromLink: boolean, access: RouteAccess): ViewState {
  if (result.type === "unconfirmed") {
    return { kind: "failed", message: "지금은 확인할 수 없어요", notices: result.notices, retry: access };
  }

  const { response } = result;
  if (response.route_status === "ready") return { kind: "ready", route: response, fromLink };

  if (isFailedRoute(response)) {
    return failedRouteState(response, fromLink ? "input" : "submit");
  }
  return {
    kind: "failed",
    message: "경로 상태를 아직 확인하지 못했어요.",
    notices: response.notices,
    retry: access,
  };
}

function requestError(error: unknown, retry: "submit" | RouteAccess): ViewState {
  if (error instanceof ApiError) {
    const overloaded = error.status === 503 && error.code === "ROUTE_OVERLOADED";
    return {
      kind: "failed",
      message: overloaded ? "요청이 많아요. 잠시 뒤 다시 시도해 주세요" : error.message,
      retry: overloaded || error.retryable ? retry : undefined,
    };
  }
  return { kind: "failed", message: "경로를 불러오지 못했어요.", retry };
}

async function lookupRoute(access: RouteAccess, signal: AbortSignal, fromLink: boolean, direction: RouteDirection, delay?: number): Promise<ViewState> {
  try {
    return outcome(await pollRoute(access, signal, delay, direction), fromLink, access);
  } catch (error) {
    return requestError(error, access);
  }
}

async function submitAndResolve(
  direction: RouteDirection,
  body: ReturnRouteRequest,
  scenario: MockScenario,
  signal: AbortSignal,
): Promise<ViewState> {
  try {
    const submitted = await submitRoute(direction, body, scenario, signal);
    signal.throwIfAborted();
    if (submitted.route_status === "ready") return { kind: "ready", route: submitted, fromLink: false };
    if (isFailedRoute(submitted)) return failedRouteState(submitted, "submit");

    const access = { id: submitted.route_request_id, token: submitted.route_access_token };
    if (direction === "return") {
      try { storeRouteAccess(access); } catch { /* Lookup still works for this request. */ }
    }
    return lookupRoute(access, signal, false, direction, submitted.retry_after_s);
  } catch (error) {
    return requestError(error, "submit");
  }
}

function ReturnRouteHero({ direction }: { direction: RouteDirection }) {
  return (
    <div className="px-4 pb-3 pt-4">
      <TabPageHero
        title={
          <span className="flex items-center gap-2">
            {direction === "return" ? <House size={22} className="shrink-0 text-brand" aria-hidden="true" /> : null}
            <span>{direction === "visit" ? <>축제 <span className="text-brand">즐기러 가기!</span></> : <>집으로 <span className="text-brand">가는 길!</span></>}</span>
          </span>
        }
        subtitle={direction === "visit" ? "설레는 축제의 시작, 가는 길도 편하게 찾아보세요." : "축제의 마지막 귀갓길까지 함께해요."}
        aside={
          <div className="relative h-14 w-[104px]" aria-hidden="true">
            <Image
              src="/brand/return-hero-compact.png"
              alt=""
              fill
              sizes="104px"
              className="object-cover object-center"
            />
          </div>
        }
      />
    </div>
  );
}

function FestivalMapPreview({ festival }: { festival: SelectedFestival | null }) {
  if (festival?.lat != null && festival.lng != null) {
    const center = { lat: festival.lat, lng: festival.lng };
    return (
      <KakaoMap
        center={center}
        markers={[{ ...center, title: festival.venue_name || festival.name }]}
        className="h-52 w-full shadow-sm md:h-[300px]"
      />
    );
  }

  return (
    <div className="flex h-52 flex-col items-center justify-center gap-2 rounded-card border border-line-light bg-gradient-to-br from-surface-soft/75 via-surface to-surface-muted/70 px-4 text-center text-xs font-medium text-muted shadow-sm md:h-[300px]">
      <MapPinned size={24} className="text-brand" aria-hidden="true" />
      {festival ? "지도에 표시할 축제 위치가 없어요." : "축제를 선택하면 지도에서 위치를 볼 수 있어요."}
    </div>
  );
}

export function ReturnRouteView({
  festivalId, routeId, initialDirection, assistantRequestId,
}: {
  festivalId?: string;
  routeId?: string;
  initialDirection?: RouteDirection;
  assistantRequestId?: string;
}) {
  const initialFestivalId = festivalId ?? (routeId ? undefined : DEFAULT_RETURN_FESTIVAL_ID);
  const [festival, setFestival] = useState<SelectedFestival | null>(null);
  const [festivalLoading, setFestivalLoading] = useState(Boolean(initialFestivalId));
  const [festivalError, setFestivalError] = useState<string | null>(null);
  const [inputs, setInputs] = useState<RouteInputs>({ originType: "festival", customOriginText: "", originText: "", destination: "" });
  const [direction, setDirection] = useState<RouteDirection>(initialDirection ?? (routeId ? "return" : "visit"));
  const [scenario, setScenario] = useState<MockScenario>("");
  const [travelMode, setTravelMode] = useState<"car" | "transit">("transit");
  const [state, setState] = useState<ViewState>(routeId || assistantRequestId ? { kind: "pending" } : { kind: "input" });
  const activeRequest = useRef<AbortController | null>(null);
  const festivalRequest = useRef<AbortController | null>(null);

  const showMockTools = process.env.NEXT_PUBLIC_SHOW_MOCK_TOOLS === "1";
  const pending = state.kind === "pending";
  const [lookingUp, setLookingUp] = useState(Boolean(routeId || assistantRequestId));
  const canPrefillFromChat = !routeId && !assistantRequestId && initialDirection === "return";

  useEffect(() => {
    if (!initialFestivalId) return;

    const controller = new AbortController();
    festivalRequest.current = controller;
    const { signal } = controller;

    function loadFestival(id: string) {
      void getFestivalDetail(id, signal)
        .then((selected) => { if (!signal.aborted) setFestival(selected); })
        .catch((error: unknown) => {
          if (!signal.aborted) {
            setFestivalError(error instanceof ApiError ? error.message : "선택한 축제를 불러오지 못했어요.");
          }
        })
        .finally(() => { if (!signal.aborted) setFestivalLoading(false); });
    }

    if (canPrefillFromChat) {
      // Consume only after the Strict Mode setup/cleanup cycle has settled.
      queueMicrotask(() => {
        if (signal.aborted) return;
        const destination = takeChatReturnDestination();
        if (destination) {
          setInputs((previous) => ({ ...previous, destination, originText: destination }));
        }
        const id = destination ? festivalId : initialFestivalId;
        if (id) loadFestival(id);
        else setFestivalLoading(false);
      });
    } else {
      loadFestival(initialFestivalId);
    }

    return () => controller.abort();
  }, [canPrefillFromChat, festivalId, initialFestivalId]);

  const routeAccess = useRef<RouteAccess | undefined>(undefined);

  useEffect(() => {
    const restored = takeBoardingView();
    if (!assistantRequestId && restored && (!routeId || restored.route.route_request_id === routeId)) {
      let active = true;
      queueMicrotask(() => {
        if (!active) return;
        setState({kind:"ready", route:restored.route, fromLink:restored.fromLink, restoredCandidate:restored.candidate});
        setLookingUp(false);
      });
      return () => { active = false; };
    }
    const previous = routeAccess.current;
    const access = readRouteAccess(routeId) ?? (previous?.id === routeId ? previous : undefined);
    routeAccess.current = access;
    const controller = new AbortController();
    activeRequest.current = controller;

    if (routeId) {
      const result = access
        ? lookupRoute(access, controller.signal, true, "return", 0)
        : Promise.resolve<ViewState>({ kind: "failed", message: "경로를 불러오지 못했어요.", retry: "input" });
      void result.then((next) => { if (!controller.signal.aborted) setState(next); });
    } else if (assistantRequestId) {
      const request = readAssistantReturn(assistantRequestId, festivalId);
      if (!request) {
        queueMicrotask(() => {
          if (controller.signal.aborted) return;
          setLookingUp(false);
          setState({ kind: "input" });
        });
      } else {
        const { signal } = controller;
        queueMicrotask(() => {
          if (signal.aborted) return;
          setInputs((previous) => ({ ...previous, destination: request.destination }));
          void submitAndResolve("return", {
            request_id: request.id,
            festival_id: request.festivalId,
            origin: { type: "festival" },
            destination: { type: "place", query: request.destination },
            route_preference: "fastest",
            travel_mode: "transit",
            departure: "now",
          }, "", signal).then((next) => {
            if (!signal.aborted) {
              if (next.kind === "ready") rememberAssistantRouteLabels({
                routeId: next.route.route_request_id, originName: request.originName, destinationName: request.destination,
              });
              clearAssistantReturn(request.id);
              setLookingUp(false);
              setState(next);
            }
          });
        });
      }
    }

    return () => activeRequest.current?.abort();
  }, [assistantRequestId, festivalId, routeId]);

  async function retryLookup(access: RouteAccess) {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const { signal } = controller;
    setState({ kind: "pending" });
    const next = await lookupRoute(access, signal, lookingUp, direction, 0);
    if (!signal.aborted) setState(next);
  }

  function showInput() {
    activeRequest.current?.abort();
    activeRequest.current = null;
    setLookingUp(false);
    setState({ kind: "input" });
  }

  function changeDirection(next: RouteDirection) {
    if (next === direction) return;
    showInput();
    setDirection(next);
  }

  useEffect(() => {
    const reset = () => { showInput(); setDirection("visit"); };
    window.addEventListener(RETURN_ROUTE_RESET_EVENT, reset);
    return () => window.removeEventListener(RETURN_ROUTE_RESET_EVENT, reset);
  }, []);

  async function findRoute(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || festivalLoading) return;

    const destination = inputs.destination.trim();
    const origin = inputs.originText.trim();
    const returnOrigin = inputs.customOriginText.trim();
    if (!festival || (direction === "return" ? !destination || (inputs.originType === "place" && !returnOrigin) : !origin)) {
      const message = !festival ? "축제를 검색해 선택해 주세요." : "출발지와 도착지를 확인해 주세요.";
      setState({ kind: "failed", message });
      return;
    }

    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const { signal } = controller;
    setState({ kind: "pending" });

    const next = await submitAndResolve(direction, {
      request_id: createRouteRequestId(),
      festival_id: festival.festival_id,
      origin: direction === "visit" ? { type: "place", query: origin } : inputs.originType === "place" ? { type: "place", query: returnOrigin } : { type: "festival" },
      destination: direction === "visit" ? { type: "festival" } : { type: "place", query: destination },
      route_preference: "fastest",
      travel_mode: travelMode,
      departure: "now",
    }, showMockTools ? scenario : "", signal);
    if (!signal.aborted) setState(next);
  }

  return (
    <div className="pb-4">
      <ReturnRouteHero direction={direction} />
      {state.kind === "ready" ? (
        <div className="mx-4 mb-3 flex justify-end">
          <button type="button" onClick={() => changeDirection(direction === "visit" ? "return" : "visit")}
            className="inline-flex items-center gap-1 rounded-chip border border-brand/30 bg-surface px-3 py-2 text-xs font-bold text-brand">
            <ArrowDownUp size={15} aria-hidden="true" /> 방향 바꾸기
          </button>
        </div>
      ) : null}
      {state.kind === "ready" ? (
        <ReturnRouteResults restoredCandidate={state.restoredCandidate} key={state.route.route_request_id} route={state.route} fromLink={state.fromLink} onEdit={showInput} />
      ) : (
        <div className="space-y-3 px-4">
          {!lookingUp ? (
            <>
            <label className="flex items-center gap-3 text-sm font-bold">
              이동 수단
              <select aria-label="이동 수단" value={travelMode} disabled={pending}
                onChange={(event) => setTravelMode(event.target.value as "car" | "transit")}
                className="rounded-xl border border-line-light bg-surface px-3 py-2">
                <option value="car">자동차 · 카카오 길찾기</option>
                <option value="transit">대중교통</option>
              </select>
            </label>
            <ReturnRouteForm
              direction={direction}
              onDirectionChange={changeDirection}
              inputs={inputs}
              onInputChange={(patch) => setInputs((previous) => ({ ...previous, ...patch }))}
              festival={festival}
              festivalLoading={festivalLoading}
              festivalError={festivalError}
              onFestivalChange={(selection) => {
                festivalRequest.current?.abort();
                setFestival(selection);
                setFestivalLoading(false);
                setFestivalError(null);
              }}
              pending={pending}
              onSubmit={findRoute}
            />
            </>
          ) : null}
          {pending ? (
            <p role="status" className="flex items-center gap-2.5 rounded-card border border-brand/25 bg-surface-soft/65 px-4 py-3 text-sm font-semibold text-ink shadow-sm">
              <LoaderCircle size={19} className="shrink-0 animate-spin text-brand motion-reduce:animate-none" aria-hidden="true" />
              경로를 찾고 있어요. 아직 확정된 경로가 아니에요
            </p>
          ) : null}
          {state.kind === "failed" ? (
            <div className="space-y-2 rounded-card border border-brand/35 bg-surface-soft px-4 py-3.5 shadow-sm">
              <h2 className="text-sm font-bold text-ink">{direction === "return" ? "귀가 경로 확인 불가" : "방문 경로 확인 불가"}</h2>
              <p role="alert" className="text-sm text-ink">{state.message}</p>
              <OfficialRouteGuidance />
              <RouteNotices notices={state.notices?.filter((notice) => notice.trim() !== state.message.trim())} />
              {state.retry ? (
                <button
                  form={state.retry === "submit" ? RETURN_FORM_ID : undefined}
                  type={state.retry === "submit" ? "submit" : "button"}
                  disabled={state.retry === "submit" && festivalLoading}
                  onClick={() => {
                    if (state.retry === "input") showInput();
                    else if (typeof state.retry === "object") void retryLookup(state.retry);
                  }}
                  className="rounded-chip bg-brand px-3.5 py-1.5 text-xs font-bold text-surface shadow-sm disabled:opacity-60"
                >
                  {state.retry === "input" ? "새 경로 찾기" : "다시 시도"}
                </button>
              ) : null}
              <button type="button" onClick={showInput}
                className="ml-2 rounded-chip border border-brand/30 bg-surface px-3.5 py-1.5 text-xs font-bold text-brand">
                입력 수정
              </button>
            </div>
          ) : null}
          {!lookingUp ? <FestivalMapPreview festival={festival} /> : null}
        </div>
      )}

      {showMockTools ? (
        <label className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-card border border-line-light bg-surface px-3 py-2 text-xs font-semibold text-muted">
          시나리오
          <select
            value={scenario}
            disabled={pending}
            onChange={(event) => setScenario(MOCK_SCENARIOS.find(({ value }) => value === event.target.value)?.value ?? "")}
            className="rounded-lg border border-line-light bg-bg px-2 py-1 text-ink focus-visible:outline-brand"
          >
            {MOCK_SCENARIOS.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
      ) : null}
    </div>
  );
}
