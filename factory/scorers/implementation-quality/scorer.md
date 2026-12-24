---
name: Implementation Quality
description: implement 단계가 테스트 근거가 있는 최소 변경을 만들었는지 평가한다.
stages:
  - implement
labels:
  - value: approve
    score: 1.0
    description: 변경이 집중되어 있고 pytest 통과 결과가 포함되어 있다.
  - value: insufficient_evidence
    score: 0.5
    description: 변경은 그럴듯하지만 테스트 결과나 경계 조건 검증이 부족하다.
  - value: block
    score: 0.0
    description: 정확성 문제가 있거나 요청 범위 밖 파일을 수정했다.
passingScore: 0.8
samplingRate: 100
---
# 채점 기준

완료된 `implement` 단계 실행을 엄격한 메인테이너처럼 평가한다.

1. 변경이 요청 범위만 다루는가
2. `pytest` 가 실행되었고 통과 결과가 대화에 남아 있는가
3. 그대로 받아들일 수준이면 `approve`, 검증이 부족하면 `insufficient_evidence`, 문제가 있으면 `block`
