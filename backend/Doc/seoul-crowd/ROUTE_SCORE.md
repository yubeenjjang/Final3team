# 혼잡 적음 경로 평가 서비스 v1

`api.services.route_crowding_score.evaluate_candidates(candidates, observations)`는 기존 후보 순서를 바꾸지 않고 후보마다 `crowd_evidence`를 붙인다. `real_routes.py` 연동과 실제 공급원 조회는 다음 단계에서 수행한다.

관측 입력 키는 `(candidate_id, 0부터 시작하는 leg_index, signal)`이다. 신호 종류는 `population`(도보), `road_traffic`(버스·차량), `bus_onboard`(버스 차내)다. 지하철 탑승 구간에는 역 내부·열차 실시간 혼잡 신호를 만들지 않는다. 관측 항목은 `status=available`, `match_status=unique`, 공식 `level`, `observed_at`, `source`, 선택적 `target_id`를 가져야 한다. 공급원 조회 계층이 관측 시각을 확인하고 오래된 값을 `stale`로 전달해야 한다. 매칭이 모호하거나 시각·등급이 없으면 그 신호는 미관측이다.

혼잡 위험도는 각 원천의 공식 순서형 등급을 0~1로 변환하고 해당 구간 시간으로 가중한다. 버스는 도로와 차내를 서로 다른 신호로 센다. **관측되지 않은 신호에는 위험도 0을 부여하지 않는다.** 관측 신호 시간이 기대 신호 시간의 60% 미만이면 점수는 `null`이다. `observed_signal_minutes`와 `expected_signal_minutes`는 신호별 시간을 합친 값이므로 실제 이동시간과 다를 수 있다.

비교 가능한 후보의 점수는 `혼잡 50 × (1 − 관측 위험도) + 시간 30 × (최단 후보 시간 ÷ 후보 시간) + 환승 20 ÷ (1 + 환승 수)`다. 이는 멘토 3차 가중치의 초기 구현이며, 최소 관측 범위 60%와 정규화 방식은 실제 후보 검증 후 조정할 정책값이다. 높은 점수가 유리하다. 후보 간 관측 범위가 크게 다를 때의 비교 보류, 허용 추가 소요시간, 최종 정렬은 아직 구현하지 않았다.

태경님 `2ed5ef6`의 `tmap_seoul_multi.json`은 합성 경로 3개다. 별도 모의 관측값을 주입한 단위 시험에서 A(혼잡한 빠른 버스)보다 B(지하철)가 높은 점수를 받고, C(연결 모호한 버스 환승)는 `insufficient`가 된다. 합성 경로나 모의 관측값을 실제 추천 근거로 표시하지 않는다.
