#!/bin/bash
# mac_build.sh <exported Xcode project folder> : builds it on the Mac without signing and prints the errors and the Swift package versions.
set -e
tar cf - -C "$1" . | ssh riseon-mac 'rm -rf ~/Temp/nettrial && mkdir -p ~/Temp/nettrial/ios && tar xf - -C ~/Temp/nettrial/ios'
ssh riseon-mac 'export LANG=en_US.UTF-8 PATH=/opt/homebrew/bin:$PATH; cd ~/Temp/nettrial/ios
target="-project Unity-iPhone.xcodeproj"
# The Podfile stays in the export, often with no pod in it.
if grep -q "^ *pod " Podfile 2>/dev/null; then pod install || exit 1; target="-workspace Unity-iPhone.xcworkspace"; fi
for i in 1 2 3; do
  xcodebuild ${=target} -scheme Unity-iPhone -configuration Release -destination generic/platform=iOS -derivedDataPath ~/Temp/nettrial/dd CODE_SIGNING_ALLOWED=NO build > ~/Temp/nettrial/build.log 2>&1; rc=$?
  grep -q "failed downloading" ~/Temp/nettrial/build.log || break
  sleep 20
done
echo rc=$rc
grep -E "error:|depends on|Undefined symbol|duplicate symbol|BUILD (SUCC|FAIL)|ld: " ~/Temp/nettrial/build.log | sort -u | cut -c1-600 | head -30
find . -name Package.resolved | head -1 | xargs -I{} python3 -c "import json,sys; [print(p[\"identity\"], p[\"state\"].get(\"version\")) for p in json.load(open(sys.argv[1]))[\"pins\"]]" {}'
