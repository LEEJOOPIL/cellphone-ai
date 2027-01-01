# Catcher

받아쓰기 앱이 입력한 글을 받아 서버에 넘기는 작은 입력창이다. 서버의 명령에 따라 창에 커서를 두고 받아쓰기 단축키를 누른다.

## 빌드와 실행

Xcode 없이 Command Line Tools만 있으면 된다. 아래 명령은 `catcher/` 폴더에서 실행한다.

```sh
swift test
./build.sh
open .build/Catcher.app
```

옵션은 `open .build/Catcher.app --args` 뒤에 붙인다.

| 옵션 | 설명 |
| --- | --- |
| `--socket PATH` | 소켓 경로. 기본값은 `~/Library/Application Support/CellphoneAI/catcher.sock` |
| `--shortcut KEYS` | 받아쓰기 단축키. 기본값은 `ctrl+opt+cmd+d`이며, 받아쓰기 앱에도 같은 단축키를 지정해야 한다 |
| `--dry-run` | 단축키를 누르지 않고 로그만 남긴다. 손쉬운 사용 권한이 있는 것으로 본다 |

## 손쉬운 사용 권한

단축키를 누르려면 시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용(macOS 27에서는 "기기 제어 및 데이터 접근")에서 Catcher를 허용해야 한다. 권한이 없으면 앱을 켤 때 macOS가 요청 창을 띄우고 목록에 Catcher를 추가한다.

- 이 앱은 애드혹 서명을 쓰므로 다시 빌드하면 macOS가 다른 앱으로 보고 권한을 다시 요구할 수 있다. 목록에서 켜져 있는데도 동작하지 않으면 `tccutil reset Accessibility com.cellphoneai.catcher`로 예전 항목을 지우고, 앱을 다시 켠 뒤 허용한다.
- 터미널에서 실행 파일을 직접 실행하면 권한이 터미널 기준으로 적용될 수 있으므로 `open`으로 실행한다.

## 통신 규격

Unix 도메인 소켓으로 UTF-8 JSON을 한 줄에 하나씩 주고받는다. 클라이언트는 한 번에 하나만 연결할 수 있고, 보내는 한 줄은 64KiB까지다.

| 명령 | 동작 |
| --- | --- |
| `{"cmd":"ping"}` | `pong`으로 답한다 |
| `{"cmd":"begin","id":"…"}` | 글을 지우고 창에 포커스를 둔 뒤 단축키를 누른다. 성공하면 `started`, 실패하면 오류만 보내고 구간을 시작하지 않는다 |
| `{"cmd":"end","id":"…"}` | 단축키를 다시 눌러 멈춘다. `stopped` 뒤에도 정리된 글이 `text`로 온다. 단축키를 누르지 못하면 오류를 보내고 받아쓰는 상태로 남으므로 다시 보낸다 |
| `{"cmd":"close","id":"…"}` | `end` 뒤에 구간을 끝낸다. 글을 지우고 원래 쓰던 앱으로 포커스를 돌려준다. 성공하면 답이 없다 |
| `{"cmd":"cancel","id":"…"}` | 받아쓰는 중이면 멈추고 `stopped`로 답한 뒤, 늦게 들어오는 글을 버린다. 다 끝나면 `idle`을 보낸다. 단축키를 누르지 못했을 때는 `end`와 같다 |

| 이벤트 | 뜻 |
| --- | --- |
| `{"event":"pong","accessibility":true,"version":"…"}` | 권한 상태와 앱 버전 |
| `{"event":"started","id":"…"}` | 받아쓰기 시작 |
| `{"event":"stopped","id":"…"}` | 받아쓰기 멈춤 |
| `{"event":"idle","id":"…"}` | 취소한 구간이 완전히 끝나 새 `begin`을 받을 수 있음 |
| `{"event":"text","id":"…","text":"…"}` | 글이 바뀔 때마다 보내는 전체 글 |
| `{"event":"focus_lost","id":"…"}` | 구간 도중이나 취소한 글을 버리는 중에 창이 포커스를 잃음. 이때 들어오는 글은 다른 앱에 찍힐 수 있다 |
| `{"event":"error","code":"…","message":"…","id":"…"}` | 오류. `id`는 없을 수 있다 |

오류 코드는 `accessibility_missing`, `focus_failed`, `bad_request`, `busy`, `wrong_id`, `shortcut_failed`이다.

- `cancel` 뒤에는 글이 5초 동안 더 들어오지 않을 때까지 창이 포커스를 잡고 기다렸다가 원래 앱으로 돌아간다. 그전에 보낸 `begin`은 `busy`로 거절한다. 5초보다 늦게 들어온 글은 구분하지 못한다.
- 받아쓰는 중에 연결이 끊기면 단축키를 한 번 눌러 멈추고 `cancel`과 같은 상태가 된다. 단축키를 누르지 못하면 5초마다 다시 누른다.
- `close`는 글이 더 바뀌지 않을 때 보내야 한다. 그 뒤에 들어온 글은 원래 쓰던 앱에 찍힌다.
