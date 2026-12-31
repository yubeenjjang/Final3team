"""Handwritten return-route questions, split before implementation.

For 읽음 the left column is the exact expected search term. For 그대로
the existing fallback must preserve the original message. Ordinary unrelated
questions (그대로/축제) must also stay out of the structured route handler.
Missing a place is measured separately from guessing a wrong place.
"""


from time import perf_counter

import pytest
from redis import Redis

from agents.conversation_memory import ConversationMemory
from agents.roles.supervisor import SupervisorAgent
from agents.user_handoff import classify_a06_message, departure_festival_name, prepare_user_handoff
from api.mocks.store import assistant_runs
from api.schemas.assistant import AssistantRequest
from api.services import mock_assistant
from api.services.assistant_destination import with_inferred_destination

from .test_assistant_internal_route import FakeRedis, QUERY


DEVELOPMENT_READ = """
강남역 | 구경 다 하고 강남역까지 어떻게 가?
서울역 | 서울역으로 귀가할래
서울역 | 서울역 가는 막차 있어?
신림역 | 신림역까지 막차 몇 시야?
수원역 | 축제 끝나고 수원역까지
서울역 | 서울역까지
서울역 | 지금 서울역으로
잠실역 | 행사 끝났으니 잠실역으로 가야 돼
왕십리역 | 다 봤는데 왕십리역 가는 길 알려줘
대림역 | 친구랑 대림역으로 갈게
광명역 | 언니랑 광명역까지 갈래요
군자역 | 엄마랑 군자역 가려고
합정역 | 일행하고 합정역까지 가야 돼요
미아역 | 가족이랑 미아역으로 돌아갈래
역삼역 | 이제 역삼역으로 귀가하려고요
신촌역 | 신촌역 가자
건대입구역 | 건대입구역까지 가고 싶은데
양재역 | 양재역으로 데려다줘
도봉산역 | 도봉산역까지 안내해 주세요
청량리역 | 청량리역으로 버스 타고 갈래
회기역 | 회기역까지 버스로 가고 싶어요
영등포역 | 영등포역에 지하철 타고 가야 해
노량진역 | 노량진역까지 택시로 가려면 어떻게 해?
이수역 | 지금 이수역 가는 방법 알려 주세요
남영역 | 걷다가 다 봤는데 남영역까지 어떻게 가?
용산역 | 축제에서 용산역까지 데려다 줘
영등포구청역 | 행사장에서 영등포구청역으로 가야돼
뚝섬역 | 도보로 뚝섬역 가는 길 좀 안내해줘
길음역 | 오늘 밤 길음역까지 막차 몇시에요
신설동역 | 신설동역에 가는 막차가 있나요?
효창공원앞역 | 효창공원앞역까지 막차 탈 수 있어요?
광화문역 | 광화문역 막차 아직 있어?
공덕역 | 공덕역으로 막차 타고 가려는데
아현역 | 아현역 가는 버스 막차 언제야
신당역 | 신당역 가는 지하철 막차 몇 시예요?
왕십리역 | 왕십리역으로 가는 막차 있나요
한성대입구역 | 한성대입구역까지 버스 막차 시간 알려줘
동대문역 | 동대문역으로 마지막 버스 몇 시야?
송파역 | 지금 송파역까지 막차 남았어
상봉역 | 상봉역에 가는 막차가 아직 있나
종로3가역 | 종로3가역까지 버스로 가려구요
을지로4가역 | 을지로4가역으루 어떻게 가요?
신용산역 | 신용산역으루 가는길 알려주세여
철산역 | 철산역까지어케가?
방배역 | 방배역으로가고싶어
대방역 | 대방역까지가야돼
종각역 | 종각역가는길알려줘
을지로3가역 | 을지로3가역까지막차있어?
마포역 | 마포역까지대려다줘
청담역 | 청담역으로어떡해가요
수락산역 | 수락산역으루귀가할래
신도림역 | 신도림역가려고요
홍대입구역 | 홍대입구역까지가고싶은데
신촌역 | 신촌역 가는길알려줘요
신림역 | 신림역으로 가는 길 좀 알려주세용
서울숲역 | 서울숲역 (까지) 어떻게 가?
공항시장역 | 공항시장역 까지 가야되는데
봉천역 | 봉천역 으로 갈래요!
고속터미널역 | 고속터미널역에는 어떻게 가요?
강변역 | 강변역으로는 어떻게 가나요?
문래역 | 문래역 까지요
선유도역 | 선유도역으로 가고 싶은데요
월드컵경기장역 | 월드컵경기장역 가려는데 어떻게 가?
홍대 | 홍대로 돌아가는 길 알려줘
수유동 | 수유동 가는 길 안내해 줘
온수동 | 온수동까지 어떻게 가면 돼?
연남동 | 연남동으로 갈게요
망원동 | 망원동까지 데려다주세요
부암동 | 행사 끝나고 부암동으로 귀가하려고
삼청동 | 삼청동으로 자전거 타고 가자
신사동 | 신사동으로 택시 타고 갈래요
송파구 | 송파구까지 가야 합니다
강남구 | 강남구로 귀가해야 돼
성동구 성수동 | 성동구 성수동에 어떻게 가?
서대문구 연희동 | 서대문구 연희동까지 가는 방법
부산 서면역 | 부산 서면역으로 가야 하나요?
서울 신촌역 | 서울 신촌역까지 기차로 가려는데
서울 시청 | 서울 시청까지 안내해줘
경기도 수원시 수원역 | 경기도 수원시 수원역으로 가는 길 좀
과천시 | 과천시로 돌아가고 싶어
일산 | 일산으로 귀가하고 싶어요
인천공항 | 인천공항까지 가려면 어떻게 해야 돼요?
김포공항 | 김포공항 가려면 어디로 가야 돼?
김해공항 | 김해공항으로 데려다 줄래요?
제주공항 | 제주공항까지 택시 탈래
청주공항 | 청주공항 가는 막차 있나요?
광주공항 | 마지막 공연 다 보고 광주공항까지 가야 돼
동서울터미널 | 지금 동서울터미널로 가려고 해요
서울고속버스터미널 | 서울고속버스터미널까지 가는 길
수원버스터미널 | 축제 마치고 수원버스터미널까지 가야 해
대전복합터미널 | 대전복합터미널로 돌아가려고요
광명종합터미널 | 광명종합터미널까지 안내 좀 해줘
민락동 | 민락동에 가고 싶은데 어케 가
세종로 | 세종로 가는 길
종로 | 종로로 돌아가려는데
대학로 | 대학로까지 어떻게 가요?
테헤란로 | 테헤란로 가는 길 알려 주세요
을지로 | 을지로 가야 돼요
충무로 | 충무로로 갈게
퇴계로 | 퇴계로까지 가자
세종대로 | 세종대로까지 안내해줘
목동로 | 목동로 가는 길 알려 줘
강변북로 | 강변북로까지 자동차로 갈래요
봉은사로 | 봉은사로까지 가려고 해
오목로 | 오목로 가고 싶어요
봉천로 | 봉천로로 어떻게 가?
마포대로 | 마포대로까지 가려면 어떻게 가요?
여의도 | 여의도로 귀가하고 싶어
해운대 | 해운대로 돌아가고 싶어
정자역 | 여기서 정자역으로 가려고 하는데
판교역 | 축제주소에서 판교역 갈게
이태원역 | 다 보고 나서 이태원역까지 어떻게 가
녹사평역 | 행사 끝나면 녹사평역으로 가야해
한남역 | 공연 끝났으니까 한남역으로 귀가할래요
오류동역 | 공연 다 봤는데 오류동역까지 어떻게 가?
신정역 | 공연 다 보고 신정역으로 갈래요
마곡나루역 | 사람 많아서 이제 마곡나루역으로 가려고
상수역 | 구경 다 했으니 상수역까지 도보로 어떻게 가요
대흥역 | 다 보고 대흥역까지 걸어서 어떻게 가요?
독산역 | 여기서 독산역까지 택시로 가는 방법
수색역 | 부모님이랑 막차로 수색역 가는 길
증산역 | 지금 혼자 증산역까지 지하철로 어떻게 가?
녹번역 | 둘이서 녹번역으로 가는 막차가 있을까요?
구파발역 | 축제 끝나고 친구랑 구파발역까지 막차 있엉?
연신내역 | 불꽃축제 다 보고 나니까 다리도 아프네. 이제 친구랑 연신내역까지 가는 길 알려줘요
남태령역 | 비는 그친 것 같고 공연도 끝났으니까 부모님이랑 남태령역까지 가야 하는데 어떻게 가요?
구로디지털단지역 | 짐 정리 다 하고 구로디지털단지역으로 갈게요
신대방역 | 오늘 밤에 신대방역까지 어떻게 가야 해?
장승배기역 | 가능하면 덜 붐비는 길로 장승배기역까지 안내해줘요
보라매역 | 보라매역으로 돌아가는 방법 좀 알려줘
도림천역 | 도림천역까지 가고 싶습니다
개봉역 | 개봉역에 가야겠어요
오목교역 | 오목교역 가는 길 좀 부탁해요
목동역 | 목동역까지 길 좀 알려줘
행신역 | 행신역까지 길안내 해줘
안양역 | 구경 다 하고 안양역까지오또케가
부천역 | 부천역까지 어떠케 가는지 알려줘
송내역 | 송내역으로 가려면 어케 해?
부평역 | 축제 끝나고 부평역까지 막차 끊겼어?
인천역 | 행사 이후 인천역 가는 방법 알려 줘
"""

DEVELOPMENT_GUIDE = """
우리 집까지 어떻게 가?
집으로 어떻게 가?
축제 끝나고 집 갈래
저 집에 가야 돼요
행사 다 봤는데 집에 가려구요
친구랑 우리집까지 데려다 줘
이제 집가야돼
집갈래
우리집 가자
집까지만 안내해 주세요
자취방으로 돌아가고 싶어
기숙사까지 귀가하려는데
숙소로 돌아가야 돼
호텔까지 돌아갈래요
여기서 퇴근하고 귀가할래
귀가할래요
귀가하려고
귀가하는 방법 알려 주세요
집 가고 싶은데
부모님이랑 집에 가려고 해요
여기서 집 가는 막차 있어?
축제 끝났으니 막차 타고 집 가야 돼
집에는 가야지
우리 동네까지 돌아가는 길 좀 알려줘
우리 아파트로 돌아가려고요
공연 끝나면 집으로 어떻게 돌아가
공항까지 돌아가고 싶어
버스터미널로 귀가할래
역으로 돌아가려는데
집 근처 역까지 안내해 줘
부산으로 귀가하려고
서울까지 돌아가려면 어떻게 해?
출구까지 가는 길 알려줘
정문으로 가는 길
저쪽으로 가는 길 좀 알려줘
버스로 귀가하고 싶어
지하철로 돌아가는 길 알려줘
택시 타고 집까지 가려면?
귀가 경로 추천해줘
축제 끝나고 경로 안내해줘
이제 돌아갈 길 좀 알려줘
기숙사로 어케 돌아가요
"""

DEVELOPMENT_KEEP = """
그대로/축제 | 이 축제 어떻게 가?
그대로 | 서울빛초롱축제 가는 길 알려줘
그대로 | 축제장으로 가는 막차 있어?
그대로 | 서울역에서 축제까지 어떻게 가?
그대로 | 행사장까지 데려다줘
그대로 | 서울역 근처 축제 뭐 있어?
그대로 | 서울역에서 열리는 행사 알려줘
그대로 | 저 축제는 몇 시까지 해?
그대로 | 불꽃축제 지금도 볼 수 있나요?
그대로 | 지금 거기 사람 많아?
그대로 | 축제 너무 붐벼요
그대로 | 잠실역 근처 축제 추천해줘
그대로 | 축제 주최가 어디야?
그대로 | 강남역 근처 갈 만한 행사 추천해줘
그대로 | 공덕역에서 축제장까지 버스로 가려면?
그대로 | 잠실역에서 송파역까지 어떻게 가?
그대로 | 대구역부터 동대구역까지 가는 길
그대로 | 집에서 합정역으로 가는 방법
그대로 | 공항에서 광명역까지 가고 싶어요
그대로 | 식당에서 종로3가역까지 어떻게 가나요
그대로 | 호텔서 신촌역까지 어떻게 가?
그대로 | 여의나루역서 잠실역으로 가는 길
그대로 | 서울역 출발 수원역 도착 경로 알려줘
그대로 | 오산역 경유해서 평택역으로 가는 길
그대로 | 서울역 들렀다가 청량리역으로 갈래
그대로 | 강남역 말고 잠실역까지 어떻게 가?
그대로 | 신촌역 말고 다른 역 가는 막차는?
그대로 | 역삼역으로 안 갈래
그대로 | 수원역으로 가고 싶지 않아
그대로 | 광명역으로 가지 말아줘
그대로 | 집으로 안 가도 돼
그대로 | 상수역으론 안갈래
그대로 | 서울역은 안 가고 싶은데
그대로 | 혜화역으로 가면 안 돼
그대로 | 미아역으로 갈 필요 없어
그대로 | 서울역 또는 용산역으로 가는 방법
그대로 | 서울역이랑 용산역 가는 길
그대로 | 혜화역이나 한성대입구역으로 가려고
그대로 | 정자역, 미금역까지 어떻게 가?
그대로 | 부평역도 동암역까지 가는 길
그대로 | 마포역과 공덕역 중 어디로 가?
그대로 | 홍대랑 연남동까지 가자
그대로 | 인천공항이나 김포공항 막차 있어?
그대로 | 안양역 다음에 관악역까지 어떻게 가
그대로 | 판교역에서 서현역으로 가는 막차 몇 시
그대로/축제 | 지금 용산역 근처 날씨 어때?
그대로/축제 | 성수역 내일 비 오나요?
그대로/축제 | 홍대 근처에 우산 살 곳 있어?
그대로/축제 | 건대입구역 주변 맛집 알려줘
그대로/축제 | 서울역 근처에서 저녁 먹을 만한 데?
그대로/축제 | 수원역 맛집 추천해 줘
그대로/축제 | 서울역에 갈 만한 식당 있어?
그대로/축제 | 봉천역 쪽 카페 갈래
그대로/축제 | 혜화역 근처 카페까지 어떻게 가?
그대로/축제 | 연남동으로 먹으러 갈까
그대로/축제 | 홍대에 밥 먹으러 가는 길이야
그대로 | 서울역으로 가는 길과 날씨 알려줘
그대로 | 홍대입구역까지 가는 길에 화장실 있어?
그대로/축제 | 행사장 화장실 어떻게 가?
그대로/축제 | 주차장으로 데려다줘
그대로/축제 | 매표소 옆에 화장실 있어?
그대로/축제 | 서울숲역 쪽으로 가면 주차할 수 있어?
그대로/축제 | 인천공항 주차장까지 가려고
그대로/축제 | 저기 수유실 어디 있어요
그대로/축제 | 주차장 막차 몇 시예요?
그대로/축제 | 서울역까지 가서 여행할까?
그대로/축제 | 명동 여행 계획 짜줘
그대로/축제 | 축제 끝나고 홍대에서 뭐 할까?
그대로/축제 | 송정역 쪽으로 여행 가고 싶어
그대로/축제 | 부산역으로 여행 갈래
그대로/축제 | 남대문에서 명동까지 관광 코스 추천해줘
그대로/축제 | 다음 축제로 어디 가볼까?
그대로/축제 | 서울역으로 쇼핑 가자
그대로/축제 | 김포공항 가면 면세점 있어?
그대로/축제 | 신촌역 근처 산책 코스
그대로/축제 | 홍대로 놀러 갈래요
그대로/축제 | 친구한테 채팅 보낼래
그대로/축제 | 카톡으로 집 간다고 보낼까
그대로/축제 | 합정역에서 만날 동행 구해줘
그대로/축제 | 청량리역으로 갈 친구 구할래
그대로/축제 | 우리 같이 갈 사람 구해줘
그대로/축제 | 동행 메시지 보내줘
그대로/축제 | 건대역을 채팅방에 공유하고 싶어
그대로/축제 | 구경 다 했어, 친구한테 뭐라 보내지?
그대로 | 긴급해요 대림역까지 가야 돼
그대로 | 서울역까지 가는 길 알려줘. 누가 쫓아와요
그대로 | 119 불러줘 서울역 앞이야
그대로 | 누가 쓰러졌어 김포공항 가야 돼
그대로 | 살려줘 잠실역으로 가자
그대로 | 응급실이 필요해 수원역까지 가려고
그대로 | 서울역으로 안전하게 가려면
그대로 | 안전한 귀가 방법 알려줘
그대로 | 서울역까지 가는 길 안전한가?
그대로/축제 | 오목교역에는 몇 시에 도착해?
그대로/축제 | 여의도 도착 시간 알려줘
그대로/축제 | 청량리역 가면 몇 시 도착이야
그대로/축제 | 내가 서울역에 도착하면 몇 시쯤이야?
그대로/축제 | 현재 내 위치 알아?
그대로/축제 | 휴대폰 충전 어디서 해?
그대로/축제 | 역까지 걸리는 시간만 궁금해
그대로/축제 | 신도림역 가서 만나자
그대로/축제 | 영등포역 도착하면 전화해
그대로/축제 | 전철 언제 도착하지
그대로/축제 | 응 그 다음은 뭐야?
그대로/축제 | 거긴 언제 문 닫아?
그대로/축제 | 거기 사진 있어?
그대로/축제 | 이것도 볼 수 있어?
그대로/축제 | 아까 거 다시 설명해 줄래
그대로/축제 | 서울역 어디 있어?
그대로/축제 | 서울역 가는 막차 말고 첫차 시간만 알려줘
그대로/축제 | 친구 방금 신촌역으로 떠났어
그대로/축제 | 막차 타는 곳 옆에 뭐 있어?
"""

FINAL_READ = """
신내역 | 구경 끝나고 신내역으로 가야 돼
서울대입구역 | 볼 거 다 봤는데 서울대입구역까지 어떻게 가요
신정네거리역 | 다 보고 나서 신정네거리역 갈래
독바위역 | 행사 끝났으니 독바위역으로 귀가할래요
암사역 | 나 이제 암사역으로 갈게
응암역 | 일행이랑 응암역까지 가야되는데
삼각지역 | 동생하고 삼각지역까지 안내해 줘요
온수역 | 불꽃놀이 끝나고 온수역 가는 막차 있어?
구일역 | 구일역까지 막차 몇시에요?
오류동역 | 오류동역 가는 전철 막차 아직 있나요
천왕역 | 천왕역까지 버스 막차 언제예요?
광명사거리역 | 광명사거리역 막차가 남아 있을까요
석수역 | 축제 이후 석수역으루가는길알려줘
관악역 | 관악역으로어케가?
의정부역 | 의정부역까지가야돼요
동두천역 | 동두천역까지대려다주세요
덕정역 | 덕정역 가고싶은데
망월사역 | 망월사역 으로 귀가하려고
소요산역 | 소요산역 까지 가려고요
가능역 | 가능역가는막차있어
덕계역 | 덕계역으로 어떻게 가나여
녹양역 | 녹양역 가는길 좀 안내해주세요
중랑역 | 축제장에서 중랑역 가려면 어케 해
양원역 | 이제 양원역으로 곧장 갈래
양정역 | 양정역까지 걸어서 어떻게 가요?
도심역 | 도심역 (으로) 가고 싶어요
용문역 | 용문역으로는 갈 수 있어?
양평역 | 양평역으로 기차 타고 가고 싶어요
고덕역 | 택시로 고덕역까지 가려고 해요
강일역 | 밤에 친구랑 강일역으로 가는 마지막 지하철 언제예요?
올림픽공원역 | 축제장에서 올림픽공원역까지 데려다 줄 수 있어요?
상일동역 | 공연도 끝났고 발 아파서 오래 걷기는 힘들어. 상일동역까지 어떻게 가면 될까요?
장지역 | 장지역에 가야 하거든 어떻게 가지
마천역 | 마천역으로 가는 방법 좀
개롱역 | 개롱역으로 안내해줄래요
굽은다리역 | 굽은다리역까지 어떻게감?
답십리역 | 답십리역까지 지하철루 갈게
마장역 | 마장역에 버스 타고 가려면 어떻게 해
을지로 | 을지로까지 가는 막차가 있을까?
다산로 | 다산로로 가려구요
소월로 | 소월로 가는길 좀 알려주세여
삼일대로 | 삼일대로까지안내해줘
동호로 | 동호로까지 도보로 가야 해
송파대로 | 송파대로까지 어디로 가?
석촌동 | 석촌동 가자
삼전동 | 삼전동까지 데려다줘요
동작구 상도동 | 동작구 상도동에 돌아가려고
성북구 | 성북구까지 전철로 갈래
문정동 | 행사 끝났으니까 문정동으로 이제 갈래요
법원읍 | 법원읍으로 가고 싶어요
진주 | 진주로 돌아가는 길 알려 줘
전주고속버스터미널 | 전주고속버스터미널에 가려면 어떻게 가요
울산공항 | 여기서 울산공항까지 안내해줘
무안공항 | 무안공항 가는 버스 막차 또 있어요?
김해시 장유동 | 김해시 장유동으로 귀가하려고요
부산 해운대역 | 부산 해운대역까지 막차로 가고 싶어
종로5가역 | 종로5가역까지 갑시다
을지로3가역 | 을지로3가역으로 얼마 안 걸리는 길 알려줘
광주송정역 | 다 끝나고 광주송정역으로 가고싶은데요
나주역 | 나주역까지 어떻게 찾아가요?
"""

FINAL_GUIDE = """
구경 끝나고 집에 갈게요
공연 끝났으니 집 가려고
숙소까지 돌아가는 방법 좀 알려줘
막차로 귀가하려고 하는데
집가고싶어요
이제 집으로 귀가해야지
우리 집까지 어떻게가요
친구랑 집 가는 막차 몇 시야
아파트로 돌아갈래
우리 동네로 귀가하는 길
택시로 집가려구
피곤해서 이제 집 갈래요
전철 타고 돌아가려는데
역까지 돌아가야 해
경기도로 돌아가고 싶은데
시청으로 돌아갈래
집쪽으로 데려다 줘요
집까지 오또케 가죠?
"""

FINAL_KEEP = """
그대로 | 지금 저 축제장으로 가는 길 좀 알려주세요
그대로 | 봄꽃축제장까지 택시로 가려면?
그대로 | 축제로 가는 지하철 막차 몇 시야
그대로/축제 | 종각역 쪽에 갈 축제 있어?
그대로/축제 | 평택역에서 뭐 행사 해요?
그대로/축제 | 금정역 근처 내일 날씨 알려줘
그대로/축제 | 도봉역 주변에서 비 맞을까
그대로/축제 | 창동역 쪽 주차장 알려주세요
그대로/축제 | 가산디지털단지역 근처 화장실 갈래
그대로/축제 | 부천역으로 가려는데 주차장 있어?
그대로/축제 | 마두역에 카페 가고 싶어요
그대로/축제 | 종로5가역 식당 가는 막차 있어?
그대로/축제 | 강남역 쇼핑하고 싶은데 어디 가?
그대로/축제 | 신사역 맛집 데려다줘
그대로/축제 | 덕소역 근처 갈 만한 데 추천
그대로/축제 | 춘천역 여행 코스 부탁해요
그대로/축제 | 대전역으로 여행 가는 막차 알려줘
그대로/축제 | 가평역 놀러 갈래
그대로/축제 | 친구한테 홍대 가자고 채팅할래요
그대로/축제 | 서빙고역으로 갈 동행 찾아 줘
그대로/축제 | 회현역으로 같이 갈 모임 있어?
그대로 | 이촌역 대신 동작역으로 갈래요
그대로 | 개포동역 말고 대모산입구역 가자
그대로 | 학여울역에는 안 갈 거야
그대로 | 대청역으로 가면 안 되는 거죠
그대로 | 낙성대역으로 가고싶진 않아
그대로 | 도곡역으로 갈 생각 없어
그대로 | 일원역이나 수서역으로 갈래
그대로 | 복정역하고 가천대역까지 안내해줘
그대로 | 태평역, 모란역 가는 막차 있어?
그대로 | 모란역 거쳐서 수진역으로 가는 길
그대로 | 성남시청에서 단대오거리역까지 어케 가
그대로 | 중앙시장 출발해서 남한산성입구역으로 가려고
그대로 | 산성역서 남위례역까지 가야 돼
그대로 | 성수동부터 서울숲역 가는 길
그대로 | 112 신고할래 도곡역으로 와줘
그대로 | 응급이야 구리역으로 가는 길
그대로 | 사당역까지 안전한 길로 어떻게 가나요
그대로 | 오금역으로 갈 때 안전한가요?
그대로/축제 | 서울대입구역 도착 몇 시쯤이야?
그대로/축제 | 하남검단산역까지 가면 언제 도착해?
그대로/축제 | 이수역에 있는 사람은 몇 시에 와?
그대로/축제 | 몇 분 걸렸어?
그대로/축제 | 여기도 그렇대?
그대로/축제 | 어제 얘기한 거랑 같은 거야?
그대로/축제 | 그럼 다음 건 언제 해?
그대로/축제 | 지금 충전기 빌릴 수 있나요
그대로/축제 | 안국역 근처에서 보기로 했어
"""


FOLLOWUP_DEV_READ = """
사당역 | 사당역 가려면 뭐 타야 돼?
건대입구역 | 건대입구역 가는 방법 좀
합정역 | 합정역까지 제일 빨리 가는 법
신논현역 | 신논현역까지 무슨 버스 타야 돼요?
교대역 | 교대역으로 뭐 타고 가요?
홍대입구역 | 홍대입구역 가려면 몇 번 버스 타야 해?
성수역 | 성수역까지 가장 빨리 가는 길
잠실새내역 | 잠실새내역 가는 법 좀
선릉역 | 선릉역까지 어케감?
삼성역 | 삼성역까지 어디로 가야 돼요?
을지로3가역 | 을지로3가역 가는 길 찾아줘
성신여대입구역 | 성신여대입구역까지 가는 경로 부탁해
노원역 | 나 노원역 가야 되는데 길 좀 알려줘
안양역 | 안양역으로 돌아갈 건데 길 알려줘
수유역 | 수유역까지 가는 길 찾아주세요
창동역 | 창동역 가는 경로 부탁드려요
광운대역 | 광운대역까지 갈 건데 길 좀 알려줘
강남구청역 | 강남구청역으로 가는 길 보여줘
학동역 | 학동역 가야 하는데 길 알려줘
논현역 | 논현역까지 가는 길 알려줄래?
수원역 | 이제 슬슬 수원역으로 갈래
노원역 | 나 노원역으로 가야 해
판교역 | 애들이랑 판교역으로 가야 해
분당구청 | 이제 슬슬 분당구청으로
야탑역 | 저는 야탑역까지 갈게요
서현역 | 남편이랑 서현역으로 돌아갈 건데 길 알려줘
모란역 | 우리 얼른 모란역으로 가자
미금역 | 아이들이랑 미금역까지 가는 방법 좀
오리역 | 오리역으로 곧장 가는 길 알려줘
죽전역 | 죽전역으로 이제 가야 돼
신도림역 | 신도림역까지 얼마 안 걸리는 길 알려줘
종로3가 | 종로3가로 가는 길
"""

FOLLOWUP_DEV_GUIDE = """
이제 슬슬 집으로 돌아갈 건데 길 알려줘
애들이랑 숙소까지 가는 경로 부탁해
"""

FOLLOWUP_DEV_KEEP = """
그대로/축제 | 서울역 가는 길에 있는 축제 알려줘
그대로/축제 | 명동 가는 길에 볼만한 축제 있어?
그대로/축제 | 강남역 가는 길에 들를 만한 행사 있어?
그대로/축제 | 집 가는 길에 볼 만한 축제 추천해줘
그대로/축제 | 귀가하는 길에 있는 불꽃놀이 알려줘
그대로/축제 | 종로 가는 길에 맛집 추천해줘
그대로/축제 | 합정역 가는 길에 카페 뭐 있어?
그대로/축제 | 잠실역 가는 길에 볼거리 있어?
그대로/축제 | 홍대입구역 가는 길에 먹을 만한 데 있어?
그대로/축제 | 한강 가고 싶어
그대로/축제 | 일산 가고 싶은데 어떻게 가야 해?
그대로/축제 | 명동 가려면 뭐가 좋아?
그대로/축제 | 이번 주말 축제 가는 방법 알려줘
그대로/축제 | 행사장 가는 길에 뭐 먹지?
그대로/축제 | 사당역 근처 행사 찾아줘
그대로 | 노원역 말고 수유역 가는 길 찾아줘
그대로 | 안양역에서 판교역까지 제일 빨리 가는 법
그대로 | 건대입구역으로 안 갈 건데
그대로 | 합정역이나 홍대입구역 가는 방법 좀
그대로 | 을지로3가역 가는 길 안전한가요?
그대로/축제 | 수원역까지 얼마나 걸려요?
그대로/축제 | 나 이제 배고픈데 근처 식당 알려줘
"""

FOLLOWUP_HOLDOUT_READ = """
혜화역 | 혜화역 가려면 뭐 타야 해요?
성수역 | 성수역 가는 방법 좀
압구정역 | 압구정역까지 제일 빨리 가는 법 알려줘
동대문역사문화공원역 | 동대문역사문화공원역 가는 길 찾아줘
고려대역 | 고려대역까지 가는 경로 부탁해요
불광역 | 나 불광역 가야 되는데 길 좀 알려줘
범계역 | 범계역으로 돌아갈 건데 길 알려줘
의왕역 | 이제 슬슬 의왕역으로 가야 돼
기흥역 | 애들이랑 기흥역까지 어떻게 가요?
방이역 | 방이역으로 곧장 가려고요
가락시장역 | 다 봤으니까 가락시장역으로 이제 갈게
천호역 | 천호역까지 얼마 안 걸리는 길 좀
구로역 | 구로역까지 어떻게감?
여의도 | 여의도로 가는 길 찾아줘
종로3가 | 축제 끝나고 종로3가로 가는 길 알려줘
"""

FOLLOWUP_HOLDOUT_GUIDE = """
나 이제 집으로 돌아갈 건데 길 알려줘
우리 숙소까지 가는 경로 부탁해요
"""

FOLLOWUP_HOLDOUT_KEEP = """
그대로/축제 | 강남역 가는 길에 있는 축제 알려줘
그대로/축제 | 홍대 가는 길에 볼만한 축제 있어?
그대로/축제 | 귀가길에 들를 만한 행사 추천해줘
그대로/축제 | 신촌역 가는 길에 맛집 있어?
그대로/축제 | 남산 가고 싶어
그대로/축제 | 분당 가고 싶은데 어떻게 가야 해?
그대로/축제 | 불꽃놀이 가는 방법 좀 알려줘
그대로 | 천호역에서 잠실역까지 제일 빨리 가는 법
그대로 | 혜화역 말고 대학로 가는 길 찾아줘
그대로 | 범계역으로 돌아가지 않을래
그대로 | 불광역 가는 길과 날씨 알려줘
"""


def _cases(read, guide, keep):
    cases = []
    for line in read.strip().splitlines():
        place, message = line.split(" | ")
        cases.append((message, "읽음", place, False))
    cases.extend((message, "안내", None, False) for message in guide.strip().splitlines())
    for line in keep.strip().splitlines():
        kind, message = line.split(" | ")
        cases.append((message, "그대로", None, kind == "그대로/축제"))
    return cases


CORPUS = {
    "development": _cases(DEVELOPMENT_READ, DEVELOPMENT_GUIDE, DEVELOPMENT_KEEP),
    "final": _cases(FINAL_READ, FINAL_GUIDE, FINAL_KEEP),
    "followup_dev": _cases(FOLLOWUP_DEV_READ, FOLLOWUP_DEV_GUIDE, FOLLOWUP_DEV_KEEP),
    "followup_holdout": _cases(FOLLOWUP_HOLDOUT_READ, FOLLOWUP_HOLDOUT_GUIDE, FOLLOWUP_HOLDOUT_KEEP),
}
# 아직 못 읽는 문장: 기대값을 바꾸지 않고 따로 표시하며, 틀리게 읽지 않는지만 계속 확인한다.
UNREAD_SENTENCES = {
    "사람 많아서 이제 마곡나루역으로 가려고": "혼잡 표현과 귀가 표현이 섞임",
    "불꽃축제 다 보고 나니까 다리도 아프네. 이제 친구랑 연신내역까지 가는 길 알려줘요": "긴 관람 상황 설명 뒤 별도 문장",
    "공연도 끝났고 발 아파서 오래 걷기는 힘들어. 상일동역까지 어떻게 가면 될까요?": "긴 관람 상황 설명 뒤 별도 문장",
}
MEMORY = ConversationMemory(festival_id="fst_000001")


@pytest.mark.parametrize(("prefix", "departure"), [
    ("거기서", None), ("거기에서", None), ("여기에서", None),
    ("그곳에서", None), ("이곳에서", None), ("거기 끝나고", None),
    ("그럼", None), ("그럼 거기서", None), ("근데", None),
    ("근데 거기서", None), ("아 그리고", None),
    ("그 축제에서", None), ("이 축제에서", None), ("저 축제에서", None),
    ("아까 그 축제에서", None), ("그 축제 끝나고", None), ("이 축제 끝나고", None),
    ("저 축제 끝나고", None), ("아까 그 축제 끝나고", None),
    ("축제장에서", None),
    ("해운대 빛축제에서", "해운대 빛"), ("서울빛초롱축제에서", "서울빛초롱"),
    ("그럼 해운대 빛축제에서", "해운대 빛"),
    ("페스티벌에서", None), ("부산 재즈 페스티벌에서", "부산 재즈"),
])
def test_followup_departure_and_destination(prefix, departure):
    assert_followup_route(f"{prefix} 서울역까지 어떻게 가?", departure)


@pytest.mark.parametrize("message", [
    "거기서 서울역까지는 어떻게 가?",
    "그곳에서 서울역으로 가는 길 알려줘",
    "거기서 서울역 가는 막차 언제야?",
])
def test_followup_preserves_travel_endings(message):
    assert_followup_route(message, None)


def assert_followup_route(message, departure):
    original = AssistantRequest(request_id="followup-destination", message=message)
    result = with_inferred_destination(original)

    assert result.context.destination is not None
    assert result.context.destination.query == "서울역"
    assert "서울역" not in result.message and "목적지" in result.message
    assert classify_a06_message(result.message) == "supervisor"
    assert prepare_user_handoff(result.message, MEMORY).intent == "route"
    assert departure_festival_name(result.message) == departure
    return result


@pytest.mark.parametrize(("message", "lane", "intent"), [
    ("거기서 뭐 먹어?", "festival", None),
    ("거기서 사진 찍기 좋은 곳은?", "festival", None),
    ("거기 날씨 어때?", "festival", None),
    ("그럼 입장료는?", "festival", None),
    ("거기서 화장실 어디야?", "festival", None),
    ("거기에서 언제까지 해?", "festival", None),
    ("해운대 빛축제에서 뭐 먹어?", "supervisor", "search"),
    ("해운대 빛축제에서 사람 많아?", "supervisor", "crowd"),
    ("서울역에서 축제장까지 어떻게 가?", "supervisor", "search"),
    ("강남역에서 서울역까지 어떻게 가?", "festival", None),
    ("거기서 강남역 들렀다가 서울역까지 어떻게 가?", "festival", None),
    ("거기서 서울역까지 얼마나 걸려?", "festival", None),
    ("거기서 서울역까지 택시비 얼마야?", "festival", None),
    ("거기서 서울역까지 버스 있어?", "festival", None),
])
def test_followup_preserves_other_questions(message, lane, intent):
    original = AssistantRequest(request_id="followup-unchanged", message=message)
    result = with_inferred_destination(original)

    assert result is original
    assert classify_a06_message(result.message) == lane
    handoff = prepare_user_handoff(result.message, MEMORY) if lane == "supervisor" else None
    assert (handoff.intent if handoff else None) == intent


def observe(message):
    original = AssistantRequest(request_id="sentence-corpus", message=message)
    result = with_inferred_destination(original)
    lane = classify_a06_message(result.message)
    intent = prepare_user_handoff(result.message, MEMORY) if lane == "supervisor" else None
    if result.context.destination:
        place = result.context.destination.query
        assert place not in " ".join(result.message.split()) and "목적지" in result.message
        assert intent is not None and intent.intent == "route"
        return "읽음", place
    assert result is original
    if intent is not None and intent.intent == "route":
        guidance = SupervisorAgent(None, None).run(intent, MEMORY)
        assert guidance.answer == "돌아갈 목적지를 알려주세요. '서울역까지'처럼 적어 주세요."
        return "안내", None
    return "그대로", None


@pytest.mark.parametrize("message", [
    "거기 언제까지?",
    "거기서 언제까지?",
    "그럼 언제까지?",
    "거기 몇시까지?",
    "거기 일요일까지?",
    "그럼 내일까지?",
    "그럼 이번 주말까지?",
    "그럼 12월 31일까지?",
    *(f"그럼 {hour}시까지?" for hour in (
        "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한", "열두",
    )),
    "그럼 열두 시까지?",
    "언제까지?",
    "내일까지?",
    "그럼 종로는?",
    "그럼 이번주까지?",
    "그럼 다음주까지?",
    "거기서 저녁까지?",
    "거기에서 강남까지?",
    "여기에서 강남까지?",
    "그곳에서 강남까지?",
    "이곳에서 강남까지?",
    "거기 끝나고 강남까지?",
    "근데 강남까지?",
    "아 그리고 강남까지?",
    "해운대 빛축제에서 저녁까지?",
    "그럼 거기는 어떻게 가?",
    "근데 여기는 어떻게 가?",
    "그럼 거긴 어떻게 가?",
    "거기 포토존 어떻게 가?",
    "여기 포토존 어떻게 가?",
    "축제장 포토존 어떻게 가?",
    "거기 서울역까지 어떻게 가?",
    "여기 서울역까지 어떻게 가?",
    "축제장 서울역까지 어떻게 가?",
])
def test_followup_without_destination_stays_unchanged(message):
    assert observe(message) == ("그대로", None)


@pytest.mark.parametrize(("message", "outcome"), [
    ("그럼 쉽게 가는 길 알려줘", "안내"),
    ("거기서 편하게 가는 방법 알려줘", "그대로"),
    ("근데 늦으면 어떻게 가?", "그대로"),
    ("그럼 다시 길 알려줘", "그대로"),
    ("그럼 새벽에 어떻게 가?", "그대로"),
    ("근데 평일에는 어떻게 가?", "그대로"),
    ("그럼 자가용으로 어떻게 가?", "그대로"),
    ("거기서 셔틀로 어떻게 가?", "그대로"),
    ("거기서 비행기로 어떻게 가?", "그대로"),
    ("거기서 강남으로 가는 길 알려줘", "안내"),
    ("거기서 지하철역까지 어떻게 가?", "그대로"),
    ("거기서 전철역까지 어떻게 가?", "그대로"),
    ("거기서 기차역까지 어떻게 가?", "그대로"),
    ("거기서 버스정류장까지 어떻게 가?", "그대로"),
    ("거기서 정류장까지 어떻게 가?", "그대로"),
    ("거기서 포토존 어떻게 가?", "그대로"),
    ("그럼 종로 가는 길 알려줘", "안내"),
])
def test_followup_without_specific_destination_preserves_main_behavior(message, outcome):
    assert observe(message) == (outcome, None)


@pytest.mark.parametrize(("message", "place"), [
    ("거기서 서울역까지는?", "서울역"),
    ("서울역으로는?", "서울역"),
    ("강남으로는?", "강남"),
    ("그럼 서울역으로는?", "서울역"),
    ("거기서 강남까지 어떻게 가?", "강남"),
    ("거기서 서울역으로 가는 길 알려줘", "서울역"),
    ("그럼 판교역 가는 길 알려줘", "판교역"),
    ("거기서 대구역까지 어떻게 가?", "대구역"),
    ("그럼 울산공항까지?", "울산공항"),
    ("근데 문정동까지?", "문정동"),
    ("해운대 빛축제에서 서울역까지?", "서울역"),
    ("종로까지 어떻게 가?", "종로"),
    ("강남으로 가는 길", "강남"),
    ("강남역은 어떻게 가?", "강남역"),
    ("거기서 강남역은 어떻게 가?", "강남역"),
    ("그럼 강남역은 어떻게 가?", "강남역"),
    ("그 축제 끝났는데 서울역으로 가는 길", "서울역"),
])
def test_destination_followup_with_route_context(message, place):
    assert observe(message) == ("읽음", place)


def test_followup_with_named_festival_and_station_without_particle():
    assert_followup_route("해운대 빛축제에서 서울역 가는 길 알려줘", "해운대 빛")


@pytest.mark.parametrize(("message", "departure", "redacted_prefix"), [
    ("방금 축제 끝났는데 서울역으로 가는 길 알려줘", None, "방금 축제 끝났는데 "),
    ("이번 축제 다 봤는데 서울역까지 어떻게 가?", None, "이번 축제 다 봤는데 "),
    ("아까 축제 끝났는데 서울역으로 가는 길 알려줘", None, "아까 축제 끝났는데 "),
    ("방금 그 축제 끝나고 서울역까지 어떻게 가?", None, "축제 끝나고 "),
])
def test_referenced_departure_uses_remembered_festival(message, departure, redacted_prefix):
    result = assert_followup_route(message, departure)
    assert result.message.startswith(redacted_prefix)


@pytest.mark.parametrize(("message", "station"), [
    ("서울역까지", "서울역"),
    ("서울역", "서울역"),
    ("강남역", "강남역"),
    ("서울역이요", "서울역"),
    ("서울역요", "서울역"),
    ("서울역입니다", "서울역"),
    ("서울역이에요", "서울역"),
    ("서울역.", "서울역"),
    ("서울역!", "서울역"),
    ("  \t서울역  ", "서울역"),
    ("부산역", "부산역"),
    ("대구역", "대구역"),
    ("동대구역", "동대구역"),
    ("대전역", "대전역"),
    ("서대전역", "서대전역"),
    ("동해역", "동해역"),
    ("덕하역", "덕하역"),
    ("수원역", "수원역"),
    ("동대문역사문화공원역", "동대문역사문화공원역"),
    ("청량리역 (서울시립대입구)", "청량리역(서울시립대입구)"),
    ("구로 디지털단지역", "구로디지털단지역"),
])
def test_station_reply_is_redacted_and_dispatched_as_return_route(message, station):
    request = AssistantRequest(
        request_id="destination-guidance-example",
        message=message,
        context={"festival_id": MEMORY.festival_id, "route_request_id": "rr_123456"},
    )

    result = with_inferred_destination(request)

    assert result.context.destination.query == station
    assert result.context.route_request_id is None
    assert result.message.strip() in {"목적지까지", "목적지까지.", "목적지까지!"}
    assert classify_a06_message(result.message) == "supervisor"
    assert prepare_user_handoff(result.message, MEMORY).intent == "route"


@pytest.mark.parametrize("message", [
    "지역", "구역", "영역", "무역", "통역", "면역", "용역", "병역", "현역", "역",
    "강남", "우리 집", "집", "지하철역", "기차역", "전철역", "환승역", "종착역",
    "무슨역", "어느역", "아무역", "가까운역", "근처역", "이 근처 역", "이번역", "다음역",
    "집근처역", "우리집역", "관광지역", "통제구역", "흡연구역", "주차구역", "서울지역", "수도권역",
    "광역", "내역", "이용내역", "번역", "방역", "권역", "주역", "아역", "배역", "하역", "음역",
    "서울역 축제", "서울역 맛집", "서울역 날씨", "서울역 근처", "서울역 어디야?",
    "서울역 말고 강남역", "서울역 강남역", "서울역, 강남역", "서울역강남역", "서울역\n강남역",
    "서울역(맛집)", "서울역(강남역)", "청량리역(서울시립대입구) 축제", "오늘 서울역", "서울역?",
    "서울역 앞이에요. 119 불러줘", "서울역에서 누가 쫓아와요!",
])
def test_only_one_station_without_other_intent_is_inferred(message):
    request = AssistantRequest(request_id="station-reply-excluded", message=message)
    assert with_inferred_destination(request) is request


def test_station_reply_does_not_override_explicit_destination():
    request = AssistantRequest(
        request_id="station-reply-explicit",
        message="서울역",
        context={"destination": {"query": "수원역"}, "route_request_id": "rr_123456"},
    )
    assert with_inferred_destination(request) is request


@pytest.mark.parametrize("festival_data", ["mock", "db"])
def test_mock_station_reply_without_festival_asks_for_departure(client, monkeypatch, festival_data):
    def unexpected_lookup(*args, **kwargs):
        pytest.fail("출발 축제가 없는 역 단독 입력에서 축제 또는 경로를 조회했습니다.")

    monkeypatch.setenv("FESTIVAL_DATA", festival_data)
    monkeypatch.setenv("REDIS_URL", "redis://localhost:56396/0")
    redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)
    monkeypatch.setattr(mock_assistant.festival_store, "list_festivals", unexpected_lookup)
    monkeypatch.setattr(mock_assistant, "create_ready_route", unexpected_lookup)

    response = client.post(QUERY, json={"request_id": "station-no-festival", "message": "서울역"})
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["inferred_destination"] == "서울역"
    record = assistant_runs[accepted["run_id"]]
    assert record.request.message == "목적지까지"
    assert record.request.context.destination is None

    headers = {"X-Run-Access-Token": accepted["run_access_token"]}
    assert client.get(accepted["status_url"], headers=headers).json()["run_status"] == "running"
    status = client.get(accepted["status_url"], headers=headers).json()
    assert status["run_status"] == "succeeded"
    assert status["answer"] == "어느 축제인지 선택해 주세요."
    assert status["route_request_id"] is None
    assert status["used_tools"] == []


def matches(case, actual):
    _, expected, place, outside_route = case
    if expected == "그대로" and not outside_route:
        return actual[0] != "읽음"
    return actual[:2] == (expected, place)


@pytest.mark.parametrize("split", CORPUS)
def test_destination_sentence_corpus(split, record_property):
    known_unread = []
    unexpected_misses = []
    unsafe = []
    for case in CORPUS[split]:
        actual = observe(case[0])
        if not matches(case, actual):
            failure = (case[0], case[1:3], actual)
            if case[1] != "읽음" or actual[0] == "읽음":
                unsafe.append(failure)
            elif case[0] in UNREAD_SENTENCES:
                known_unread.append(failure)
            else:
                unexpected_misses.append(failure)
    record_property("sentence_count", len(CORPUS[split]))
    record_property("known_unread", known_unread)
    record_property("unexpected_misses", unexpected_misses)
    assert not unsafe, unsafe
    assert not unexpected_misses, unexpected_misses


REGION_REGRESSION_PLACES = (
    "파주", "전주", "진주", "여수", "청주", "김포", "광교",
    "구리", "의정부", "성수", "잠실", "서초", "판교", "마포",
    "명동", "신촌", "이태원", "분당", "강남", "노원",
    "종로", "을지로", "대학로", "세종로", "퇴계로", "홍대", "여의도",
)


def _with_ro_particle(place: str) -> str:
    last = place[-1]
    batchim = (ord(last) - ord("가")) % 28
    return f"{place}로" if batchim in {0, 8} else f"{place}으로"


REGION_REGRESSION_MATRIX = [
    (message, place)
    for place in REGION_REGRESSION_PLACES
    for ro in (_with_ro_particle(place),)
    for message in (
        f"{ro} 가는 길 알려줘",
        f"{place}까지 어떻게 가?",
        f"지금 {ro} 갈래",
        f"{ro} 돌아가고 싶어",
        f"축제 끝나고 {ro} 갈래",
    )
]


@pytest.mark.parametrize(("message", "place"), REGION_REGRESSION_MATRIX)
def test_region_name_regression_matrix(message, place):
    assert observe(message) == ("읽음", place)


@pytest.mark.parametrize(("message", "expected"), [
    ("소월로 가는길 좀 알려주세여", ("읽음", "소월로")),
    ("소월로까지 가는 길", ("읽음", "소월로")),
    ("소월로로 가는 길", ("읽음", "소월로")),
    ("진주로 돌아가는 길 알려 줘", ("읽음", "진주")),
    ("종로3가로", ("읽음", "종로3가")),
    ("종로3가로 가는 길", ("읽음", "종로3가")),
    ("여의도로", ("읽음", "여의도")),
    ("여의도로 귀가하고 싶어", ("읽음", "여의도")),
    ("홍대로", ("읽음", "홍대")),
    ("홍대로 돌아가는 길 알려줘", ("읽음", "홍대")),
    ("세종대로 가는 길", ("안내", None)),
    ("광화문대로 가는 길", ("안내", None)),
    ("축제 끝나고 서울역 가는 길 알려줘", ("읽음", "서울역")),
    ("축제 보고 서울역으로 가는 길 알려줘", ("읽음", "서울역")),
    ("귀가 경로 알려줘", ("안내", None)),
])
def test_ambiguous_ro_and_preserved_places(message, expected):
    assert observe(message) == expected


@pytest.mark.parametrize("message", [
    "서울역 가는 길에 있는 축제 알려줘",
    "명동 가는 길에 볼만한 축제 있어?",
    "축제 보러 서울역으로 가는 길 알려줘",
    "불꽃축제 보러 서울역으로 가는 길 알려줘",
])
def test_on_the_way_festival_questions_stay_in_festival_search(message):
    original = AssistantRequest(request_id="on-the-way-festival", message=message)
    assert with_inferred_destination(original) is original
    assert classify_a06_message(message) == "supervisor"
    intent = prepare_user_handoff(message, MEMORY)
    assert intent is not None and intent.intent == "search"


@pytest.mark.parametrize(("message", "place"), [
    ("구경 다 하고 강남역까지 어떻게 가?", "강남역"),
    ("서울역으로 귀가할래", "서울역"),
    ("서울역 가는 막차 있어?", "서울역"),
    ("신림역까지 막차 몇 시야?", "신림역"),
    ("을지로3가역까지막차있어?", "을지로3가역"),
    ("사당역 가려면 뭐 타야 돼?", "사당역"),
    ("건대입구역 가는 방법 좀", "건대입구역"),
    ("합정역까지 제일 빨리 가는 법", "합정역"),
    ("을지로3가역 가는 길 찾아줘", "을지로3가역"),
    ("성신여대입구역까지 가는 경로 부탁해", "성신여대입구역"),
    ("나 노원역 가야 되는데 길 좀 알려줘", "노원역"),
    ("안양역으로 돌아갈 건데 길 알려줘", "안양역"),
    ("이제 슬슬 수원역으로 갈래", "수원역"),
    ("애들이랑 판교역으로 가야 해", "판교역"),
    ("굽은다리역까지 어떻게감?", "굽은다리역"),
    ("이제 양원역으로 곧장 갈래", "양원역"),
    ("행사 끝났으니까 문정동으로 이제 갈래요", "문정동"),
    ("을지로3가역으로 얼마 안 걸리는 길 알려줘", "을지로3가역"),
    ("왕십리역 가려면 몇 호선 타?", "왕십리역"),
    ("이수역 가는 버스 알려줘", "이수역"),
    ("천호역까지 가는 길 좀 찾아봐줘", "천호역"),
    ("안산역으로 가야지", "안산역"),
    ("까치산역으로 갈건데 막차 언제야", "까치산역"),
])
def test_destination_expanded_route_forms(message, place):
    assert observe(message) == ("읽음", place)


def test_long_input_matching_stays_fast():
    station_clause = " 서울역으로 가는 길 알려줘"
    samples = [
        ("이제 슬슬 " * 100)[:500],
        ("서울역 가는 길에 " * 60)[:500],
        ("곧장 이제 빨리 " * 60)[:500],
        "사당역으로 " + "제일 빨리 " * 80 + "안 갈래",
        ("을지로3가역까지 " * 60)[:500],
        ("그럼 " * 167)[:500],
        ("거기서 " * 125)[:500],
        "가" * (500 - len(station_clause)) + station_clause,
    ]
    requests = [AssistantRequest(request_id="long-check", message=text[:500]) for text in samples]
    max_ms = 0.0
    for _ in range(100):
        for req in requests:
            started = perf_counter()
            with_inferred_destination(req)
            max_ms = max(max_ms, (perf_counter() - started) * 1000)
    assert max_ms < 5.0


def test_last_train_question_uses_redacted_message_through_a06(client, monkeypatch, caplog):
    place = "을지로3가역"
    redis = FakeRedis()
    monkeypatch.setenv("REDIS_URL", "redis://localhost:56396/0")
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)

    response = client.post(QUERY, json={
        "request_id": "last-train-query", "message": f"{place}까지막차있어?",
    })
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["inferred_destination"] == place
    assert place not in accepted["status_url"] + accepted["events_url"]
    record = assistant_runs[accepted["run_id"]]
    assert record.request.context.destination is None
    assert record.request.message == "목적지까지 막차있어?"

    headers = {"X-Run-Access-Token": accepted["run_access_token"]}
    events = client.get(accepted["events_url"], headers=headers)
    status = client.get(accepted["status_url"], headers=headers)
    assert status.json()["route"]["status"] == "ready"
    assert all(place not in text for text in (events.text, status.text, caplog.text))


def test_destination_corpus_coverage():
    assert len({case[0] for cases in CORPUS.values() for case in cases}) == 504
    assert [len(cases) for cases in CORPUS.values()] == [294, 126, 56, 28]
    assert len(REGION_REGRESSION_MATRIX) == 135
    assert all(sum(case[1] == "그대로" for case in cases) * 3 >= len(cases) for cases in CORPUS.values())
