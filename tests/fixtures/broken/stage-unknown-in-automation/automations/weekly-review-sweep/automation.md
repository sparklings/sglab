---
displayName: Weekly Review Sweep
stage: nowhere
triggers:
  - provider: schedule
    event: cron_fired
    schedule:
      name: weekly
      cron: "0 0 * * 1"
---
지난주에 병합된 변경 가운데 리뷰 단계를 거치지 않은 것이 없는지 점검한다.
