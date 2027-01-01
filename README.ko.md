[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
**한국어** · [Français](README.fr.md) · [Español](README.es.md)

[실행 방법](#실행-방법) · [소스 코드](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand) ·
[FreeHand Discord](https://discord.gg/FPwy4egNnw)

# Freehand · REDNIGHT 버전

책갈피로 지난 논의를 다시 열고 별도의 작업 트리에서 변경 사항을 검증하세요. 질문할 때는 이미지의 특정 영역이나 애니메이션의 한 프레임을 인용할 수 있습니다.

Microsoft Freehand를 기반으로 한 커뮤니티 포크이며 Microsoft 공식 배포판이 아닙니다.

[이미지 미리 보기와 영역 표시](#03-이미지-미리-보기와-영역-표시) ·
[네트워크 스킬](#05-네트워크-스킬) ·
[작업 패널](#07-작업-패널) ·
[Bot](#09-bot) ·
[워크플로](#10-워크플로) ·
[전체 기능 목록(중국어)](docs/local-features.md)

> **기본 브랜치는 `local-dev`입니다.** 이 저장소를 복제하면 REDNIGHT 버전을 바로 받을 수 있습니다.
> 일부 화면은 [개발 브랜치](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability)에서 캡처했습니다.
> 기본 브랜치에서는 버튼과 배치가 다를 수 있습니다.

![대화 트리, 턴별 표시점과 답변에 삽입된 캐시 미스 처리 과정의 SVG 도식](docs/assets/rednight/conversations-en.png)

## 기능 안내

| 기능 | 할 수 있는 일 |
| --- | --- |
| [01 타임라인과 책갈피](#01-타임라인과-책갈피) | 긴 대화에서 질문이나 읽던 줄로 돌아가기 |
| [02 작업 트리와 버전 관리](#02-작업-트리와-버전-관리) | 작업 폴더를 분리하고 병합 방향 확인하기 |
| [03 이미지 미리 보기와 영역 표시](#03-이미지-미리-보기와-영역-표시) | 이미지의 특정 영역이나 애니메이션 프레임 지정하기 |
| [04 프로젝트](#04-프로젝트) | 대화 불러오기, 커밋 통계 확인, 프로젝트 메모리와 규칙 관리 |
| [05 네트워크 스킬](#05-네트워크-스킬) | GitHub 라이브러리에서 작업에 필요한 스킬 고르기 |
| [06 대화 트리](#06-대화-트리) | 관련 대화를 계층별로 정리하고 다른 대화 참조하기 |
| [07 작업 패널](#07-작업-패널) | 자료에서 할 일을 뽑아 항목별로 검수하기 |
| [08 예약 작업](#08-예약-작업) | 지정한 시간에 원래 대화 재개하기 |
| [09 Bot](#09-bot) | 한 대화에 지속적인 역할과 전용 메모리 지정하기 |
| [10 워크플로](#10-워크플로) | 작업 트리별로 대기열 순서에 따라 실행하기 |

[기타 기능](#기타-기능) ·
대화 모드 · AI의 질문 · 브랜치 접두사 ·
브랜치와 북마크 검색 · 컨텍스트 사용량 · 압축 기준

## 01 타임라인과 책갈피

**긴 대화에서 질문이나 읽던 줄로 돌아가기**

- **개선 사항**: 최근 64턴의 질문 위에 포인터를 올려 미리 보고 클릭해서 이동합니다. 다른 대화를 열었다가 돌아오면 읽던 위치가 복원됩니다.
- **새 기능**: 턴마다 한 곳에 책갈피를 남길 수 있습니다. 현재 턴에서는 읽던 줄을, 다른 턴에서는 질문 위치를 저장합니다. 마우스 오른쪽 버튼으로 삭제합니다.

> **예시**: 2번째 턴의 JPEG 대체 조건과 5번째 턴의 출시 전 확인 사항을 각각 저장합니다.

![여섯 턴 중 두 곳에 표시한 책갈피](docs/assets/rednight/bookmarks-en.png)

<details>
<summary>다른 화면: 질문 미리 보기와 답변으로 이동</summary>

![질문 미리 보기와 답변으로 이동](docs/assets/rednight/timeline-en.gif)

</details>

<details>
<summary>답변의 한 문장을 인용해 이어서 질문하기</summary>

책갈피로 답변에 돌아가 문장을 선택하세요. 스페이스바를 누르거나 마우스 오른쪽 버튼을 눌러 ‘인용 추가’를 선택하면
초안의 커서 위치에 인용문이 들어갑니다. 입력란에는 짧은 표시만 보이지만 메시지를 보낼 때는 선택한 문장 전체가 포함됩니다.

> **예시**: “브라우저가 WebP를 지원하지 않으면 JPEG를 반환합니다.”를 인용한 뒤 “캐시 키는 어떻게 설계해야 할까요?”라고 물어보세요.

![JPEG 대체 문장을 마우스 오른쪽 버튼으로 클릭한 메뉴와 초안에 추가된 인용문](docs/assets/rednight/excerpt-en.png)

</details>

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

## 02 작업 트리와 버전 관리

**작업 폴더를 분리하고 병합 방향 확인하기**

- **개선 사항**: 대화 기록을 유지한 채 작업 디렉터리를 바꿀 수 있습니다. 저장소에 따라 변경 사항, 기록, 브랜치, 원격 저장소, 작업 트리를 확인합니다.
- **새 기능**: 작업마다 Git 작업 트리나 Mercurial Share를 만듭니다. 주 브랜치에서 변경 사항을 가져오거나 검증한 작업을 반대로 병합할 수 있습니다. 주 브랜치를 선택하는 것만으로
  병합되지는 않습니다.

> **예시**: 서로 다른 폴더에서 캐시와 이미지 형식을 검증합니다. 먼저 `main`의 변경 사항을 작업 브랜치에 반영한 뒤 병합 여부를 결정합니다.

![대화의 작업 트리 전환](docs/assets/rednight/worktrees-en.png)

<details>
<summary>다른 화면: 주 브랜치와 양방향 병합 · Git 브랜치 작업 · Mercurial 브랜치와 북마크</summary>

![주 브랜치와 양방향 병합](docs/assets/rednight/merge-en.png)

`git worktree list`로 Git 작업 트리를 나열하거나 `hg root`로 Mercurial 작업 디렉터리를 확인합니다.

![Git 브랜치 작업](docs/assets/rednight/git-en.png)

![Mercurial 브랜치와 북마크](docs/assets/rednight/hg-en.png)

</details>

## 03 이미지 미리 보기와 영역 표시

**이미지의 특정 영역이나 애니메이션 프레임 지정하기**

- **개선 사항**: 지원되는 2 MB 이하의 로컬 정적 SVG를 답변에 바로 표시합니다. 뷰어에서 확대, 이동, 배경 전환, 소스 확인이 가능합니다.
- **새 기능**: 가운데 버튼으로 드래그하거나 Alt(Mac에서는 ⌥ Option)를 누르고 왼쪽 버튼으로 드래그한 뒤 스페이스바나 우클릭으로 인용합니다. 지원 브라우저에서 GIF, 움직이는 WebP
  또는 APNG를 일시 정지하면 시각과 프레임 번호도 포함됩니다.

> **예시**: 그림에서 에지 캐시를 선택하고 이미지 크기를 어떻게 구분하는지 질문합니다. 자른 이미지를 첨부하지 않고 경로와 원본 픽셀 좌표를 인용합니다.

![이미지 영역을 선택하고 인용 추가](docs/assets/rednight/annotate-en.png)

![입력란에 추가한 영역](docs/assets/rednight/quote-en.png)

<details>
<summary>다른 화면: 애니메이션 프레임과 SVG 미리 보기 비교</summary>

![1.250초에 정지한 두 번째 프레임](docs/assets/rednight/region-en.png)

![SVG 뷰어와 소스](docs/assets/rednight/viewer-en.png)

![원본 31462c9의 파일 경로](docs/assets/rednight/before-en.png)

![같은 SVG를 답변 안에 표시](docs/assets/rednight/after-en.png)

</details>

## 04 프로젝트

**대화 트리에서 프로젝트 이름을 클릭하면 대화를 열지 않고 오른쪽에 프로젝트 패널을 표시할 수 있습니다.**

[필요할 때 대화 불러오기](#필요할-때-대화-불러오기) ·
[커밋 통계](#커밋-통계) ·
[프로젝트 메모리와 규칙](#프로젝트-메모리와-규칙)

### 필요할 때 대화 불러오기

- **개선 사항**: 사이드바 메뉴에서 프로젝트를 언로드해도 이름을 클릭하면 프로젝트 페이지를 열 수 있습니다.
  대화를 삭제하거나 보관하지 않으며 예약 작업도 중단하지 않습니다.
- **새 기능**: 프로젝트 이름 옆의 **Unloaded**를 클릭하면 대화 목록이 다시 나타납니다. 전체 검색 결과에서 해당 대화를 열어도 프로젝트가 자동으로 로드됩니다.

> **예시**: `release-notes`에서 작업하는 동안 `edge-atlas`를 언로드합니다. 나중에 *Cache policy*를 다시 열면 작성하던 초안이 그대로 남아 있습니다.

| 언로드 전 | 언로드 후 |
| --- | --- |
| ![대화 트리](docs/assets/rednight/loaded-en.png) | ![프로젝트 행](docs/assets/rednight/unloaded-en.png) |

### 커밋 통계

> 커밋 통계는 현재 [개발 브랜치](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability)에서 사용할 수 있습니다.
> 기본 브랜치인 `local-dev`에는 아직 포함되지 않았습니다.

오른쪽에서 **Commit stats**를 선택하면 로컬 Git 또는 Mercurial 저장소의 오늘, 이번 주, 이번 달 커밋 수를 확인할 수 있습니다.
프로젝트 대화를 불러오지 않아도 됩니다.

- **일별 또는 주별 보기**: 한 페이지에 30일 또는 12주 동안의 추세와 합계, 평균, 최댓값을 표시합니다.
  그래프에 포인터를 올리면 날짜와 커밋 수가 보입니다. 화살표로 이전 기간을 확인합니다.
- **병합 커밋 제외**: 선택하면 요약과 그래프가 함께 바뀝니다. 예시에서는 30일간의 커밋 수가 187개에서 130개로 줄어듭니다.

![오늘, 이번 주, 이번 달 커밋 수와 30일간 추세](docs/assets/rednight/commits-day-en.png)

<details>
<summary>병합 커밋을 제외한 일별 및 주별 추세 보기</summary>

![병합을 제외한 30일간의 커밋 130개](docs/assets/rednight/commits-filtered-en.png)

![병합을 제외한 12주간의 커밋 추세](docs/assets/rednight/commits-week-en.png)

</details>

### 프로젝트 메모리와 규칙

- **개선 사항**: 프로젝트 패널에서 AI 프로젝트 규칙을 펼쳐 `AGENTS.md`를 확인하고 편집합니다. 다른 파일을 미리 봐도 대화가 불러오는 규칙은 바뀌지 않습니다.
- **새 기능**: 프로젝트 메모리를 켜면 같은 프로젝트의 모든 대화에 다음 턴부터 저장한 메모가 적용됩니다.

> **예시**: 썸네일의 가로세로 비율 유지 원칙은 메모리에, 출시 전에 실행할 테스트는 규칙 파일에 기록합니다.

![프로젝트에서 공유하는 메모](docs/assets/rednight/memory-en.png)

<details>
<summary>다른 화면: 규칙 파일 미리 보기</summary>

![규칙 파일 미리 보기](docs/assets/rednight/rules-en.png)

</details>

## 05 네트워크 스킬

**GitHub 라이브러리에서 작업에 필요한 스킬 고르기**

- **개선 사항**: 설정에서 라이브러리별 출처와 스킬 개수를 확인합니다. 라이브러리 전체를 업데이트하거나 삭제하지 않고 꺼 둘 수 있습니다.
- **새 기능**: 신뢰할 수 있는 공개 GitHub 스킬 라이브러리를 추가하고 활성화합니다. 입력란에 `//`를 입력한 뒤 이름으로 검색하고 출처와 설명을 확인합니다.

> **예시**: 예시 라이브러리 Edge Atlas에서 `//image-audit`을 골라 이미지 크기와 대체 형식을 확인합니다. 후보는 활성화한 라이브러리에 따라 다릅니다.

![스킬 라이브러리 활성화와 업데이트](docs/assets/rednight/library-en.png)

![추천 목록에서 스킬 선택](docs/assets/rednight/skills-en.png)

## 06 대화 트리

**관련 대화를 계층별로 정리하고 다른 대화 참조하기**

- **개선 사항**: 대화를 끌어 상하 관계나 순서를 바꿉니다. 그룹을 접어도 작업 상태를 확인할 수 있습니다.
- **새 기능**: 빈 노드 아래에 관련 대화를 모읍니다. 기록을 복사하지 않고 다른 대화를 입력란에 끌어다 놓아 참조할 수 있습니다.

> **예시**: 이미지 전송 아래에 요청 경로, 캐시 정책, 이미지 형식을 모읍니다. 요청 경로를 논의할 때 캐시 정책 대화를 참조합니다.

![상위 대화와 하위 대화](docs/assets/rednight/tree-en.png)

<details>
<summary>다른 화면: 입력란에 추가한 대화 참조</summary>

![입력란에 추가한 대화 참조](docs/assets/rednight/reference-en.png)

</details>

## 07 작업 패널

**자료에서 할 일을 뽑아 항목별로 검수하기**

- **개선 사항**: 우선순위, 최근 변경 또는 가치와 난이도순으로 정렬합니다. 카드에서 개별 진행률과 다음 동작을, 패널에서 전체 완료율을 확인합니다.
- **새 기능**: 여러 자료 폴더를 선택하면 AI가 새 작업을 정리합니다. 작업은 작업 트리의 `.tasks/`에 저장됩니다.
- **작업 이어가기**: 기본 브랜치(`local-dev`)에서는 실행 전에 확인 창이 열립니다. 개발 버전에서 **실행**을 누르면 현재 초안에 작업 정보만 추가됩니다.
  메시지를 자동으로 보내거나 하위 대화를 만들지 않습니다.

> **예시**: 5개 중 2개는 완료, 1개는 검수 대기입니다. 썸네일은 65% 진행됐고 브라우저 호환 작업은 지원 버전 결정을 기다립니다.

![전체 완료율과 각 작업의 상태](docs/assets/rednight/tasks-en.png)

<details>
<summary>기본 버전: 현재 대화에서 계속할까요, 하위 대화에서 계속할까요?</summary>

일반 대화에서 **Responsive thumbnails** 옆의 **계속**을 누르고 작업 트리와 진행률을 확인합니다.
이 작업을 따로 논의하려면 **새로운 하위 대화에서 실행**을 선택한 뒤 **실행 확인**을 누릅니다.
선택하지 않으면 현재 대화에서 계속합니다.

![진행률 65%인 썸네일 작업을 새 하위 대화에서 실행하도록 선택한 확인 창](docs/assets/rednight/task-confirm-en.png)

</details>

## 08 예약 작업

**지정한 시간에 원래 대화 재개하기**

- **개선 사항**: 대기 시간이나 시각을 지정하면 기존 대화 기록, 모델, 작업 디렉터리를 그대로 사용합니다. 대화가 바쁘면 기본적으로 해당 실행을 건너뜁니다.
- **새 기능**: 대화마다 예약을 하나 설정할 수 있습니다. 별도로 허용하면 AI가 턴을 마칠 때 다음 실행을 예약하거나 예약을 일시 중지 또는 종료할 수 있습니다.

> **예시**: 30분 후 부하 테스트 보고서를 확인하도록 하고, 결과가 아직 없다면 다음 확인을 예약할 수 있게 합니다.

![예약 메시지, 실행 조건 및 권한](docs/assets/rednight/schedule-en.png)

> **예약 작업은 일반 대화와 같은 권한으로 기존 작업 디렉터리에서 직접 실행됩니다.** 로컬 서비스가 실행 중이어야 합니다.
> **Save and enable** 버튼을 눌러 자동 전송을 활성화하세요.
> 예약된 모델 호출에는 요금이 발생할 수 있으며, 예약 작업에 별도의 일일 한도는 없습니다. 작업 트리를 전환하면 예약이 일시 중지됩니다.
> [예약 작업 안내서(중국어)](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 09 Bot

**한 대화에 지속적인 역할과 전용 메모리 지정하기**

- **개선 사항**: 기존 대화에서 Bot을 켜면 역할, 메모리, 정기 작업을 한곳에서 확인할 수 있습니다. 꺼도 설정은 유지됩니다.
- **새 기능**: 검토 기준은 해당 대화의 메모리에만 저장합니다. AI가 메모를 정리하면 제안을 미리 보고 편집한 뒤 수락할 때만 원문을 교체합니다.

> **예시**: 출시 검토를 맡은 Bot이 캐시 만료와 JPEG 대체 테스트 결과를 확인한 뒤 출시 여부를 제안하도록 합니다.

![역할, 메모리와 다음 실행 시각](docs/assets/rednight/bot-en.png)

## 10 워크플로

사이드바에서 기본 브랜치의 **Waterfall**이 개발 브랜치에서는 **Workflow**로 표시됩니다.

**작업 트리별로 대기열 순서에 따라 실행하기**

- **개선 사항**: 열마다 하나의 흐름이 있습니다. 준비, 대기, 실행 중, 종료 단계를 확인하고 각 흐름을 따로 일시 중지하거나 재개합니다.
- **새 기능**: 흐름을 작업 트리에 연결합니다. 디렉터리나 브랜치가 일치하지 않으면 작업을 건너뛰지 않고 그 자리에서 멈춥니다. 흐름 메모리는 그 흐름에서만 공유합니다.

> **예시**: `checks` 열에서는 기준값 기록을 마치고 롤백 연습을 진행 중입니다. 부하 테스트와 스모크 테스트는 대기 중입니다.

![Workflow: 작업 트리 세 개의 독립된 대기열](docs/assets/rednight/board-en.png)

<details>
<summary>다른 화면: 흐름 안에서 공유하는 메모</summary>

![흐름 안에서 공유하는 메모](docs/assets/rednight/flow-notes-en.png)

</details>

## 기타 기능

항목을 펼치면 실제 화면을 볼 수 있습니다.

<details>
<summary>대화 모드</summary>

대화마다 일반, 읽기 전용, 전송 금지를 선택합니다. 읽기 전용은 실수로 쓰는 일을 줄이지만 샌드박스는 아닙니다.

![대화 모드](docs/assets/rednight/modes-en.png)

</details>

<details>
<summary>AI의 질문</summary>

제안된 답을 선택하거나 직접 입력할 수 있습니다. 질문이 여러 개면 순서대로 답합니다.

![AI의 질문](docs/assets/rednight/ask-en.png)

</details>

<details>
<summary>브랜치 접두사</summary>

최근 사용한 접두사나 자주 쓰는 접두사에서 `feature`를 선택하고 `image-cache`와 합쳐 `feature/image-cache`를 만듭니다.

![브랜치 접두사](docs/assets/rednight/prefix-en.png)

</details>

<details>
<summary>브랜치와 북마크 검색</summary>

Git 브랜치를 검색하거나 Mercurial의 이름 있는 브랜치와 북마크를 함께 검색합니다.

개발 버전에서는 여기에서 현재 작업 디렉터리에만 **AI auto-commit**을 켤 수 있습니다. 자동 병합 권한은 별도로 부여해야 합니다.

![왼쪽은 Git 브랜치 검색, 오른쪽은 Mercurial 브랜치와 북마크 검색](docs/assets/rednight/picker-en.png)

</details>

<details>
<summary>컨텍스트 사용량</summary>

사용 토큰, 창 크기, 압축 기준을 비교합니다. 예시에서는 128,000개 중 48,000개(37.5%)를 사용했고 압축 기준은 80%입니다.

![컨텍스트 사용량](docs/assets/rednight/budget-en.png)

</details>

<details>
<summary>압축 기준</summary>

현재 대화만 조정합니다. 예시의 75%는 96,000토큰으로 저장되므로 창 크기가 달라지면 비율도 바뀝니다.

![압축 기준](docs/assets/rednight/slider-en.png)

</details>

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

**[Windows 네이티브](docs/windows.md)(0.2.1 미리 보기):** Freehand 0.2.0 이상이 필요합니다.
Git for Windows와 uv를 설치하세요. REDNIGHT 버전은
이 저장소 루트에서 PowerShell로 `.\install.ps1`을 실행한 다음 `freehand doctor`로 Git Bash를 확인하세요.
`uv tool install --python 3.12 freehand-ai`는 REDNIGHT 버전이 **아닌** Microsoft 공식 버전을 설치합니다.

웹과 데스크톱의 표시 언어는 [16개 언어](docs/workbench.md#interface-languages) 중에서 선택할 수 있습니다.
설정의 일반 탭에서 진행 상황, 모델의 질문, 다음 질문 제안을 바꾸면 모든 대화에 다음 턴부터 적용됩니다. 대화별 요약 설정은 바뀌지 않습니다.

Windows에서 시스템 트레이를 사용할 수 있으면 창을 닫을 때 트레이로 숨깁니다. **Ctrl+Q** 로 완전히 종료할 때는 실행 중인 작업이나 내장 터미널이 없는지
확인하고 초안을 저장한 뒤 앱과 로컬 서비스를 종료합니다. [Windows 안내](docs/windows.md)

<details>
<summary>안정성과 리소스 관리</summary>

- **도구 호출과 복구.** `local-dev`에서는 OpenAI Responses 대화를 편집하거나 되돌릴 때 도구 호출과 결과가 서로 대응하는지 확인합니다.
  짝이 깨지는 편집을 거부하고 손상된 기록을 백업해 HTTP 400 오류가 반복되는 문제를 줄입니다.
  개발 버전은 Microsoft 런타임을 사용하며, 로컬에서 편집을 미리 거부하지 않고 모델 API에 검증을 맡깁니다.
- **기록 색인.** 디스크의 증분 색인을 재사용하고 요청이 끝나면 메모리를 해제합니다. 도구 출력은 펼칠 때 나누어 읽으며 모델 문맥을 줄이지 않습니다.
- **실행 취소와 저장 공간.** 대화만 되돌리거나 대상 파일을 먼저 확인할 수 있습니다. 10 MiB 초과 파일과 다운로드 중인 임시 파일은 스냅샷에서 제외합니다.
  `freehand gc --snapshots`는 정리 대상만 표시합니다. `--yes`를 추가해야 미사용 데이터를 정리하며, 참조 중인 체크포인트는 만료되지 않습니다.
  [실행 취소 및 정리](docs/usage.md#undo)
- **초안 복구.** 최근에 편집한 텍스트 초안을 최대 40개까지 보관합니다. 첫 메시지의 첨부는 수신 확인 전까지 복구할 수 있습니다.
  셸 명령을 시작하지 못해도 다른 대화나 더 최근의 초안을 덮어쓰지 않습니다.

</details>

| 브랜치 | 용도 |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | 기본 브랜치 · 일상적으로 사용하는 통합 버전 |
| `main` | REDNIGHT 기능이 없는 Microsoft 원본 스냅샷 |
| `pr/729-svg-preview` | 상위 프로젝트에 제출한 [SVG 미리 보기 PR #758](https://github.com/microsoft/FreeHand/pull/758) |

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
