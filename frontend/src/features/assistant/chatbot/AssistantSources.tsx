import type { AssistantSource } from "./api";

export function AssistantSources({ sources }: { sources?: AssistantSource[] }) {
  if (!sources?.length) return null;

  return (
    <section aria-label="참고 출처" className="mt-2 border-t border-line-light pt-2 text-xs leading-5 text-ink/75">
      <h3 className="font-bold text-ink">참고 출처</h3>
      <ul className="mt-1 space-y-1.5">
        {sources.map(({ id, title, publisher, author, url, checkedAt, edition, references, licenseAttribution }) => (
          <li key={id}>
            {edition && (
              <p className="mb-1 font-semibold text-ink">
                개최 회차 · {edition.title}{edition.number ? ` 제${edition.number}회` : ""}
                {" · "}{edition.startsOn}{edition.endsOn && edition.endsOn !== edition.startsOn
                  ? ` ~ ${edition.endsOn}` : ""}
              </p>
            )}
            {url && !references?.length ? (
              <a href={url} target="_blank" rel="noopener noreferrer" className="font-semibold text-brand underline">
                {title}
              </a>
            ) : (
              <span className="font-semibold text-ink">{title}</span>
            )}
            <div>
              {[
                author === "team" ? "놀다가 운영팀 작성" : author === "source" ? "출처 기관 작성" : undefined,
                publisher,
                checkedAt && !references?.length ? `확인일 ${checkedAt}` : undefined,
              ].filter(Boolean).join(" · ")}
            </div>
            {licenseAttribution && (
              <div aria-label="저작권 및 이용 조건" className="mt-1">
                <p>권리자 · {licenseAttribution.rightsHolder}</p>
                <p>
                  라이선스 · <a href={licenseAttribution.url} target="_blank" rel="noopener noreferrer"
                    className="font-semibold text-brand underline">{licenseAttribution.name}</a>
                </p>
                <p>{licenseAttribution.adaptationNotice}</p>
              </div>
            )}
            {references && references.length > 0 && (
              <ul className="mt-1 list-disc space-y-1 pl-4">
                {references.map((reference) => (
                  <li key={reference.url}>
                    <a href={reference.url} target="_blank" rel="noopener noreferrer" className="font-semibold text-brand underline">
                      {reference.title}
                    </a>
                    <span>
                      {reference.publisher && ` · ${reference.publisher}`}
                      {reference.checkedAt && ` · 확인일 ${reference.checkedAt}`}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
