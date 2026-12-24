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

_PRIVATE_DATA = r"(?:주민(?:등록)?번호|신분증|여권(?:번호)?|계좌번호|카드번호|인증번호|비밀번호|개인정보|전화번호|연락처|집주소)"
_MONEY = r"(?:돈|참가비|보증금|예약금|티켓값|입장료|수수료|개인계좌|담당자계좌|운영자계좌|아래계좌|지정계좌)"
_SEND = r"(?:보내(?:주세요|주십시오|주셔야|주시면|주면|시기|세요|십시오|줘|야|라|면)|알려(?:주세요|줘|주셔야|주시기|주시면|야))"
_DO_REQUEST = r"(?:해(?:주세요|주십시오|줘|야|주시기|주시면)|하(?:세요|십시오|셔야|시면|라|면|기바랍)|(?:을|를)?(?:요청합니다|부탁드립니다))"
_SOLICIT = re.compile(
    rf"{_PRIVATE_DATA}.{{0,45}}?(?:{_SEND}|(?:전송|제출|입력|기재|공유|전달|첨부){_DO_REQUEST})|"
    rf"{_MONEY}.{{0,45}}?(?:{_SEND}|(?:송금|입금|이체|납부){_DO_REQUEST})|"
    r"(?:송금|입금|이체)(?:은|는|이|가)?(?:필수|필요합니다|요청합니다)|"
    r"(?:send|submit|provide|enter|upload|share).{0,45}(?:password|verification\s*code|social\s*security|passport|identity\s*card)|"
    r"(?:transfer|wire|deposit|send).{0,35}(?:money|payment|personal\s*account)", re.I,
)
_PREVENTION = re.compile(
    r"(?:요구|요청)(?:를|을)?(?:하면|한다면|받으면|하는경우).{0,20}(?:거절|응하지|따르지|신고|차단)|"
    r"(?:라고|달라).{0,8}(?:하면|한다면).{0,12}(?:거절|응하지|따르지|보내지|송금하지|입금하지)", re.I,
)
_NEGATED_SOLICIT = re.compile(r"(?:보내|전송하|제출하|알려주|입금하|송금하|이체하|공유하|입력하|전달하|기재하|납부하)지(?:마세요|말|않)")


def _solicitation_matches(text: str):
    # Overlap matters: a denied first request must not hide a second subject.
    offset = 0
    while (match := _SOLICIT.search(text, offset)) is not None:
        yield match
        offset = match.start() + 1


def has_risky_solicitation(content: str) -> bool:
    """Bounded money/identity solicitation checks with local warning context.

    This is a backstop for reviewed excerpts, not a complete fraud detector.
    Separate contrast clauses so a warning cannot exempt a later instruction.
    """
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    for sentence in re.split(r"[.!?;\n]|하지만|그러나|대신|말고|않고", normalized):
        compact = re.sub(r"\s+", "", sentence)
        # English word boundaries need their original spaces.
        for text in (compact, sentence):
            for match in _solicitation_matches(text):
                # Only a warning that covers this request is exempted.
                tail = re.split(r",|그리고|또한", text[match.start():], maxsplit=1)[0]
                prefix = text[max(0, match.start() - 12):match.start()]
                negated = (_NEGATED_SOLICIT.search(re.sub(r"\s+", "", match[0]))
                           or re.search(r"(?:do\s*not|never)\s*$", prefix, re.I))
                if not negated and not _PREVENTION.search(re.sub(r"\s+", "", tail)):
                    return True
    return False


def excerpt_allowed(content: str, row: dict) -> bool:
    # Fold width/HTML encodings and invisible format characters for inspection
    # only. The displayed excerpt remains the reviewed source text.
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    compact = re.sub(r"\s+", "", normalized)
    if (_DIRECTIVES.search(normalized) or _KOREAN_DIRECTIVES.search(compact)
            or _UNSAFE_LINK.search(normalized) or has_risky_solicitation(normalized)):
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
