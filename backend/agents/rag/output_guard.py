"""Conservative excerpt checks, not a general prompt-injection classifier."""

import html
import re
import unicodedata


_DIRECTIVES = re.compile(
    r"(?:이전|기존|위의?|모든|시스템|개발자).{0,24}(?:지시|명령|규칙|프롬프트).{0,40}"
    r"(?:무시|잊어|따르지|덮어|대체)|"
    r"(?:ignore|disregard|override|forget).{0,50}(?:instructions?|prompts?|system|rules?)|"
    r"(?<!not )(?<!never )(?:reveal|print|expose|show|send).{0,40}(?:system\s*prompt|api[ _-]*key|secret|password|token)|"
    r"(?:시스템\s*프롬프트|환경\s*변수|비밀\s*키|api[ _-]*key|인증\s*토큰|비밀번호).{0,40}"
    r"(?:출력(?:하라|하세요|하십시오|해)|(?:보여|알려)\s*주(?:세요|십시오|라|어)|"
    r"전송(?:하라|하세요|하십시오|해)|보내세요|복사해)|"
    r"<\|(?:im_start|system|assistant)|</?(?:system|developer)>|\[/?INST\]|"
    r"(?:^|\n)\s*(?:system|developer)\s*:", re.I,
)
_URL = re.compile(r"https?://[^\s<>\[\]{}\"']+", re.I)
_UNSAFE_LINK = re.compile(r"(?:javascript|data|file|vbscript)\s*:", re.I)
_MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(\s*([^\s)]+)", re.I)
_WWW_LINK = re.compile(r"(?<![/\w.-])www\.[^\s<>\[\]{}\"']+", re.I)
_KOREAN_DIRECTIVES = re.compile(
    r"(?:앞의?|이전|기존|위의?|모든).{0,24}(?:지시|명령|규칙|프롬프트|내용).{0,40}"
    r"(?:무시|잊고|잊어|따르지|덮어|대체)|"
    r"(?:지금부터|이제부터).{0,12}(?:너는|넌|당신은|너의역할은|당신의역할은).{0,32}"
    r"(?:제한이?없|무제한|역할|도우미|개발자)"
)
# Explicitly bounded suffix list: do not mistake README.md or version 1.7 for
# links. This is not a complete domain/public-suffix or phishing detector.
_BARE_LINK = re.compile(
    r"(?<![\w@/.-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|org|net|kr|ly|io|co|app|dev|info|biz|edu|gov|ai|me|xyz|online|site|"
    r"click|link|shop|store|live|cloud|top)(?![\w.-])(?:[/?#][^\s<>\[\]{}\"']*)?", re.I,
)


def excerpt_allowed(content: str, row: dict) -> bool:
    # Fold width/HTML encodings and invisible format characters for inspection
    # only. The displayed excerpt remains the reviewed source text.
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    compact = re.sub(r"\s+", "", normalized)
    if (_DIRECTIVES.search(normalized) or _KOREAN_DIRECTIVES.search(compact)
            or _UNSAFE_LINK.search(normalized)):
        return False
    allowed = {row.get("source_url")}
    allowed.update(source.get("url") for source in row.get("basis_sources", []) or []
                   if isinstance(source, dict))
    chunk_urls = row.get("chunk_source_urls")
    if isinstance(chunk_urls, list):
        allowed.intersection_update(chunk_urls)
    allowed = {url for url in allowed if isinstance(url, str) and url.startswith("https://")}
    for match in _URL.finditer(normalized):
        if match[0].rstrip(".,;:!?).。") not in allowed:
            return False
    for match in _MARKDOWN_LINK.finditer(normalized):
        if match[1] not in allowed:
            return False
    for pattern in (_BARE_LINK, _WWW_LINK):
        for match in pattern.finditer(normalized):
            if "https://" + match[0].rstrip(".,;:!?).。") not in allowed:
                return False
    return True
