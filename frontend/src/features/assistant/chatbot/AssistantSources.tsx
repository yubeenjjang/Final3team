import type { AssistantSource } from "./api";

export function AssistantSources({ sources }: { sources?: AssistantSource[] }) {
  if (!sources?.length) return null;

  return (
    <section aria-label="참고 출처" className="mt-2 border-t border-line-light pt-2 text-xs leading-5 text-ink/75">
      <h3 className="font-bold text-ink">참고 출처</h3>
      <ul className="mt-1 space-y-1.5">
        {sources.map(({ id, title, publisher, author, url, checkedAt }) => (
          <li key={id}>
            {url ? (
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
                checkedAt ? `확인일 ${checkedAt}` : undefined,
              ].filter(Boolean).join(" · ")}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
