export const RETURN_ROUTE_RESET_EVENT = "noldaga:return-route-reset";

export function requestReturnRouteReset() {
  window.dispatchEvent(new Event(RETURN_ROUTE_RESET_EVENT));
}
