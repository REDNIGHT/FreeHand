[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
**한국어** · [Français](README.fr.md) · [Español](README.es.md)

[실행 방법](#실행-방법) · [소스 코드](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand · REDNIGHT 버전

관련 대화를 트리로 정리하고 계획을 세운 뒤 별도 작업 트리의 하위 대화에 구현을 맡길 수 있습니다. 여러 작업을 동시에 진행할 때 각 디렉터리를 쓰는 대화도 확인할 수 있습니다.
Microsoft Freehand를 기반으로 커뮤니티에서 만든 포크로, Microsoft의 공식 배포판은 아닙니다.

> **기본 브랜치는 `local-dev`입니다.** 이 저장소를 복제하면 REDNIGHT 버전을 바로 받을 수 있습니다.

![대화 트리, 턴별 표시점과 답변에 삽입된 캐시 미스 처리 과정의 SVG 도식](docs/assets/rednight/conversations-en.png)

## 달라진 점 한눈에 보기

| 기능 | 할 수 있는 일 |
| --- | --- |
| [01 대화 트리와 참조](#01-대화-트리와-참조) | 대화를 계층별로 정리하고 프로젝트 순서를 바꾸거나 다른 대화 참조하기 |
| [02 긴 대화와 타임라인](#02-긴-대화와-타임라인) | 최근 64턴 탐색 및 이전 기록 정리안 미리 보기 |
| [03 작업 트리](#03-작업-트리) | 작업 트리 전환과 잠금, 하위 대화로 작업 넘기기 |
| [04 Git과 Mercurial](#04-git과-mercurial) | 브랜치나 Hg 북마크를 전환하고 변경 사항과 기록 확인하기 |
| [05 예약 작업](#05-예약-작업) | 대화 재개 시각이나 파일 조건을 지정하고 다음 예약을 AI에 맡기기 |
| [06 SVG 미리 보기](#06-svg-미리-보기) | 로컬 도식을 확대하고 소스를 확인하거나 원본 내려받기 |

## 01 대화 트리와 참조

**사이드바에서 작업을 정리하고 참조할 대화를 메시지 입력란으로 끌어다 놓으세요.**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-en.png" alt="두 개의 대화 트리를 펼친 모습"></td>
<td valign="top">

목록(List) 보기와 트리(Tree) 보기를 전환할 수 있습니다. 예시에서는 이미지 전송을 다루는 *Image delivery* 아래에
*Request path*, *Cache policy*, *WebP and AVIF* 대화가 있고, *Cache policy* 아래에는 다시
*Stale responses* 대화가 있습니다.

프로젝트를 드래그하면 순서가 바뀌고, 대화를 드래그하면 다른 대화 아래로 옮길 수 있습니다. 트리를 접거나 펼친 상태도 유지됩니다.
*Cache policy*를 *Request path*의 입력란으로 끌어다 놓으면 전체 기록을 복사하지 않고도 다음 메시지에서 해당 대화를 참조할 수 있습니다.

![입력란에 추가한 Cache policy 대화 참조](docs/assets/rednight/reference-en.png)

</td>
</tr>
</table>

설정의 모양 메뉴에서 대화 본문과 입력란의 너비를 함께 조절합니다. 입력란 높이는 내용에 맞게 늘어나며 아래에서 모델과 추론 강도를 선택합니다.

**먼저 계획을 논의하세요.** [`/plan`](docs/usage.md#plan-a-task) 뒤에 ‘캐시 만료 테스트 추가’처럼 목표를 적습니다.
`/plan`을 다시 보내면 작업을 시작하지 않고 계획만 요약합니다.

## 02 긴 대화와 타임라인

**본문, 타임라인, 대화 내 검색은 최근 64턴을 대상으로 합니다.** 최근 3턴을 먼저 불러옵니다. 최신 16턴은 각각 점으로 표시하고 그 앞은 최대 16턴씩 묶습니다.
64턴이 넘으면 시계 아이콘으로 전체 턴 수와 표시 범위를 확인할 수 있습니다. 이전 기록은 삭제되지 않습니다.

점에 마우스를 올려 질문을 미리 보고 점이나 그룹 안의 항목을 눌러 이동합니다. 위아래로 스크롤하면 주변 내용을 불러옵니다.
새 답변이나 이미지가 로드되어도 읽던 위치가 유지됩니다. 최신 메시지로 돌아가면 생성 중인 답변을 다시 따라갑니다.

![전체 34개 턴 중 18번째 질문을 미리 보고 답변으로 이동한 뒤 최신 도식으로 돌아오는 모습](docs/assets/rednight/timeline-en.gif)

**기록 삭제는 별도 작업입니다.** [`/trim`](docs/usage.md#trim-older-display-history)은 화면 범위 밖의 기록도 검토합니다.
예를 들어 `/trim 7d`는 최소한 최근 7일을 보존합니다. 분석 시 통계와 대화 발췌문을 모델에 별도로 보내 비용이 생길 수 있습니다.
제안을 확인하고 `取消裁剪`으로 취소하거나 `确认裁剪`으로 제안된 앞부분의 턴과 목록에 표시된 미참조 사본을 영구 삭제합니다.
되돌릴 수 없으며 모델 문맥과 프로젝트 원본 파일은 그대로 유지됩니다.

<details>
<summary>로컬 측정 결과: 이벤트 3,520개가 있는 대화를 처음 여는 시간이 39.47초에서 174밀리초로 단축</summary>

Intel Mac의 Chrome에서 짧은 대화와 도구 호출 1,600회가 포함된 테스트용 대화를 번갈아 열었습니다.
사이드바를 클릭한 시점부터 대화 기록을 그린 뒤 두 번째 프레임까지 측정했고, 반복 전환 시간은 세 번의 측정값 중 중앙값을 사용했습니다.

| 측정 항목 | 최적화 전 | 1차 최적화 후 |
| --- | ---: | ---: |
| 처음 열기 | 39.47초 | 174밀리초 |
| 반복 전환 시간 중앙값 | 40.18초 | 62.5밀리초 |
| 최초 응답 크기 | 11.83 MB | 13.16 KB |

증분 색인을 별도로 시험할 때는 각각 이벤트 50,000개가 담긴 모의 대화 두 개를 500회 전환했습니다. 중앙값은 **46.7밀리초**였습니다.
모두 서로 다른 개발 단계에서 한 기기로 측정한 결과로, 현재 버전이나 다른 기기에서 같은 성능을 보장하지 않습니다.

</details>

## 03 작업 트리

**새 대화를 시작하지 않고 작업 디렉터리를 바꿀 수 있습니다.** 예를 들어 한 대화로 `cache-policy`의 캐시 설정을 조정하고,
다른 대화로 `image-formats`에서 이미지 변환을 테스트할 수 있습니다. 각 작업 사본은 서로 다른 파일을 사용합니다.

- Git worktree 또는 Mercurial Share를 만듭니다. 작업 사본을 만드는 것과 대화를 그곳으로 옮기는 것은 별개의 작업입니다.
- 같은 저장소의 다른 작업 사본으로 전환해도 현재 대화 기록은 그대로 남습니다.
- `git worktree list`로 Git 작업 트리를 나열하거나 `hg root`로 Mercurial 작업 디렉터리를 확인합니다.

<img src="docs/assets/rednight/worktrees-en.png" width="480" alt="Git 작업 트리 목록과 전환 버튼">

**실수로 전환하지 않도록 잠그세요.** 입력란 아래에서 작업 트리와 브랜치를 따로 검색할 수 있습니다. 잠금 해제, 작업 트리만 잠금, 둘 다 잠금 중에서 선택합니다.
잠금은 현재 대화의 화면 조작에만 적용됩니다. 디렉터리를 독점하거나 Bash 명령을 차단하지 않습니다.

**별도 대화에서 구현하려면** 신뢰하는 기본 작업 디렉터리에서 [`/worktree`](docs/usage.md#hand-off-a-task)를 사용합니다.
내장 명령은 독립된 Git Worktree 또는 Hg Share의 하위 대화로 작업 설명을 보냅니다. 대화 기록을 복사하거나 자동으로 병합 또는 푸시하지 않습니다.

## 04 Git과 Mercurial

**빠른 전환.** 입력란 아래의 브랜치 이름을 클릭해 검색하세요. Git에서는 브랜치를, Hg에서는 이름 있는 브랜치와 북마크를 한 번에 검색합니다.
아이콘으로 둘을 구분할 수 있습니다. 왼쪽은 Git의 `main` 브랜치이고, 오른쪽은 Hg의 `default` 브랜치와 활성 북마크 `image-formats`입니다.

![왼쪽은 Git 브랜치 선택기, 오른쪽은 Hg 브랜치와 북마크 통합 검색](docs/assets/rednight/picker-en.png)

### 오른쪽 작업 패널

**두 작업 패널 모두 변경 사항, 기록, 브랜치, 원격 저장소, 작업 트리의 다섯 가지 탭을 제공합니다.**
저장소 종류에 맞게 `git` 또는 `hg`를 설치하세요.

| Git · 브랜치와 병합 | Mercurial · 북마크와 이름 있는 브랜치 |
| --- | --- |
| ![Git 브랜치 목록](docs/assets/rednight/git-en.png) | ![Hg 북마크와 브랜치](docs/assets/rednight/hg-en.png) |

저장소에 따라 사용할 수 있는 기능이 달라집니다. 변경 내역과 커밋 기록을 검토하고 브랜치를 전환할 수 있습니다.
Hg에서는 북마크와 이름 있는 브랜치를 관리할 수 있으며 기존 Hg Share도 자동으로 감지합니다.
같은 디렉터리에서 브랜치를 바꾸는 것과 대화를 다른 작업 사본으로 옮기는 것은 다릅니다.

작업 트리 목록은 현재 디렉터리를 맨 위에 두고 나머지는 최근 활동순으로 정렬합니다. 대화 이름을 누르면 해당 디렉터리를 쓰는 대화로 이동합니다.
브랜치와 북마크 옆 시간은 전환 시점이 아닌 해당 커밋의 시각입니다.

## 05 예약 작업

**나중에 같은 대화에서 작업을 이어 가세요.** 30분 후에 부하 테스트 보고서를 확인하거나 내일 오전 9시에 변경 사항을 요약하도록 예약할 수 있습니다.

신뢰할 수 있는 프로젝트로 지정한 뒤 예약 편집기를 열고 대화를 재개할 때 보낼 메시지를 입력하세요. 대화마다 예약을 하나씩 설정할 수 있습니다.

- **일정 시간 후 또는 지정한 시각에 실행:** 기존 대화의 기록, 모델, 작업 사본을 그대로 사용합니다.
  기본적으로 대화가 진행 중이거나 다른 작업과 디렉터리가 겹치면 이번 실행은 건너뜁니다.
- **파일 이벤트 감지(macOS 전용):** 제한된 Python 스크립트로 파일의 존재 여부, 크기, 수정 시각을 확인할 수 있습니다. 내용은 읽을 수 없습니다.
- **AI에 후속 작업 위임:** 허용하면 모델이 다음 실행을 예약하거나 일정을 일시 중지 또는 종료할 수 있습니다.
  모델이 스스로 권한을 확대하거나 호출 한도를 늘릴 수는 없습니다.

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="대화 재개 메시지, 실행 조건과 파일 접근 권한">

> **저장하기 전에 권한을 확인하세요.** 새 예약은 프로젝트 파일 편집을 허용하는 **Allow project file edits** 항목이 기본으로 선택됩니다.
> 선택을 해제하면 읽기 전용이 됩니다. **Save and enable** 버튼을 눌러 저장하고 활성화해야만 무인 실행이 가능합니다.
> 예약된 모델 호출에는 요금이 발생할 수 있으며, 대화당 하루(UTC 기준) 최대 30회로 제한됩니다. 작업 트리를 전환하면 예약이 일시 중지됩니다.
> [예약 작업 안내서(중국어)](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 SVG 미리 보기

**비트맵으로 변환하지 않고도 답변에서 바로 도식을 볼 수 있습니다.** 아래 두 화면은 같은 Markdown 답변과 같은 로컬 SVG 파일을 보여 줍니다.

| 원본 `31462c9` · 경로만 표시 | REDNIGHT 버전 · 답변에 도식 표시 |
| --- | --- |
| ![파일 경로만 보이는 화면](docs/assets/rednight/before-en.png) | ![표시된 도식](docs/assets/rednight/after-en.png) |

축소판이나 로컬 파일 링크를 클릭하면 도식을 확대·축소하거나 드래그해서 옮기고 창 크기에 맞출 수 있습니다.
배경은 자동, 흰색, 어두운 색, 바둑판무늬 중에서 선택하세요. 소스를 보고 복사하거나, 이미지를 PNG로 복사하거나, 원본 SVG를 저장할 수도 있습니다.

<details>
<summary>SVG 뷰어 화면 보기</summary>

![배경 선택과 소스 표시 전환 기능이 있는 SVG 뷰어](docs/assets/rednight/viewer-en.png)

</details>

지원되는 정적 SVG 중 2 MB 이하의 파일만 미리 볼 수 있습니다. 모델이 입력으로 받는 이미지 형식은 바뀌지 않습니다.
[원본 프로젝트에 제출한 PR #758](https://github.com/microsoft/FreeHand/pull/758)에서는 이 기능의 일부를 제안합니다.

## 안정성과 리소스 관리

- **도구 호출과 결과의 짝 확인.** OpenAI Responses 대화를 편집하거나 이전 시점으로 되돌릴 때 호출과 결과가 서로 대응하는지 양방향으로 검사합니다.
  짝이 깨지는 편집을 거부하고, 손상된 기록은 도구를 다시 실행하는 대신 백업합니다. 대응하는 호출이 없는 결과 때문에 HTTP 400 오류가 반복되는 문제를 줄입니다.
- **기록 색인.** 디스크의 증분 색인을 재사용하고 요청이 끝나면 메모리를 해제합니다. 도구 출력은 펼칠 때 나누어 읽으며 모델 문맥을 줄이지 않습니다.

## 실행 방법

Git과 [uv](https://docs.astral.sh/uv/)를 준비한 후 macOS, Linux 또는 WSL2에서 다음 명령을 실행하세요.

```bash
git clone https://github.com/REDNIGHT/FreeHand.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

터미널에서 사용하려면 마지막 줄 대신 `uv run --frozen freehand`를 실행하세요. 처음 사용할 때 모델을 설정합니다.
새 터미널에서도 같은 `FREEHAND_HOME`을 설정하세요. 이 변수는 설정과 대화만 분리합니다.
**프로젝트 파일을 격리하거나 일반 대화의 명령을 샌드박스에서 실행하지는 않습니다.** 신뢰하는 프로젝트만 여세요.

[데스크톱 앱](desktop/README.md)은 macOS, Linux x64, Windows x64(미리 보기)를 지원합니다.
소스에서 실행하려면 Node 22.12 이상이 필요하며 터미널에서 `freehand`를 실행할 수 있어야 합니다.

**[Windows 네이티브](docs/windows.md)(0.2.0 미리 보기):** Git for Windows와 uv를 설치하세요. REDNIGHT 버전은
이 저장소 루트에서 PowerShell로 `.\install.ps1`을 실행한 다음 `freehand doctor`로 Git Bash를 확인하세요.
`uv tool install --python 3.12 freehand-ai`는 REDNIGHT 버전이 **아닌** Microsoft 공식 버전을 설치합니다.

| 브랜치 | 용도 |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | 기본 브랜치 · 일상적으로 사용하는 통합 버전 |
| `main` | 사용자 지정 기능 없이 Microsoft Freehand를 추적하는 브랜치 |
| `feature/*`, `fix/*`, `refactor/*` | 기능 개발, 버그 수정, 리팩터링 |
| `pr/*` | 원본 프로젝트의 검토를 위해 분리한 패치 |

## 원본 프로젝트

Microsoft Freehand와 기여자 여러분께 감사드립니다. 화면 예시에는 가상의 `edge-atlas` 프로젝트와 모의 대화를 사용했습니다.

[원본 한국어 README](https://github.com/microsoft/FreeHand/blob/main/README.ko.md) ·
[공식 문서](https://microsoft.github.io/FreeHand/) · [전체 브랜치](https://github.com/REDNIGHT/FreeHand/branches/all) ·
[MIT 라이선스](LICENSE)

<details>
<summary>벤치마크 실행</summary>

**벤치마크 평가에는 Freehand의 헤드리스 런타임을 사용하세요.** 대화형 버전과 동일한 에이전트 루프와 기본 시스템 프롬프트를 사용하지만,
모델에 사용자용 명령 설명을 요청하지 않습니다. 진행 상황 안내와 후속 질문 제안은 기본적으로 꺼져 있습니다.

- **Harbor 기반 벤치마크:** 내장 [Harbor 어댑터](docs/benchmarks.md#using-harbor)를 사용하세요.
- **기타 평가 프레임워크:** 작업 환경에서 [Freehand 런타임](src/freehand/runtime/)을 직접 실행하세요.
  기본 Responses API를 사용할 때는 Python 3.9 이상과 표준 라이브러리만 있으면 됩니다.
- **간단한 자동화:** `freehand -p`를 사용하면 로컬 설정을 유지하면서 비대화형으로 실행할 수 있습니다.

설치 및 설정 방법은 [벤치마크 실행](docs/benchmarks.md)을 참조하세요.

</details>
