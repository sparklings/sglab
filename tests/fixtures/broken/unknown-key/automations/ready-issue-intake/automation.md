---
displayName: Ready Issue Intake
triggers:
  - provider: github
    event: issue_labeled
    filter:
      repos:
        - sglab-learning/memo-app
      labels:
        in:
          - factory-ready
---
`factory-ready` 라벨이 붙은 이슈를 받아 blueprint 를 따라 진행시킨다.
결과로 만들어진 스펙이나 변경 요약을 이슈에 링크한다.
