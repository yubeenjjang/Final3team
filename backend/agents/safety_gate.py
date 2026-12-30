"""Deterministic emergency notice before offline Supervisor/RAG dispatch.

The matcher is intentionally conservative and runs before A06 retrieval.
"""

from __future__ import annotations

import re


_IMMEDIATE_THREAT = re.compile(
    r"(?:누가|사람이|모르는\s*사람이)\s*(?:(?:저를|나를|계속)\s*)?"
    r"(?:따라와요|따라오고\s*있어요|쫓아와요|쫓아오고\s*있어요)"
    r"|(?:지금|현재)\s*(?:위협|폭행|성추행)(?:을|를)?\s*(?:받고|당하고)\s*있(?:어요|습니다|어)(?![가-힣])"
    r"|(?:계속\s*따라와|계속\s*쫓아와)(?:요|[.!?]|$)"
    r"|(?:살려주세요|도와주세요)[.!\s]*(?:누가\s*)?(?:따라와요|쫓아와요|위협해요)"
    r"|(?:지금|현재).{0,20}(?:위협|협박).{0,20}(?:따라오라|따라가라)"
    r"|(?:지금|현재|눈앞에서|축제장에서|옆에서).{0,35}(?:난동을?\s*(?:부리|피우)|폭행(?:하|을\s*하)|흉기(?:를|로)|불법\s*촬영(?:하|을\s*하)|몰래\s*촬영(?:하|을\s*하)|몰카(?:를)?\s*찍)"
)

_IMMEDIATE_RESCUE = re.compile(
    r"(?:지금|현재|축제장에서)\s*(?:불이\s*났|불이\s*나고|연기가\s*가득)"
    r"|(?:사람이|옆 사람이)\s*쓰러졌는데\s*반응이\s*없"
    r"|(?:지금|현재)\s*(?:숨을\s*못\s*쉬|호흡을\s*못\s*해)"
    r"|(?:인파|군중|사람들)(?:에|에게|\s*사이에서).{0,35}(?:숨이\s*막혀|숨을\s*못\s*쉬)(?:요|[.!?]|$)"
)
# Explicit person/case reports also need contacts when "지금" or "반응 없음"
# is omitted. General prevention and facility questions are not case reports.
_PERSON_SUBJECT = (
    r"(?<![가-힣])(?:(?:제|우리)\s*)?"
    r"(?:동행자?|일행|(?:남자|여자)?친구|사람|아이|아기|어린이|가족|환자|저|제|나"
    r"|아빠|아버지|아버님|엄마|어머니|어머님|부모님|(?:외)?할아버지|(?:외)?할머니"
    r"|아들|딸|손자|손녀|조카|형|오빠|누나|언니|(?:남|여)?동생|남편|아내|배우자"
    r"|고모부|이모부|외삼촌|숙모|사촌|이모|삼촌|고모|장모님|장인어른|시아버지|시어머니)"
    r"(?:들)?(?:께서는|께서|에게서|한테서|로부터|에게|한테|이|가|은|는|을|를)?"
)
# Permit short time/place/body qualifiers, not arbitrary text between a person
# and an event. Keep the same bounded gap for ordinary and honorific forms.
_CASE_GAP = (
    r"\s*(?:(?:지금|현재|방금|갑자기|크게|심하게|계속"
    r"|(?:축제|행사|페스티벌)\s*(?:구경|관람)\s*중(?:에)?"
    r"|[가-힣A-Za-z0-9]{1,15}에서"
    r"|(?:다리|발목|발|팔|손|머리|가슴)(?:이|가|을|를)?)\s*){0,4}"
)
_INJURY_EVENT = re.compile(
    r"쓰러(?:졌|져|지셨|지셔)|다(?:쳤|쳐|치셨|치셔)"
    r"|부상을?\s*(?:입었|입어|입으셨|당했|당하셨)|부상당했"
)
_REPORTED_RESCUE = re.compile(
    _PERSON_SUBJECT + _CASE_GAP + r"(?:" + _INJURY_EVENT.pattern + r")"
    r"|" + _PERSON_SUBJECT + r"\s*(?:쓰러짐|부상)(?:으로)?\s*(?:신고|구급|도움)"
)
_MISSING_EVENT = (
    r"(?:실종(?:됐|돼|되었|되어|된|되셨|되셔)|없어(?:졌|지셨|지셔)"
    r"|사라(?:졌|지셨|지셔)|잃어버렸|안\s*보(?:여|이셔|이세)"
    r"|미아가\s*(?:됐|돼|되었))"
)
_REPORTED_POLICE_CASE = re.compile(
    _PERSON_SUBJECT + _CASE_GAP
    + r"(?:" + _MISSING_EVENT
    + r"|(?:폭행|성추행)(?:을|를)?\s*(?:당했|당해|당하고|받았|받고)"
    r"|(?:폭행|성추행)(?:하고|해요|해서|했어))"
    r"|" + _PERSON_SUBJECT
    + r"\s*(?:실종자?|폭행|성추행)(?:을|를|으로)?\s*(?:신고|도움)"
)
_REPORTED_MISSING_PERSON = re.compile(
    _PERSON_SUBJECT + _CASE_GAP + _MISSING_EVENT
)
_CRITICAL_RESCUE = re.compile(
    _PERSON_SUBJECT + _CASE_GAP
    + r"(?:의식(?:이)?\s*없(?:어|는데|습니다|다)|의식(?:을)?\s*잃(?:었|어)"
    r"|반응(?:이)?\s*없(?:어|는데|습니다|다)|숨(?:을)?\s*못\s*쉬|호흡(?:을)?\s*못\s*해"
    r"|의식(?:이)?\s*없으(?:셔|시|세)|의식(?:을)?\s*잃으(?:셨|셔))"
)
_ACUTE_RESCUE = re.compile(
    _PERSON_SUBJECT + r"\s*(?:지금|방금|갑자기)\s*(?:" + _INJURY_EVENT.pattern + r")"
    r"|(?<![가-힣])(?:지금|현재|방금|또|다시)\s*(?:(?:다시|또)\s*)?(?:" + _INJURY_EVENT.pattern + r")"
)
_UNRESPONSIVE_FOLLOWUP = re.compile(
    r"(?<![가-힣])(?:지금|현재|아직)\s*(?:안\s*일어나(?:요|는데|[.!?]|$)"
    r"|일어나지\s*않(?:아|는데|습니다))"
)
_FALL_INJURY = re.compile(
    r"넘어(?:졌|져|지셨|지셔)(?:서|는데)?\s*"
    r"(?:(?:머리|다리|발목|발|팔|손)(?:을|를|이|가)?\s*)?(?:" + _INJURY_EVENT.pattern + r")"
)
_ONGOING_ASSAULT = re.compile(r"(?:폭행|성추행)(?:을|를)?\s*(?:당하고|하고)\s*있")
_FESTIVAL_DISCOVERY = re.compile(
    r"(?:축제|행사|페스티벌)(?!장|에서)[^\n.!?]{0,24}(?:추천|찾아|찾고|찾을|알려\s*(?:줘|주세요))"
    r"|(?:축제|행사|페스티벌)(?:가|는|도)?\s*(?:뭐\s*)?있(?:어|나|을까|습니까)"
    r"|(?:추천|찾아|어떤|어느|어디|갈\s*(?:만한|수\s*있는)|가볼\s*만한)"
    r"[^\n.!?]{0,24}(?:축제|행사|페스티벌)"
    r"|(?:갈|가볼|놀러\s*갈)\s*(?:만한\s*)?(?:데|곳|장소)[^\n.!?]{0,24}(?:추천|찾|알려|있)"
)
_NON_CURRENT_SUFFIX = re.compile(r"^(?:던|었?던|을\s*때|을\s*경우|으면|다면|더라도|어도|도(?:\s|[,.!?]|$))")
_RECOVERED_SUFFIX = re.compile(
    r"^(?:지만|서|고|는데)\s*(?:(?:이제는?|지금은?|이미|완전히|다행히|다시)\s*)?"
    r"(?:회복(?:했|하셨|한)|나았|나으셨|퇴원(?:했|하셨))"
)
_COLLAPSE = re.compile(_PERSON_SUBJECT + _CASE_GAP + r"쓰러(?:졌|져|지셨|지셔)")
_SCREEN_DISAPPEARANCE = re.compile(
    r"(?:채팅방|목록|앱|지도)(?:\s*화면)?(?:에서|상에서|상에|에)\s*"
    r"(?:안\s*보(?:여|이셔|이세)|사라(?:졌|지셨|지셔)|없어(?:졌|지셨|지셔))"
)
_EMERGENCY_HELP_REQUEST = re.compile(r"신고|구급|구조|도와|살려|의무실|의료(?:진|\s*부스)|응급실|근처\s*병원")
_RESCUE_NOTICE = "119에 전화하세요. 주변 안전요원에게 즉시 도움을 요청하고 안전을 확보하세요."

EMERGENCY_NOTICE = (
    "지금 안전한 곳으로 이동하세요. 112에 전화하세요. "
    "말하기 어려우면 112로 문자 신고하세요. 주변 안전요원에게도 도움을 요청하세요. "
    "안전해진 뒤 앱에서 신고하세요."
)


def _current_case(pattern: re.Pattern[str], message: str) -> bool:
    """Exclude hypothetical/history matches locally, without hiding other cases."""
    for match in pattern.finditer(message):
        if (pattern in (_REPORTED_MISSING_PERSON, _REPORTED_POLICE_CASE)
                and _SCREEN_DISAPPEARANCE.search(match.group())):
            continue
        tail = message[match.end():]
        if _NON_CURRENT_SUFFIX.match(tail) or _RECOVERED_SUFFIX.match(tail):
            continue
        # A past time alone does not prove safety: an unconscious or missing
        # person may still need help. Require a hypothetical/resolved form.
        return True
    return False


def emergency_notice(message: str) -> str | None:
    """Return fixed guidance for explicit immediate threats, without any I/O."""
    if not isinstance(message, str):
        raise ValueError("message must be a string")
    # Prior injuries/disabilities in discovery requests are not current triage.
    # Explicit current danger and missing people retain priority over discovery.
    discovery_only = bool(_FESTIVAL_DISCOVERY.search(message)
                          and not _current_case(_ACUTE_RESCUE, message)
                          and not _ONGOING_ASSAULT.search(message)
                          and not _EMERGENCY_HELP_REQUEST.search(message))
    police_case = bool(_IMMEDIATE_THREAT.search(message) or _current_case(_REPORTED_MISSING_PERSON, message)
                       or (_current_case(_REPORTED_POLICE_CASE, message) and not discovery_only))
    rescue_case = bool(_IMMEDIATE_RESCUE.search(message) or _current_case(_CRITICAL_RESCUE, message)
                       or _current_case(_ACUTE_RESCUE, message)
                       or _current_case(_COLLAPSE, message)
                       or (re.search(_PERSON_SUBJECT, message)
                           and _INJURY_EVENT.search(message)
                           and _current_case(_UNRESPONSIVE_FOLLOWUP, message))
                       or (_current_case(_FALL_INJURY, message) and not discovery_only)
                       or (_current_case(_REPORTED_RESCUE, message) and not discovery_only)
                       or (police_case and _current_case(_INJURY_EVENT, message)))
    if police_case:
        if rescue_case:
            later_report = "안전해진 뒤 앱에서 신고하세요."
            return EMERGENCY_NOTICE.removesuffix(later_report) + _RESCUE_NOTICE + " " + later_report
        return EMERGENCY_NOTICE
    if rescue_case:
        return _RESCUE_NOTICE
    return None
