"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api/client";

// Strip empty list markers, never hyphens in names or negative temperatures.
export function cleanAnswer(text: string): string {
  return text.split("\n").filter(line => !/^\s*[-*•]\s*$/.test(line)).join("\n").trim();
}
function unbullet(line: string) {
  return line.trim().replace(/^[-*•]\s+/, "").replace(/\*\*(.*?)\*\*/g, "$1");
}
function exactName(value: string) { return value.normalize("NFC").replace(/\s+/g, " ").trim(); }

function FestivalLink({ name, period }: { name: string; period: string }) {
  const [match, setMatch] = useState<{ name: string; period: string; id: string }>();
  useEffect(() => {
    const dates = period.match(/\d{4}-\d{2}-\d{2}/g);
    if (!dates?.length) return;
    const controller = new AbortController();
    void apiGet<{ items: { name: string; festival_id: string; start_date?: string | null; end_date?: string | null }[] }>("/festivals", {
      query: { q: name, page_size: 10 }, signal: controller.signal,
    }).then(result => {
      const matches = result.items.filter(item => exactName(item.name) === exactName(name)
        && item.start_date === dates[0] && (!dates[1] || item.end_date === dates[1])
        && /^fst_[0-9A-Za-z]{6,26}$/.test(item.festival_id));
      if (!controller.signal.aborted && matches.length === 1) setMatch({ name, period, id: matches[0].festival_id });
    }).catch(() => { /* The answer stays readable if no unique festival can be verified. */ });
    return () => controller.abort();
  }, [name, period]);
  return match?.name === name && match.period === period ? <Link href={`/festivals/${match.id}`} className="mt-3 inline-block font-semibold text-brand underline underline-offset-4"
    aria-label={`${name} 축제 상세 보기`}>축제 상세 보기 →</Link> : null;
}

// Unstructured answers cannot safely combine multiple places or forecast dates.
function hasMultipleWeatherDates(text: string): boolean {
  const dates = new Set<string>();
  const years = new Set<string>();
  for (const pattern of [/(\d{4})[-./]\s*(\d{1,2})[-./]\s*(\d{1,2})/g,
    /(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일/g,
    /()\b(\d{1,2})\/(\d{1,2})\b/g]) {
    for (const match of text.matchAll(pattern)) {
      const month = Number(match[2]), day = Number(match[3]);
      if (month >= 1 && month <= 12 && day >= 1 && day <= 31) {
        dates.add(`${month}-${day}`);
        if (match[1]) years.add(match[1]);
      }
    }
  }
  const relativeDays = new Set(text.match(/오늘|내일|모레/g));
  const dayLabels = new Set([...text.matchAll(/(?<!\d)(\d{1,2})일/g)].map(match => Number(match[1])));
  return dates.size > 1 || years.size > 1 || relativeDays.size > 1 || dayLabels.size > 1;
}

export function AssistantAnswerContent({ text }: { text: string }) {
  const cleaned = cleanAnswer(text);
  const lines = cleaned.split("\n");
  const forecast = lines.map((line, index) => ({ index, match: unbullet(line).match(/^(\d{1,2})시(?:\s*[:：])\s*(-?\d+(?:\.\d+)?)\s*(?:℃|°C|도)\s*[,·]\s*(.+)$/i) }))
    .filter(item => item.match && Number(item.match[1]) <= 23);
  const current = lines.findIndex(line => /^현재\s*기온\s*[:：]/.test(unbullet(line)));
  const rain = lines.findIndex(line => /^강수량\s*[:：]/.test(unbullet(line)));
  const currentCount = lines.reduce((count, line) => count + (unbullet(line).match(/현재\s*기온/g)?.length ?? 0), 0);
  const hours = forecast.map(item => Number(item.match![1]));
  const ambiguousWeather = currentCount > 1 || hasMultipleWeatherDates(cleaned)
    || forecast.some((item, i) => i > 0 && (hours[i] <= hours[i - 1]
      || lines.slice(forecast[i - 1].index + 1, item.index).some(line => line.trim())));
  if (/날씨/.test(cleaned) && forecast.length > 0 && ambiguousWeather) {
    return <p className="whitespace-pre-wrap break-words leading-relaxed">{cleaned}</p>;
  }
  if (/날씨/.test(cleaned) && current >= 0 && forecast.length) {
    const hidden = new Set([current, rain, ...forecast.map(item => item.index)]);
    return <section aria-label="날씨 안내" className="space-y-3">
      {lines.filter((line, i) => i < current && !hidden.has(i) && !/^예보\s*[:：]?$/.test(unbullet(line)) && line.trim())
        .map((line, i) => <p key={i} className="whitespace-pre-wrap break-words leading-relaxed">{unbullet(line)}</p>)}
      <div className="rounded-xl border border-line-light bg-white p-3">
        <p className="text-lg font-bold">{unbullet(lines[current])}</p>
        {rain >= 0 && <p className="mt-1 text-sm">{unbullet(lines[rain])}</p>}
      </div>
      <details className="group rounded-xl border border-line-light bg-white p-3">
        <summary className="cursor-pointer font-semibold text-brand"><span className="group-open:hidden">시간별 예보 보기</span><span className="hidden group-open:inline">시간별 예보 접기</span></summary>
        <table className="mt-3 w-full text-left text-sm">
          <caption className="sr-only">답변에 제공된 시간별 예보</caption>
          <thead><tr className="border-b border-line-light"><th scope="col" className="py-2">시간</th><th scope="col">기온</th><th scope="col">강수</th></tr></thead>
          <tbody>{forecast.map(({ index, match }) => <tr key={index} className="border-b border-line-light last:border-0">
            <th scope="row" className="py-2 font-normal">{match![1]}시</th><td>{match![2]}℃</td><td>{match![3]}</td>
          </tr>)}</tbody>
        </table>
      </details>
      {lines.filter((line, i) => i > current && !hidden.has(i) && !/^예보\s*[:：]?$/.test(unbullet(line)) && line.trim())
        .map((line, i) => <p key={i} className="whitespace-pre-wrap break-words leading-relaxed">{unbullet(line)}</p>)}
    </section>;
  }
  const starts = lines.flatMap((line, i) => /^\s*\d+[.)]\s+\S/.test(line) ? [i] : []);
  const cards = starts.map((start, index) => ({
    name: unbullet(lines[start].replace(/^\s*\d+[.)]\s+/, "")),
    body: lines.slice(start + 1, starts[index + 1] ?? lines.length).filter(line => line.trim()).map(unbullet),
  }));
  if (cards.length > 0 && cards.length <= 10 && cards.every(card =>
    card.body.some(line => /^기간\s*[:：]/.test(line)) && card.body.some(line => /^장소\s*[:：]/.test(line)))) {
    return <section aria-label="추천 축제 목록" className="space-y-3">
      {lines.slice(0, starts[0]).some(line => line.trim()) && <p className="whitespace-pre-wrap leading-relaxed">{lines.slice(0, starts[0]).join("\n").trim()}</p>}
      {cards.map((card, i) => <article key={i} className="rounded-xl border border-line-light bg-white p-3 sm:p-4">
        <h3 className="break-words font-bold">{card.name}</h3>
        <div className="mt-2 space-y-1 text-sm leading-relaxed">{card.body.map((line, j) => <p className="break-words" key={j}>{line}</p>)}</div>
        <FestivalLink name={card.name} period={card.body.find(line => /^기간\s*[:：]/.test(line)) ?? ""} />
      </article>)}
    </section>;
  }
  return <p className="whitespace-pre-wrap break-words leading-relaxed">{cleaned}</p>;
}
