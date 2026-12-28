let pending: { href: string; destination: string; expiresAt: number } | undefined;
let timer: number | undefined;

function clear() {
  pending = undefined;
  window.clearTimeout(timer);
  window.removeEventListener("pagehide", clear);
}

export function rememberChatReturnDestination(href: string, destination: string) {
  clear();
  const lifetime = 60_000;
  pending = { href, destination, expiresAt: Date.now() + lifetime };
  timer = window.setTimeout(clear, lifetime);
  window.addEventListener("pagehide", clear);
}

export function takeChatReturnDestination(): string | undefined {
  const item = pending;
  if (!item) return;
  clear();
  if (item.href === window.location.pathname + window.location.search && Date.now() < item.expiresAt) {
    return item.destination;
  }
}
