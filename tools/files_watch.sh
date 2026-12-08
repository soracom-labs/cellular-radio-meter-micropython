#!/bin/zsh
# usage: files_watch.sh <after_epoch_ms> [harvest_files_dir]
# Waits (up to ~66 min) for a Harvest Files log newer than <after_epoch_ms> and prints its key lines.
# Needs soracom-cli with a profile that can read Harvest Files.
after=$1
dir=${2:-/radio-meter/rr/}
for i in $(seq 1 200); do
  L=$(soracom files list --scope private --path "$dir" --fetch-all 2>/dev/null | python3 -c "import json,sys;s=sys.stdin.read();d=json.loads(s[s.index('['):]);n=[f for f in d if f['lastModifiedTime']>$after];n.sort(key=lambda x:x['lastModifiedTime']);print(' '.join(f['filePath'] for f in n))")
  if [ -n "$L" ]; then
    for p in ${=L}; do echo "## $p"; soracom files get --scope private --path "$p" 2>/dev/null | grep -E "BOOT|CONFIG|REBASE|SWITCH|HARVEST|FILES|FATAL|AUTO|RATE_CAP|UPLOAD|NO_IP|DONE" | cut -c1-210; done
    exit 0
  fi
  sleep 20
done
echo timeout
