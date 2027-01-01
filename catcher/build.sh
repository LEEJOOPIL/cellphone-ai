#!/bin/sh
# .build/Catcher.app을 만든다. 손쉬운 사용 권한은 앱 번들에 붙으므로 실행 파일만으로는 부족하다.
set -eu
cd "$(dirname "$0")"

swift build -c release --product Catcher
binary="$(swift build -c release --show-bin-path)/Catcher"

app=.build/Catcher.app
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/Info.plist"
cp "$binary" "$app/Contents/MacOS/Catcher"
codesign --force --sign - "$app"
echo "만들었습니다: catcher/$app"
