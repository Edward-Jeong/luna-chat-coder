# Doll용 Codex 로컬 모델·토큰 모니터링

## 작동 범위와 데이터 경계

이 기능은 선택형이며, **사용자의 PC에서만** 기존 Codex 세션과 Luna 실행 기록을 분석합니다. 현재 사용 중인 메인 모델이나 보안 설정을 변경하지 않습니다. 네트워크로 보고서를 전송하거나 Drive/GitHub/Notion에 동기화하지 않습니다.

| 관측원 | 제공하는 정보 | 제한 |
|---|---|---|
| Codex 세션과 보관 세션 | 기록된 모델, 프로젝트 별칭, 추정 업무 유형, 사용량, 날짜별 합계 | 스냅샷 누락/분기/압축 등으로 정확도가 제한됩니다. 프로젝트 별칭은 집계 시점의 로컬 별칭입니다. |
| Luna 실행 기록 | 요청 모델, 업무 유형, 관측 토큰 | 위 세션과 중복될 수 있습니다. |
| 선택형 PostModelRequest 훅 | 실제 모델 요청 이벤트의 모델, 서브에이전트 ID 제공 여부, 상태, 사용량 | 요청 시도 단위이며 고유 턴이 아닙니다. 훅 미등록/미신뢰/미지원/누락 시 미확인입니다. |

세 관측원은 중복될 수 있으므로 합산하지 않습니다. 기존 세션 원문은 업무 분류에 필요한 범위에서 메모리로만 처리하고 파일이나 보고서에 복제하지 않습니다. 모든 관측원의 모델 이름은 검토된 슬러그만 출력하며 사용자 지정·미등록 모델은 unknown으로 묶습니다. 새 훅 기록에는 UTC 시각, 검토된 모델 슬러그(그 외 unknown), 상태, 에이전트 식별자 제공 여부 및 입력·출력 토큰만 포함합니다. 원문, 프로젝트 경로, 세션/턴/에이전트 ID, 오류 문자열, 인증정보는 저장하지 않습니다.

## 선택형 실제 모델 관측

[전역 실행기 설치](GLOBAL_CODEX_ROUTER.ko.md)로 최신 runtime 파일을 갱신한 후, 기존 사용자 훅 설정의 `hooks.PostModelRequest` 배열에 아래 그룹을 한 번만 추가합니다. 기존 훅은 백업하고 유지합니다. 예제의 절대 경로를 실제 경로로 바꾸고, Codex 앱에서 명령과 대상 파일을 검토해 신뢰하십시오. 루트 앱 및 지원되는 서브에이전트 요청에만 해당하며, 기존 `UserPromptSubmit` 훅과 별개입니다.

```json
{
  "hooks": {
    "PostModelRequest": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/python3 -I -B '/home/USER/.codex/luna/runtime/luna_model_router.py' model-observation-hook",
            "commandWindows": "& 'C:\\Python\\python.exe' -I -B 'C:\\Users\\USER\\.codex\\luna\\runtime\\luna_model_router.py' model-observation-hook",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

로컬 저장 경로: `$CODEX_HOME/luna/model_observations.jsonl`. 기본 홈은 `%USERPROFILE%\.codex` 또는 `~/.codex`입니다. CODEX_HOME은 절대 로컬 경로로 유지하십시오. 심볼릭 링크/정션/UNC 경로 및 하드링크·비정규 파일 대상은 거부합니다. 매핑 드라이브/OS 동기화 구성까지 자동 판별하지 못하므로 실제 로컬 비동기화 디렉터리인지 직접 확인하십시오. 사용량 필드가 없거나 잘못되면 미확인(null)으로 남깁니다. agent_id가 없다고 메인 에이전트라고 단정하지 않으며, 중복 훅 등록 시 관측 건수는 중복될 수 있습니다. 진단 훅 오류는 앱 요청을 막지 않습니다.

공식 훅 사양: <https://learn.chatgpt.com/docs/hooks> (PostModelRequest).

## 로컬 집계와 Doll용 보고서

Windows PowerShell:

```powershell
$homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$env:USERPROFILE\.codex" }
$script = Join-Path $homeDir 'luna\runtime\luna_usage_audit.py'
python -B "$script" --home "$homeDir" --days 30 --monitor --save-monitor
```

macOS/Linux:

```bash
home_dir="${CODEX_HOME:-$HOME/.codex}"
python3 -B "$home_dir/luna/runtime/luna_usage_audit.py" --home "$home_dir" --days 30 --monitor --save-monitor
```

`--monitor`는 최근 30일과 직전 30일(서로 겹치지 않음)을 비교하며, `--days 7`로 주간 단위도 가능합니다. `--save-monitor`를 생략하면 읽기 전용 stdout 결과만 생성됩니다. 지정하면 `$CODEX_HOME/luna/monitor/report.json`에 최신 집계를 원자적으로 교체 저장합니다. 원본 세션, 예산 및 앱 설정은 바꾸지 않습니다.

- `current`: 기간 내 모델별/프로젝트별/업무 유형별 토큰, 요청 상태 및 에이전트 관측.
- `previous`: 동일 기간의 직전 관측 결과.
- `trend`: 각 관측원별 실제 기록 토큰 변화량 및 변화율. 데이터 부족은 null.
- `review_signals`: 문구 기반 추천 티어보다 높은 기록 모델의 토큰, 입력 비중, 완료되지 않은 요청의 관측 토큰, 사용량 누락 건수.
- `report_generated_at_utc`: 보고서 최신성 확인용. 누락 시 최신 보고서라고 간주하지 않습니다.

추천 티어와 기록된 모델 비교는 동일한 `select_model()`의 문구 기반 재계산이며 훅이 실제 실행됐다는 증거가 아닙니다. 문맥이 필요한 후속 요청, 다른 계정 모델, 고위험 작업 등은 정확한 평가가 어려울 수 있습니다. 높은 티어가 항상 낭비는 아니며, 실패/취소 요청도 필요 비용일 수 있습니다. 전후 토큰 차이는 작업량·난이도·관측 범위 변화의 영향을 받으므로 인과적인 절감률이나 구독 결제 금액이 아닙니다. 실제 절감 효과는 동일 업무/품질 조건에서 비교 검증해야 합니다.

## Windows 선택형 일일 집계

Windows PC에서 위 수동 집계가 성공한 다음, 매일 09:35에 로컬 보고서를 갱신하도록 등록하려면 다음 명령을 실행합니다. 현재 사용자 권한으로 동작하며, 동일 이름의 기존 작업은 덮어쓰지 않습니다. PC가 꺼져 있거나 로그아웃 상태라면 실행되지 않을 수 있습니다.

```powershell
$taskName = 'Luna-Codex-Local-Monitor'
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw "기존 예약 작업이 있습니다. 설정을 확인하세요."
}
$homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$env:USERPROFILE\.codex" }
$script = Join-Path $homeDir 'luna\runtime\luna_usage_audit.py'
if (!(Test-Path -LiteralPath $script -PathType Leaf)) {
    throw 'Luna 최신 runtime을 먼저 설치하세요.'
}
$python = (Get-Command python -CommandType Application -ErrorAction Stop).Source
$arg = '-B "{0}" --home "{1}" --days 30 --monitor --save-monitor' -f $script, $homeDir
$action = New-ScheduledTaskAction -Execute $python -Argument $arg
$trigger = New-ScheduledTaskTrigger -Daily -At 09:35
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTaskInfo -TaskName $taskName
```

중지 시 `Disable-ScheduledTask -TaskName 'Luna-Codex-Local-Monitor'`를 사용합니다. 더 이상 모델 요청을 관측하지 않으려면 추가한 PostModelRequest 그룹만 제거하고 Codex 새 세션을 엽니다. 기존 파일은 자동 삭제하지 않습니다. 관측 이벤트 로그는 요청마다 한 줄씩 증가하므로 보관 기간과 크기는 사용자가 주기적으로 확인합니다.

## Doll의 로컬 읽기 계약

Doll에게 사용자 PC의 로컬 파일을 읽을 권한이 있는 경우에만 다음 지시를 사용합니다. 이 문서는 Doll의 실제 권한 부여나 클라우드 자동화를 대신하지 않습니다.

> 로컬 CODEX_HOME 아래 `luna/monitor/report.json`만 읽어 최신 생성시각을 확인하고, 모델별·프로젝트별 소비량 및 전후 토큰 변화를 짧게 보고해 줘. 세 관측원을 합산하지 말고, 추정 추천 티어 불일치·입력 비중·실패/취소 토큰은 조사 후보로만 설명해 줘. 실제 사용량이나 최신 보고서가 없으면 미확인이라고 표시해 줘. 원본 대화, 회사 파일, 인증정보를 열거나 외부에 전송하지 마. 자동으로 모델/훅/설정/예산을 변경하지 마.
