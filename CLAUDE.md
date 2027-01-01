# cellphone-ai

<!-- moai:managed:begin id=moai-workflow -->
## MoAI 프로젝트 사실 (관리 구간)

프로젝트 `cellphone-ai` · 도구: unspecified.
검사: `moai check affected`.
SPEC: `.moai/specs/` · 카드: `moai card list`.
새 프로젝트 스크립트는 `.moai/tools/`에 두세요(없으면 그때 만드세요).
<!-- moai:managed:end id=moai-workflow -->

## 작업 방식 (MoAI 간소화)

혼자 개발하는 작은 앱이라 MoAI 절차를 줄여서 쓴다. 위 관리 구간이나 MoAI 공통 규칙과 다르면 이 절을 따른다.

- 카드, 레인, 리더 세션, SPEC 문서, SPEC·세션 커밋 트레일러는 쓰지 않는다. 범위와 통과 조건은 대화에서 정하고, 변경 내용은 Git 커밋으로 남긴다.
- 계획, 조사, 구현, 문서 작업은 메인 세션이 직접 한다. 에이전트는 사용자가 요청하거나 아래 독립 검수를 할 때만 쓴다.
- 다음을 바꿀 때는 `main`에 합치기 전에 작성하지 않은 에이전트(`moai-audit`)가 검수한다.
  - Mac 키 입력과 입력창 제어
  - 전화 자동 수신과 허용 계정 확인
  - 웹 접속 범위와 보안
- 완료했다고 말하기 전에 테스트나 실제 실행으로 확인하고, 확인하지 못한 것은 그대로 밝힌다.
- `main` 머지, GitHub 푸시, 시스템 설정 변경, 되돌리기 어려운 작업은 먼저 사용자에게 묻는다.
- 공개 저장소다. 인증값, 계정 ID, Tailscale 주소, 개인 경로, 통화 녹음은 커밋하지 않는다. 설정값은 `.env`에 둔다.
