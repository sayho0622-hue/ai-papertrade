#!/usr/bin/env bash
# 기록 저장: 자기 시장 기록만 먼저 커밋하고, 요약 파일은 최신 기록으로 다시 만들어 올린다 (코인·주식 동시 저장 대비)
set -e
M=$1
BR=${2:-main}
git config user.name "papertrade-bot"
git config user.email "papertrade-bot@users.noreply.github.com"
git add -A data/$M
if git diff --cached --quiet; then echo "새 기록 없음"; git checkout -- . 2>/dev/null || true; exit 0; fi
git commit -q -m "모의투자 기록 $M $(TZ=Asia/Seoul date '+%Y-%m-%d %H:%M')"
git reset -q --hard HEAD
for i in 1 2 3 4 5; do
  git fetch -q origin $BR
  git rebase -q origin/$BR
  python -c "from papertrade import report, export; report.build(); export.write(); export.write_runs()"
  git add -A docs $(ls RESULTS.md 2>/dev/null)
  git diff --cached --quiet || git commit -q -m "요약 갱신 $M"
  if git push -q origin HEAD:$BR; then echo "저장 완료"; exit 0; fi
  git log -1 --format=%s | grep -q "^요약 갱신" && git reset -q --hard HEAD~1
  sleep $((i * 5))
done
exit 1
