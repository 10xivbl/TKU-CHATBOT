#!/bin/zsh
# Rerun accuracy scoring until all 50 + 5 rows exist (each run resumes; Gemini 503s stop a run). Max 30 rounds, 10 min apart.
cd "${0:A:h}"
cnt() { [ -f "$1" ] && wc -l < "$1" | tr -d ' ' || echo 0; }
for try in $(seq 1 30); do
  n=$(cnt accuracy.jsonl); m=$(cnt fix/accuracy.jsonl)
  echo "$(date +%H:%M) round $try: main $n/50, fix $m/5"
  [ "$n" -ge 50 ] && [ "$m" -ge 5 ] && break
  [ "$n" -lt 50 ] && PYTHONUNBUFFERED=1 ../ragasvenv/bin/python -I accuracy.py 10000 >> accuracy.log 2>&1
  [ "$(cnt fix/accuracy.jsonl)" -lt 5 ] && PYTHONUNBUFFERED=1 ../ragasvenv/bin/python -I accuracy.py 10000 fix/answers.jsonl >> accuracy.log 2>&1
  [ "$(cnt accuracy.jsonl)" -ge 50 ] && [ "$(cnt fix/accuracy.jsonl)" -ge 5 ] && break
  sleep 600
done
echo "final: main $(cnt accuracy.jsonl)/50, fix $(cnt fix/accuracy.jsonl)/5"
