# Windows 사용자별 Luna 정책 업데이트

PR #20 전역 설치본, Python 3.11 이상, Git for Windows와 GitHub 읽기 권한이 필요합니다. 설치 전 Git 인증을 완료하세요. 설치 시점의 Python과 Codex 홈을 고정합니다. 전역 정책에 영향을 주므로 main에 병합할 수 있는 사람을 신뢰하는 경우에만 사용하세요.

```powershell
python -I .\scripts\luna_update.py install
```

기본 설치 경로는 `D:\Etc\Work\Luna-Update`입니다. 이 폴더는 본인만 쓰기 가능한 위치로 관리하세요. 프로그램, 로그, 상태와 백업만 이곳에 저장하며 Codex 정책 위치는 그대로 유지합니다. 다른 위치는 모든 명령에 `--update-dir`을 지정하세요. 이전 경로의 예약 작업과 상태 파일은 자동 이전하지 않습니다.

설치 시 즉시 확인하고 로그인 상태에서 매일 09:30(PC 현지 시각)에 일반 사용자 권한으로 실행합니다. PC가 꺼져 있거나 로그아웃한 날은 건너뛸 수 있습니다. 실행 중인 대화에는 적용을 보장하지 않습니다.

GitHub main의 단일 커밋에서 Core와 Router만 읽습니다. 원격 설치 코드, 프로젝트 파일, 스킬, AGENTS.md와 설정 파일은 갱신하지 않습니다. 최초에는 PR #20 원본 해시, 이후에는 마지막 적용본과 비교합니다. 정책 개정 번호나 형식이 달라지면 수동 검토가 필요합니다. 파일 검증으로 정책의 의미나 안전성을 보장할 수는 없습니다.

기존 파일은 `D:\Etc\Work\Luna-Update` 아래 시간별 폴더에 보존합니다. 쓰기 실패 시 복구를 시도합니다. 전원 차단 등으로 중간에 종료된 경우 로그 및 백업을 확인하세요. 자동 삭제는 하지 않습니다.

```powershell
$homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$env:USERPROFILE\.codex" }
$auto = 'D:\Etc\Work\Luna-Update'
Get-Content "$auto\update.log" -Tail 5 -Encoding UTF8
python -I "$auto\luna_update.py" check
# 자동 적용 중지 후 직전 한 버전 복구
Disable-ScheduledTask -TaskName Luna-Global-Policy-Update
python -I "$auto\luna_update.py" rollback
# 예약만 제거하려면 아래 명령 사용
Unregister-ScheduledTask -TaskName Luna-Global-Policy-Update
```
