import type { FormEvent } from "react";
import { ArrowDownUp, ChevronDown, Clock, House, MapPin, Route } from "lucide-react";
import { FestivalPicker, type SelectedFestival } from "./FestivalPicker";
import type { RouteDirection } from "./api";

export const RETURN_FORM_ID = "return-route-form";

export interface RouteInputs {
  originType: "festival" | "place";
  customOriginText: string;
  originText: string;
  destination: string;
}

interface ReturnRouteFormProps {
  direction: RouteDirection;
  onDirectionChange: (direction: RouteDirection) => void;
  inputs: RouteInputs;
  onInputChange: (patch: Partial<RouteInputs>) => void;
  festival: SelectedFestival | null;
  festivalLoading: boolean;
  festivalError: string | null;
  onFestivalChange: (festival: SelectedFestival) => void;
  pending: boolean;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}

const PLACE_INPUT_CLASS =
  "w-full bg-transparent py-0.5 text-base font-bold text-ink outline-none placeholder:font-medium placeholder:text-muted focus-visible:underline focus-visible:decoration-brand focus-visible:underline-offset-4";

export function ReturnRouteForm({
  direction, onDirectionChange, inputs, onInputChange, festival, festivalLoading,
  festivalError, onFestivalChange, pending, onSubmit,
}: ReturnRouteFormProps) {
  return (
    <form id={RETURN_FORM_ID} onSubmit={onSubmit} className="space-y-3">
      <fieldset disabled={pending} className="min-w-0 space-y-3">
        <div className="divide-y divide-line-light rounded-card border border-line-light bg-surface px-3.5 shadow-md">
          <FestivalPicker festival={festival} loading={festivalLoading} error={festivalError} onChange={onFestivalChange} />
          <div className="flex items-center gap-3 py-2.5">
            <MapPin size={20} className="ml-0.5 shrink-0 text-brand" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <span className="block text-xs font-medium text-muted">출발지</span>
              {direction === "visit" ? (
                <input
                  type="text" aria-label="출발 장소" placeholder="집, 회사 등 출발 장소 입력"
                  value={inputs.originText}
                  onChange={(event) => onInputChange({ originText: event.target.value, destination: event.target.value })}
                  maxLength={100} required className={PLACE_INPUT_CLASS}
                />
              ) : (
                <>
                  <div className="relative">
                    <select
                      aria-label="귀가 출발지 유형" value={inputs.originType}
                      onChange={(event) => onInputChange({ originType: event.target.value === "place" ? "place" : "festival" })}
                      className="w-full appearance-none bg-transparent py-0.5 pr-7 text-sm font-extrabold text-ink focus-visible:outline-brand"
                    >
                      <option value="festival">축제 장소</option>
                      <option value="place">직접 입력</option>
                    </select>
                    <ChevronDown size={18} className="pointer-events-none absolute right-0 top-0.5 text-muted" aria-hidden="true" />
                  </div>
                  {inputs.originType === "place" ? (
                    <input
                      type="text" aria-label="귀가 출발 장소" placeholder="출발할 장소 입력"
                      value={inputs.customOriginText}
                      onChange={(event) => onInputChange({ customOriginText: event.target.value })}
                      maxLength={100} required className={PLACE_INPUT_CLASS}
                    />
                  ) : festival?.venue_name ? <p className="truncate text-xs text-muted">{festival.venue_name}</p> : null}
                </>
              )}
            </div>
          </div>
          <div className="flex justify-center py-1">
            <button
              type="button" aria-label="출발지와 도착지 바꾸기"
              onClick={() => onDirectionChange(direction === "visit" ? "return" : "visit")}
              className="grid min-h-11 min-w-11 place-items-center rounded-full border border-brand/30 bg-surface-soft text-brand transition-colors hover:bg-brand hover:text-white"
            >
              <ArrowDownUp size={19} aria-hidden="true" />
            </button>
          </div>
          <div className="flex items-center gap-3 py-2.5">
            {direction === "visit" ? <MapPin size={20} className="ml-0.5 shrink-0 text-brand" aria-hidden="true" /> : <House size={20} className="ml-0.5 shrink-0 text-brand" aria-hidden="true" />}
            <div className="min-w-0 flex-1">
              <span className="block text-xs font-medium text-muted">도착지</span>
              {direction === "return" ? (
                <input
                  type="text" aria-label="도착지" placeholder="집 또는 목적지 입력"
                  value={inputs.destination}
                  onChange={(event) => onInputChange({ destination: event.target.value, originText: event.target.value })}
                  maxLength={100} required className={PLACE_INPUT_CLASS}
                />
              ) : (
                <>
                  <p className="truncate text-sm font-extrabold text-ink">{festival?.name || "축제를 선택해 주세요"}</p>
                  {festival?.venue_name ? <p className="truncate text-xs text-muted">{festival.venue_name}</p> : null}
                </>
              )}
            </div>
          </div>
          <div className="flex min-h-10 items-center gap-3 py-2.5 text-sm font-bold text-ink">
            <Clock size={19} className="ml-0.5 shrink-0 text-brand" aria-hidden="true" />지금 출발
          </div>
        </div>
        <button
          type="submit" disabled={festivalLoading}
          className="flex min-h-12 w-full items-center justify-center gap-2 rounded-chip bg-brand px-4 py-2.5 text-base font-extrabold text-surface shadow-md transition-opacity hover:opacity-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:opacity-60"
        >
          <Route size={20} aria-hidden="true" /> {direction === "visit" ? "축제 가는 길 찾기" : "집으로 가는 길 찾기"}
        </button>
      </fieldset>
    </form>
  );
}
