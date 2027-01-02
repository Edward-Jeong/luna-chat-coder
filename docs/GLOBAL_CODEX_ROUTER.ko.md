# Luna 전역 자연어 Codex 실행기

## 작동 범위

**한 번 설치한 `luna` 명령을 PC의 모든 개발 프로젝트에서 사용합니다.** 프로젝트별 `AGENTS.md`, `.agents/skills/`, `.codex/config.toml`, `hooks.json`은 수정하거나 복제하지 않습니다. 현재 디렉터리의 Git 저장소 루트를 확인한 다음 **그 디렉터리를 작업 폴더로 Codex CLI를 실행**하므로 기존 프로젝트 정책과 샌드박스·승인 설정은 Codex가 그대로 적용합니다.

`luna`는 사용자 요청을 받아 **각 실행 전에** 기존 Luna Model Router로 `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.1-sol`, `gpt-6-astra` 중 하나와 reasoning 수준을 선택합니다. 실행 중 모델을 임의로 교체하지 않습니다. `codex exec --json`의 `thread.started` 식별자를 프로젝트별로 보존하며, 후속 자연어 입력은 `codex exec resume SESSION_ID`로 이어갑니다. 서로 다른 프로젝트 간 대화는 공유하지 않습니다.

**기존 Codex 데스크톱 앱의 메인 모델 자동 전환은 지원하지 않습니다.** 메인 모델 실행 전 선택은 별도 `luna` 실행기만 지원합니다. 대신 선택형 [앱 자연어 입력 연동](#codex-앱-자연어-입력-연동-선택형)을 활성화하면 일반 입력마다 동일한 분배 규칙의 판단을 Codex에 전달할 수 있습니다.

## Windows PC에 한 번 설치

Python 3.10 이상과 로그인된 Codex CLI가 필요합니다. **관리자 권한이나 별도 API 키는 필요하지 않습니다.** Codex CLI의 기존 로그인 및 사용 한도를 사용합니다.

```powershell
# Luna 소스가 저장된 폴더에서 실행
cd C:\path\to\luna-chat-coder
git pull --ff-only origin main

# 설치가 바꿀 파일만 미리 확인
python .\scripts\install_luna_global.py --dry-run

# 사용자 경로에만 설치, 현재 프로젝트 설정은 변경하지 않음
python .\scripts\install_luna_global.py --add-to-user-path
```

`--add-to-user-path`는 Windows 계정의 **사용자 PATH(HKCU)** 에 `~\.codex\luna\bin`을 추가합니다. 관리자 권한은 필요하지 않습니다. 적용 후 새 PowerShell 창을 열어 `luna doctor`를 확인하십시오. 회사 정책으로 PATH 수정이 제한된 경우 옵션 없이 설치하고 `& "$env:USERPROFILE\.codex\luna\bin\luna.cmd"`으로 사용할 수 있습니다. `CODEX_HOME`을 사용 중이라면 설치·실행 과정에서 동일한 환경 변수를 유지하십시오.

## 모든 프로젝트에서 자연어 대화

```powershell
cd C:\Projects\MyProduct
luna
```

이후 다음처럼 **자연어만 입력**합니다. 자연어 원문은 Codex 명령행 인수가 아니라 표준 입력(`PROMPT=-`)으로 전달해 Windows 배치 실행 경로에서도 셸 구문으로 해석되지 않도록 합니다.

```text
Luna> 로그인 오류 원인을 분석해 줘
Luna> 방금 분석을 바탕으로 수정하고 테스트해 줘
Luna> 변경 파일을 보안 관점에서 검토해 줘
```

매 입력마다 모델을 재판단하며, 동일 프로젝트의 Codex 대화 식별자를 이어 사용합니다. 위험도가 명시적으로 높았던 대화에서는 자동으로 낮추지 않으므로 과도한 비용이 발생한다면 `:new`로 새 세션을 시작하십시오.

다른 프로젝트는 그 프로젝트로 이동한 후 `luna`를 실행하면 됩니다. `--project`로 직접 지정할 수도 있습니다.

```powershell
luna --project C:\Projects\OtherProject
luna --project C:\Projects\OtherProject "설정 오류 분석해 줘"
luna --plan "전체 인증 모듈 재설계"
luna --risk critical "인증 우회 취약점을 수정해 줘"
```

모델 선택만 확인하는 `--plan`은 Codex를 실행하지 않아 토큰을 사용하지 않습니다. `luna doctor`는 Codex CLI 경로, 프로젝트, 세션 보유 여부를 보여줍니다. `luna new` 또는 대화 중 `:new`는 **Luna의 후속 대화 포인터만 초기화**하며 Codex 원본 대화 기록은 지우지 않습니다. `:exit`로 종료합니다.

## Codex 앱 자연어 입력 연동 (선택형)

기존 Codex 앱에서 별도 `luna` 명령 없이 사용하려면 **한 번만** 사용자 범위의 `UserPromptSubmit` 훅을 등록합니다. 훅은 현재 자연어 요청을 표준 입력으로 받아 동일한 `select_model()` 규칙으로 분류하고, 모델/추론 수준/업무 유형을 추가 컨텍스트로 전달합니다. 다른 Codex 프로세스나 API를 실행하지 않습니다.

### 등록 방법

1. 위 전역 실행기 설치/갱신을 먼저 수행합니다. 훅은 설치된 `$CODEX_HOME/luna/runtime/luna_model_router.py`를 재사용합니다. 예약 정책 업데이트만으로는 실행 파일이 갱신되지 않습니다.
2. 다음 예제를 참고해 `$CODEX_HOME/hooks.json`에 한 개의 훅을 등록합니다. 기본 경로는 Windows의 `%USERPROFILE%\.codex\hooks.json`, macOS/Linux의 `~/.codex/hooks.json`입니다. 기존 파일이 있는 경우 백업한 뒤 **기존 객체의 `hooks.UserPromptSubmit` 배열에 해당 그룹만 추가**합니다. 같은 훅을 중복 등록하지 말고, `config.toml`에서 이미 훅을 관리한다면 그 형식을 유지합니다. 설치기는 훅 설정을 자동 수정하지 않습니다.
3. 예제 경로를 실제 Python 실행 파일과 설치된 라우터의 절대 경로로 바꿉니다. Windows PowerShell에서는 작은따옴표와 호출 연산자 `&`를 사용합니다. 작은따옴표가 경로에 있다면 두 개로 이스케이프합니다. JSON 문자열 내부의 백슬래시는 두 개로 작성합니다.

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 -I -B '/home/USER/.codex/luna/runtime/luna_model_router.py' app-hook",
            "commandWindows": "& 'C:\\Python\\python.exe' -I -B 'C:\\Users\\USER\\.codex\\luna\\runtime\\luna_model_router.py' app-hook",
            "timeout": 5,
            "statusMessage": "Luna model routing"
          }
        ]
      }
    ]
  }
}
```

4. Codex 앱을 새로 열고 composer의 **Review hooks** 또는 **Settings > Hooks**에서 실제 명령과 파일 위치를 검토하고 신뢰합니다. 기존 신뢰·권한·샌드박스 설정을 해제하지 않습니다. 이 기능은 사용자 로컬 훅을 지원하는 환경에 한정되며, 일반 CLI 입력에도 같은 사용자 훅이 적용될 수 있습니다.

### 동작과 확인

| 앱에 입력할 일반 요청 | 분배 판단 (메인 모델 변경 아님) |
|---|---|
| 취약점 공지 요약해줘 | gpt-6-luna / low |
| README 오타 수정해줘 | gpt-6.1-terra / medium |
| 신규 기능 개발 및 테스트 | gpt-6.1-sol / medium |
| 장애 원인 분석 | gpt-6.1-sol / high |
| 전체 시스템 설계 | gpt-6-astra / high |

- **메인 모델은 앱에서 선택한 그대로 유지됩니다.** 분배 판단을 참고하며, 독립 작업이나 필수 리뷰처럼 원래 위임이 필요한 경우에만 해당 작업에 적합하고 가용한 모델/추론 수준을 네이티브 서브에이전트의 지원되는 설정으로 적용합니다. 역할별 고정 모델과 명시적 사용자 선택을 우선하고, 작은 요청을 모델 변경 목적으로 별도 에이전트에 보내지 않습니다. 서브에이전트가 지원되지 않으면 기존 방식으로 수행합니다.
- 문구 기반 최초 판단이므로 대화 맥락, 실제 파일 수, 위험도, 검증된 프로젝트 이력에 따른 자동 보정까지는 지원하지 않습니다. “Q1 진행해줘”와 같은 후속 요청은 기존 맥락을 우선합니다. 실제 서브에이전트 실행 모델이나 토큰 절감은 이 판단만으로 입증되지 않습니다.
- 훅 stdin의 현재 원문은 메모리에서만 처리하고 출력하거나 저장하지 않습니다. 별도의 대화 기록, 계정정보, 사용량 파일은 읽지 않으며 입력에 포함된 경로나 세션 식별자도 재사용하지 않습니다. 훅은 앱 예산을 제한하거나 사용량을 기록하지 않습니다. 잘못된 입력은 아무 정책도 추가하지 않고 정상 입력을 계속 진행하도록 반환합니다.
- 제거: 사용자가 추가한 해당 훅 그룹만 삭제한 다음 새 Codex 세션을 시작합니다. 전역 실행기 제거 전에 훅부터 제거하십시오. 기존 다른 훅·정책·세션·사용량은 유지합니다.

### 사용자 환경 검증

등록 전에 설치된 훅이 유효한 JSON을 출력하는지 확인합니다(모델 호출 없이 실행).

Windows PowerShell:

```powershell
$homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$env:USERPROFILE\.codex" }
'{"hook_event_name":"UserPromptSubmit","prompt":"Implement feature"}' |
    python -I -B "$homeDir\luna\runtime\luna_model_router.py" app-hook
```

macOS/Linux:

```bash
printf '%s' '{"hook_event_name":"UserPromptSubmit","prompt":"Implement feature"}' |
  python3 -I -B "${CODEX_HOME:-$HOME/.codex}/luna/runtime/luna_model_router.py" app-hook
```

반환값의 `hookSpecificOutput.hookEventName`이 `UserPromptSubmit`이고 `additionalContext`에 `gpt-6.1-sol, reasoning=medium`이 포함되어야 합니다. 이후 앱에서 훅 검토/신뢰를 완료하고 새 세션에서 위 일반 요청 중 하나를 입력합니다. 훅 실행 표시와 판단 내용을 확인하십시오. 실제 독립 위임이 정당한 작업에서만 서브에이전트의 실행 모델/추론 수준을 앱 기록으로 확인합니다. 현재 메인 모델은 변경되지 않아야 합니다. 실제 모델 이용·사용량 발생이 가능한 이 앱 검증은 로컬 JSON 테스트와 구분합니다.

공식 문서: <https://learn.chatgpt.com/docs/hooks>, <https://learn.chatgpt.com/docs/agent-configuration/subagents>, <https://learn.chatgpt.com/docs/cli/reference>.

## 통합 사용량과 결과 기록

어느 프로젝트에서 실행하더라도 동일한 사용자별 데이터에 기록됩니다.

- 사용량: `$CODEX_HOME/luna/usage.jsonl` 또는 기본 `~/.codex/luna/usage.jsonl`
- 세션: `$CODEX_HOME/luna/sessions/<프로젝트 경로 해시>.json`
- 기록 항목: 선택 모델, reasoning, 실제 `turn.completed.usage` 토큰, 실행 상태, 명시된 검증 결과, 프로젝트 경로 해시
- **저장하지 않는 항목:** 사용자 자연어 원문, 코드, 실제 프로젝트 경로, API 키, Codex 원시 실행 로그

```powershell
luna stats
luna verify <RUN_ID> passed
luna verify <RUN_ID> failed reasoning
```

`RUN_ID`는 실행 마지막에 표시됩니다. **Codex 종료코드 0은 자동으로 검증 통과로 해석하지 않습니다.** 테스트·리뷰 근거가 있을 때만 `verify`로 확인합니다. 검증된 실패 이력에 한해 다음 작업의 모델 선택을 보정합니다. `stats`의 USD 금액은 API **상당액 추정치**이며 Plus/Codex 구독 결제액이나 크레딧 잔량이 아닙니다.

동일 프로젝트에서 두 개의 Luna 프로세스가 동시에 동일 대화 포인터를 수정하지 않도록 잠금 파일을 사용합니다. 비정상 종료 후 잠금이 남으면 다른 실행이 없는지 확인한 뒤 해당 `<해시>.lock` 파일만 정리하십시오.

## 유지보수 및 제거

템플릿이 업데이트되더라도 PC의 설치본은 자동 갱신되지 않습니다. 해당 소스에서 `git pull` 후 설치 명령을 다시 실행하면, **이전 설치 관리 파일이 사용자에 의해 수정되지 않은 경우에만** 갱신합니다. 수정된 파일이나 동일 이름의 다른 파일을 발견하면 덮어쓰지 않고 오류를 출력합니다.

```powershell
python .\scripts\install_luna_global.py --uninstall
```

제거해도 사용량, 대화 포인터, Codex 원본 세션, 프로젝트별 정책은 보존합니다. Windows 사용자 PATH의 항목은 필요한 경우 사용자 환경변수 설정에서 직접 제거할 수 있습니다.

## 검증 및 제한

```powershell
python -m unittest discover -s tests -v
python -m py_compile scripts\luna_workspace.py scripts\install_luna_global.py
```

각 환경에서 선택 모델의 사용 가능 여부가 달라 Codex 자체가 특정 모델을 거부할 수 있습니다. 이 경우 **과금이나 품질에 영향을 줄 수 있는 임의 대체 모델로 자동 재시도하지 않으며** 원래 오류를 전달합니다. 현재 배포본은 Codex CLI의 비대화형 실행 경로이므로 기본 Codex 데스크톱 앱의 대화 UI와 기능적으로 동일하지 않고, 실시간 TUI의 승인 요청 UX도 그대로 제공하지 않습니다. 이 점은 각 프로젝트의 Codex 보안 설정을 변경하지 않기 위한 제약입니다.

## 최근 30일 진단과 선택형 예산

설치하기 전에도 저장소 루트에서 아래 첫 명령으로 점검할 수 있습니다. 전역 정책 업데이트는 실행기와 모델 분류 스크립트를 갱신하지 않습니다. 새 실행기를 적용하려면 위 설치 절차를 다시 실행하십시오.

```powershell
python -B .\scripts\luna_usage_audit.py --days 30
# 새 버전 설치 후
luna --usage
luna --daily-tokens 100000
```

- 진단은 로컬 세션과 보관 세션의 누적 입력·출력 차이를 모델, 작업 디렉터리 별칭, 추정 업무 유형, UTC 날짜별로 표시합니다. 원문과 경로를 출력하지 않습니다. 별칭은 실행마다 달라질 수 있습니다. 최초 관측 이전 이력이 잘리거나 세션이 분기된 경우 오차가 생길 수 있습니다.
- 저장소에서 진단하면 설치된 실행 파일 두 개를 진단 도구와 같은 폴더의 소스와 비교합니다. 설치본에서 실행하면 자기 자신과의 비교이므로 최신 여부를 알 수 없습니다.
- 루나 기록은 요청 모델 기준입니다. 세션과 기록이 겹칠 수 있으므로 더하거나 두 값의 비율을 적용률로 해석하지 마십시오. 누락 경고는 전체 파일 기준입니다. 빈 결과는 사용량 미확인입니다.
- 예산 예시 100000은 이 옵션으로 실행하는 동안 현재 프로젝트의 루나 전역 실행 기록에만 적용됩니다. UTC 자정부터 완료 시각 기준 입력(캐시 포함)과 출력 합이 기준 이상이면 다음 호출 전에 멈춥니다. 한 번의 실행으로 초과할 수 있습니다. 사용량 누락 또는 손상된 기록이 있는 경우에도 중지하므로 기록을 확인하십시오. 기본값은 제한 없음입니다. 앱과 별도 CLI 사용량이나 구독 잔액을 제어하지 않습니다.
- 다른 작업으로 전환할 때 대화형 명령 `:new`로 이전 대화 재사용을 중단할 수 있습니다. 기존 대화는 삭제되지 않습니다.

## Doll 로컬 모니터링 (선택형)

기존 세션 진단과 별개로 실제 모델 요청 관측 및 전후 기간 비교를 추가할 수 있습니다. [Doll 로컬 모니터링](DOLL_MONITORING.ko.md)의 등록·보고서 생성·운영 안내를 참고하십시오. `app-hook` 자체는 계속 읽기 전용이며, 별도 PostModelRequest 훅에 신뢰를 부여한 경우에만 로컬 관측값이 저장됩니다.
