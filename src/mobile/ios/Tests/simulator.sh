#!/bin/bash
# Takes only deterministic, isolated demo data. Never read runner secrets or real SSH profiles.
set -euo pipefail
device=${1:-both}
case "$device" in
  both) devices=(iPhone iPad) ;;
  iPhone|iPad) devices=("$device") ;;
  *) echo "Expected iPhone, iPad or both" >&2; exit 2 ;;
esac
out="$PWD/.sim-results"
mkdir -p "$out"
screencheck="$out/check-screen"
if [[ ! -x "$screencheck" ]]; then
  xcrun swiftc Tests/ScreenCheck.swift -o "$screencheck"
fi
app="$PWD/build/Build/Products/Debug-iphonesimulator/RemoteAnything.app"
bundle=io.remoteanything.mobile.ios
test -f "$app/probe.py"
test -f "$app/events.py"
test -d "$app/PlugIns/Monitor.appex"
choose() {
  xcrun simctl list devices available -j | python3 -c '
import json,sys
choices=[]
for r,devices in json.load(sys.stdin)["devices"].items():
    if "iOS-" not in r: continue
    for d in devices:
        if not d["name"].startswith(sys.argv[1]): continue
        # Prefer the stable iOS 18 runtime on Intel, where the latest runtime
        # can take many minutes to boot. Still exercise a newer runtime if needed.
        choices.append(("iOS-18-" in r, r, "Pro" in d["name"], "13-inch" in d["name"],d["name"],d["udid"]))
print(max(choices)[-1])' "$1"
}
capture() {
  local name=$1
  shift
  local pid
  pid=$(xcrun simctl launch --terminate-running-process "$target" "$bundle" -demo -AppleLanguages '(zh-Hans)' -AppleLocale zh_CN "$@" | awk '{print $NF}')
  local shot="$out/$device/$name.png" retry=0
  if [[ "$name" == evaluation ]]; then
    local data
    data=$(xcrun simctl get_app_container "$target" "$bundle" data)
    for _ in {1..60}; do
      if [[ -f "$data/tmp/checked-evaluation-$pid" ]]; then break; fi
      kill -0 "$pid" || break
      sleep 1
    done
    if [[ ! -f "$data/tmp/checked-evaluation-$pid" ]]; then
      xcrun simctl io "$target" screenshot "$shot"
      echo "::error::Could not verify both model evaluation checkpoints in WebKit."
      exit 1
    fi
  fi
  if [[ "$name" == tablet ]]; then sleep 24; else sleep 11; fi
  while true; do
    xcrun simctl io "$target" screenshot "$shot"
    if "$screencheck" "$shot" "$name"; then break; fi
    if ! kill -0 "$pid" || (( ++retry >= 10 )); then
      echo "::error::Demo screen did not finish rendering ($name)"
      exit 1
    fi
    sleep 4
  done
  printf '%-15s ' "$name" >> "$out/$device/$device-rss.txt"
  ps -o pid=,rss=,comm= -p "$pid" >> "$out/$device/$device-rss.txt" || {
    echo "::error::Simulator process exited unexpectedly ($name)"
    exit 1
  }
}
for device in "${devices[@]}"; do
  target=$(choose "$device")
  echo "Testing $device ($target)"
  mkdir -p "$out/$device"
  xcrun simctl list devices available
  xcrun simctl bootstatus "$target" -b
  xcrun simctl install "$target" "$app"
  xcrun simctl ui "$target" appearance light
  xcrun simctl status_bar "$target" override --time 09:41 --batteryState charged --batteryLevel 100
  if [[ "$device" == iPhone ]]; then
    capture resources -pane 0 -check-session-lifetimes
    capture evaluation -check-evaluation
    capture training -pane 1
    capture terminal -pane 2
    capture files -pane 3
    capture tools -pane 4
    capture notifications -pane 1 -notices
    xcrun simctl ui "$target" appearance dark
    capture dark -pane 1
  else
    capture tablet -pane 1
    capture evaluation -check-evaluation
  fi
  xcrun simctl shutdown "$target"
done
