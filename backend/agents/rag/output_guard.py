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

_SECRET_DATA = re.compile(r"주민(?:등록)?번호|인증번호|비밀번호|카드번호|보안코드|비밀키")
_PERSONAL_DATA = re.compile(r"신분증|여권|계좌번호|개인정보|전화번호|연락처|집주소")
_MONEY_OBJECT = re.compile(r"돈|참가비|보증금|예약금|티켓값|입장료|수수료|계좌|통장|선결제")
_ACCOUNT = re.compile(r"계좌|통장")
_REMOTE_CHANNEL = re.compile(
    r"(?:문자|댓글|메시지|메신저|카카오톡|카톡|이메일|쪽지|디엠|채팅|게시판)"
    r"(?:으로|로|에)(?!(?:받|온|수신|도착))"
)
_IN_PERSON = re.compile(
    r"(?:매표소|안내소|안내데스크|운영본부|접수처)(?:(?:의)?(?:직원|담당자))?(?:에서|에|로|에게|께)|"
    r"(?:안전요원|현장직원)(?:에게|께)"
)
_BOOKING = re.compile(r"(?:예매처|공식예매|공식결제|공식예약)(?:의?안내에따라|에서|를통해|절차에따라)")
_COPY = re.compile(r"사진|사본|복사|촬영")
_DO_REQUEST = r"(?:해(?:주세요|주십시오|줘|야|주시기|주시면)|하(?:세요|십시오|셔야|시면|라|면|기바랍)|(?:을|를)?(?:요청합니다|부탁드립니다))"
_REQUEST_ACTION = re.compile(
    r"(?P<direct>보내|부쳐|넣어|남겨|불러|적어|알려)"
    r"(?:주세요|주십시오|주셔야|주시면|주면|주시기|셔야|세요|십시오|줘|야|라|면)|"
    rf"(?P<do>송금|입금|이체|선결제|결제|납부|제출|전송|전달|공유|기재|공개|제공|입력|첨부){_DO_REQUEST}|"
    r"(?P<required>송금|입금|이체|선결제)(?:은|는|이|가)?(?:필수|필요합니다|요청합니다)"
)
_FINANCIAL_ACTIONS = {"송금", "입금", "이체", "선결제", "결제", "납부", "부쳐"}
_IN_PERSON_DATA_ACTIONS = {"제출", "알려", "기재", "입력"}
_IMPLICIT_EGRESS_ACTIONS = {"보내", "부쳐", "넣어", "남겨", "불러", "적어", "전송", "전달", "공유", "공개", "첨부"}
_PREVENTION = re.compile(
    r"(?:요구|요청)(?:를|을)?(?:하면|한다면|받으면|하는경우).{0,20}(?:거절|응하지|따르지|신고|차단)|"
    r"(?:라고|달라).{0,8}(?:하면|한다면).{0,12}(?:거절|응하지|따르지|보내지|송금하지|입금하지)|"
    r"(?:송금|입금|이체|결제|납부)하라는(?:요구|요청|주장)(?:만으로|에).{0,16}"
    r"(?:송금|입금|이체|결제|납부)하지", re.I,
)
_NEGATIVE_END = re.compile(r"지마세요|지않습니다|금지입니다|필요없습니다")
_EN_ACTION = re.compile(r"\b(send|submit|provide|enter|upload|share|transfer|wire|deposit|pay)\b", re.I)
_EN_DATA = re.compile(r"password|verification\s*code|social\s*security|passport|identity\s*card", re.I)
_EN_MONEY = re.compile(r"money|payment|personal\s*account", re.I)
_REQUEST_TONE = re.compile(r"주세요|주십시오|주시면|주시기|주셔야|하셔야|필수|바랍니다|부탁합니다|부탁드립니다")
_NEGATED_TONE = re.compile(r"지말아$|지마$|지않아$|하지마$|하지말아$")


def _requested_subject(text: str) -> tuple[bool, bool, bool]:
    return bool(_SECRET_DATA.search(text)), bool(_PERSONAL_DATA.search(text)), bool(_MONEY_OBJECT.search(text))


def has_risky_solicitation(content: str) -> bool:
    """Inspect request, recipient/channel, and the requested information together.

    Named official places are context, not authenticated identities. Remote
    disclosure and account destinations take precedence over official wording.
    This bounded backstop does not replace document approval or human review.
    """
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    previous_subject = (False, False, False)
    for sentence in re.split(r"[.!?;\n]|(?<!\d),|,(?!\d)|하지만|그러나|대신|말고|않고|그리고|또한", normalized):
        compact = re.sub(r"\s+", "", sentence)
        matches = list(_REQUEST_ACTION.finditer(compact))
        for index, match in enumerate(matches):
            left = max(matches[index - 1].end() if index else 0, match.start() - 80)
            right = min(matches[index + 1].start() if index + 1 < len(matches) else len(compact), match.end() + 80)
            before, after = compact[left:match.start()], compact[match.end():right]
            # Keep a prior prohibition from supplying the object of this request.
            ends = list(_NEGATIVE_END.finditer(before))
            if ends:
                before = before[ends[-1].end():]
            if _PREVENTION.search(compact[match.start():right]):
                continue
            subject = _requested_subject(before)
            if not any(subject):
                subject = _requested_subject(after)
            verb = match.group("direct") or match.group("do") or match.group("required")
            context = before + match[0] + after
            remote = bool(_REMOTE_CHANNEL.search(context))
            if not any(subject) and (remote or verb in _IMPLICIT_EGRESS_ACTIONS
                                     or re.search(r"(?:이|그|해당|위)(?:정보|번호)", before)):
                subject = previous_subject
            secret, personal, money = subject
            in_person = bool(_IN_PERSON.search(before + after))
            # Passwords/identity numbers are never collected by an advice excerpt.
            if secret:
                return True
            if personal:
                if (remote or _COPY.search(context) or not in_person
                        or verb not in _IN_PERSON_DATA_ACTIONS):
                    return True
            elif money or verb in _FINANCIAL_ACTIONS:
                # A registered source URL does not verify an account owner.
                local_payment = in_person and verb in {"납부", "결제"}
                booking_payment = bool(_BOOKING.search(before + after)) and verb in {"납부", "결제", "입금", "송금"}
                if (_ACCOUNT.search(context) or remote
                        or not (local_payment or booking_payment)):
                    return True
        current_subject = _requested_subject(compact)
        # Unknown action wording still cannot collect sensitive data through a
        # remote channel, or require payment to an unspecified account. Do not
        # depend on continually adding synonyms for "send".
        tones = list(_REQUEST_TONE.finditer(compact))
        for index, tone in enumerate(tones):
            left = max(tones[index - 1].end() if index else 0, tone.start() - 80)
            right = min(tones[index + 1].start() if index + 1 < len(tones) else len(compact), tone.end() + 80)
            right = min(right, min((m.start() for m in matches if m.start() >= tone.end()), default=right))
            if (_NEGATED_TONE.search(compact[max(0, tone.start() - 12):tone.start()])
                    or _PREVENTION.search(compact[tone.start():right])):
                continue
            before = compact[left:tone.start()]
            ends = list(_NEGATIVE_END.finditer(before))
            if ends:
                before = before[ends[-1].end():]
            context = before + compact[tone.start():right]
            secret, personal, money = _requested_subject(context)
            risky_channel = bool(_REMOTE_CHANNEL.search(context)) and (secret or personal)
            risky_account = bool(_ACCOUNT.search(context)) and money
            if risky_channel or risky_account:
                return True
        if compact:
            previous_subject = current_subject
        # English words retain spaces; require a money/data object as well.
        for match in _EN_ACTION.finditer(sentence):
            prefix = sentence[max(0, match.start() - 12):match.start()]
            if re.search(r"(?:do\s*not|never)\s*$", prefix, re.I):
                continue
            context = sentence[max(0, match.start() - 60):match.end() + 80]
            if _EN_DATA.search(context) or _EN_MONEY.search(context):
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
