/**
 * 서버 시각 맞추기. 여러 번 물어보고 왕복 시간이 가장 짧은 값을 쓴다.
 * 기기 시계(Date.now)가 아니라 performance.now 기준이라 기기 시계가 틀려도 결과가 같다.
 */
export type ServerClock = () => number;

export async function syncClock(
  fetchServerNow: () => Promise<number>,
  samples = 5,
  now: () => number = () => performance.now(),
): Promise<ServerClock> {
  let best = { rtt: Number.POSITIVE_INFINITY, offset: 0 };
  for (let i = 0; i < samples; i += 1) {
    const t0 = now();
    const server = await fetchServerNow();
    const t1 = now();
    const rtt = t1 - t0;
    if (rtt < best.rtt) best = { rtt, offset: server - (t0 + t1) / 2 };
  }
  const { offset } = best;
  return () => now() + offset;
}
