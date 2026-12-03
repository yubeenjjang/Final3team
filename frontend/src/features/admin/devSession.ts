// Public development-only credentials for the presentation UI, never API credentials.
export const DEV_ADMIN_EMAIL = "admin@noldaga.local";
export const DEV_ADMIN_PASSWORD = "Noldaga123!";
const KEY = "noldaga.admin_demo";
export function getDevAdminSession(demoEnabled: boolean) {
  return demoEnabled && typeof window !== "undefined" && window.sessionStorage.getItem(KEY) === "active";
}
export function startDevAdminSession(demoEnabled: boolean) {
  if (demoEnabled) window.sessionStorage.setItem(KEY, "active");
}
export function clearDevAdminSession() {
  window.sessionStorage.removeItem(KEY);
}
