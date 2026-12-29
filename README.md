<p align="center">
  <img src="assets/model-routing-banner.png" alt="model-routing: 서브에이전트를 알맞은 모델로 보내는 플러그인" width="560">
</p>

<p align="center"><b>한국어</b> · <a href="README.en.md">English</a></p>

<p align="center"><a href="https://github.com/lsy041015/model-routing/actions/workflows/test.yml"><img src="https://github.com/lsy041015/model-routing/actions/workflows/test.yml/badge.svg?branch=main" alt="test"></a></p>

# model-routing

서브에이전트마다 작업 종류와 난이도에 맞는 모델과 추론강도를 골라 주는 Claude Code · Codex CLI 플러그인이에요.

서브에이전트를 쓰다 보니 파일 하나 찾는 일까지 제일 비싼 모델로 돌리고 있더라고요. 그래서 일마다 맞는 모델을 표로
정리했어요. 그 표를 따르는 에이전트를 묶은 게 이 플러그인이고, 저는 매일 켜 두고 씁니다.

메인 세션은 지금 대화하는 창이고, 서브에이전트는 메인 세션이 일을 맡기려고 띄우는 도우미예요. 추론강도(effort)는
모델이 얼마나 깊이 생각할지 정하는 값이에요.

<p align="center"><img src="assets/route-claude.ko.svg" alt="요청 8가지가 종류와 난이도에 따라 메인 세션, Haiku, Sonnet, Opus 에이전트로 가는 그림" width="880"></p>

Easy부터 Critical까지 난이도를 나누는 기준은 [모델 고르기](#모델-고르기)에 있어요. Codex CLI도 방식은 같고 모델만
OpenAI 것을 써요. 그림은 [Codex CLI](#codex-cli)에 있어요.

<p align="center"><a href="#설치">설치</a> · <a href="#모델-고르기">모델 고르기</a> · <a href="#일-맡기는-순서">일 맡기는 순서</a> · <a href="#승급">승급</a> · <a href="#가드">가드</a> · <a href="#hardware-프로필">Hardware 프로필</a> · <a href="#claude-code-에이전트">에이전트</a> · <a href="#codex-cli">Codex CLI</a> · <a href="#측정">측정</a></p>

## 설치

### Claude Code

```
/plugin marketplace add lsy041015/model-routing
/plugin install model-routing@model-routing
```

설치한 다음 새 세션을 열고 평소처럼 일을 시키면 돼요. 에이전트는 Claude가 골라요. 이름이 `model-routing:<agent>`
꼴이라(예: `model-routing:scout`) 직접 불러도 돼요.

```
재시도 횟수는 어디서 정해?                          -> scout, 하나만 찾는 일이면 메인이 직접
결제에 쿠폰 필드 추가해 줘. 테스트는 tests/에 있어   -> implementer, 끝나면 reviewer-lite
deploy.sh 돌리기 전에 리뷰해 줘                     -> reviewer xhigh (운영 경로)
model-routing:reviewer로 마지막 커밋 봐 줘          -> 부른 에이전트 그대로
```

필요한 것:

- Claude Code v2.1.295 이상
- `python3`로 실행되는 Python 3.9 이상. 훅 두 개와 스크립트가 써요. 없으면 세션 안내와 가드만 꺼지고, 에이전트와
  스킬은 그대로 동작해요.
- Linux나 macOS. Linux에서 만들었고 Windows에서는 돌려 보지 않았어요.

<details>
<summary>직접 해 두면 좋은 설정 (내장 에이전트, Fable이 없을 때 등)</summary>

플러그인이 대신 해 주지 못하는 설정도 있어요.

- 내장 `general-purpose`는 메인 모델을 그대로 써요. `~/.claude/settings.json`에서 싼 모델로 바꿔 두세요:
  `{ "env": { "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet" } }`
  내장 `Plan`은 이 값만으로는 안 바뀌어요. `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`를 켜면 바뀌지만 이 플러그인의 에이전트까지
  모두 그 모델이 되니 쓰지 마세요.
- `usage.py`와 `refresh.py`는 플러그인에 들어 있지만, 캐시 폴더 경로가 버전마다 바뀌어요. 직접 돌리거나
  `extras/Explore.md`를 쓰려면 저장소를 클론하는 게 편해요: `git clone https://github.com/lsy041015/model-routing`
- 내장 `Explore`를 Haiku로 돌리려면 클론한 폴더의 [`claude/extras/Explore.md`](claude/extras/Explore.md)를
  `~/.claude/agents/Explore.md`로 복사하세요.
- Fable을 못 쓴다면 플러그인 캐시 안의 파일은 고치지 마세요. 업데이트하면 덮어써져요. 대신 `~/.claude/CLAUDE.md`에
  아래 한 줄을 넣으세요. Fable 단계는 Opus xhigh가 이미 실패한 다음이라, 건너뛰고 멈춰서 알려요.
  `model-routing: no Fable. Skip every step that names fable: once opus xhigh has failed, stop and report.`
- 플러그인의 `SessionStart` 훅이 세션 시작 시 라우팅 규칙을 자동 안내해요. 더 강하게 고정하고 싶을 때만 `~/.claude/CLAUDE.md`에 `Before any Agent call, follow the model-routing skill.` 한 줄을 추가하세요.

</details>

<details>
<summary>업데이트와 삭제</summary>

업데이트는 이렇게 하고, 새 세션을 열면 돼요.

```
claude plugin marketplace update model-routing
claude plugin update model-routing@model-routing
```

지울 때는 아래 두 줄을 돌리고, `~/.claude/CLAUDE.md`와 `settings.json`에 직접 넣은 줄도 빼세요.
`~/.claude/agents/Explore.md`를 복사해 뒀다면 그것도 지우면 돼요.

```
claude plugin uninstall model-routing@model-routing
claude plugin marketplace remove model-routing
```

</details>

### Codex

```
git clone https://github.com/lsy041015/model-routing
cd model-routing
sh codex/install.sh        # 역할 파일을 ~/.codex/agents로 복사
codex plugin marketplace add lsy041015/model-routing
codex plugin add model-routing@model-routing
```

`install.sh`가 출력하는 표를 `config.toml`에 넣고 새 세션을 열면 돼요.

<details>
<summary>설치 스크립트가 하는 일과 추천 설정</summary>

Codex 플러그인은 서브에이전트를 등록하지 못해요. 그래서 클론한 폴더의 `install.sh`가 `codex/agents/*.toml`을
`$CODEX_HOME/agents`로 복사해요. 스킬에 나오는 `scripts/usage.py`, `scripts/refresh.py`, `routing/gpt_rows.json`은
클론한 폴더의 `codex/` 아래에 있어요.

이번 버전과 내용이 다른 역할 파일은 `--force`를 줄 때만 바꿔요. 바꾸기 전 파일은 옆에 `<파일>.bak-<시각>`으로
남겨 둬요. `config.toml`에 넣을 표는 화면에 출력만 하고, `config.toml`을 직접 고치지는 않아요.
`gpt-6.3-astra`는 Codex CLI 0.177.0 이상이 필요해요. `/model` 목록에 아직 없으면 `astra-hard`, `reviewer-critical`,
`architect` 역할 파일의 `model`만 `gpt-6.2-astra`로 바꿔 쓰세요.

메인 세션은 `gpt-6.2-sol` medium을 추천해요. 규칙을 항상 켜 두려면 `~/.codex/AGENTS.md`에
`Before spawning a subagent, follow the model-routing skill.` 한 줄을 넣으세요.

</details>

<details>
<summary>이전 버전에서 올리기, 삭제</summary>

이전 버전에서 올릴 때:

1. 클론한 폴더에서 `git pull`, 그다음 `codex plugin marketplace upgrade`와 `codex plugin add model-routing@model-routing`
2. `sh codex/install.sh --force`. 역할 파일을 고쳐 쓰고 있었다면(예: `model`) `.bak-` 파일에서 고친 부분을 옮겨 오기
3. 스크립트가 알려 주는 대로 `config.toml` 고치기. 추가하거나 바꾸거나 지울 표의 이름과 새 내용이 나와요. 직접 만든
   `[agents.<이름>]` 역할은 그대로 두면 돼요
4. 더는 안 쓰는 역할 파일(예: `implementer-xhigh.toml`)이 출력에 나오면 지우기. 스크립트는 아무것도 지우지 않아요

지울 때는 `codex plugin remove model-routing@model-routing`과 `codex plugin marketplace remove model-routing`을 돌리세요.
그다음 `~/.codex/agents`에서 [Codex CLI](#codex-cli) 표에 있는 역할 파일 12개를 지우고, `config.toml`에서 그 역할의
`[agents.<이름>]` 표를 빼면 돼요.

</details>

## 모델 고르기

먼저 난이도를 정해요. 신호가 여러 개면 가장 높은 단계를 따라요.

<p align="center"><img src="assets/tiers.ko.svg" alt="난이도 정하는 순서. 위에서부터 Critical, Architecture, Easy, Hard를 물어보고 처음 해당하는 단계로 보낸다. 나머지는 Standard" width="880"></p>

찾기, 읽기, 메일·웹 조사는 난이도를 따지지 않아요. 일의 종류만 보고 `scout`, `reader`, `extractor`로 보내요.

<details>
<summary>단계별 작업 항목과 헷갈리기 쉬운 경계</summary>

신호가 여러 개면 가장 높은 단계를 따라요.

| 단계 | 들어가는 작업 |
|---|---|
| Easy | 파일 1-2개 기계적 수정(이름 변경, 설정값, 보일러플레이트, 문서), 답이 하나로 뻔한 일, 스타일만 살짝 고치는 UI. 위임하지 않고 메인 세션에서 끝내요 |
| Standard | 파일 2-5개, 스펙이 분명하고 테스트나 검사기가 있는 수정과 리뷰 |
| Hard | 원인 모르는 버그, 여러 프로세스가 얽힌 시스템(서비스, 메시지 버스, 시뮬레이터), 동시성, 모듈 경계를 넘거나 파일 5개 초과, 테스트 없음, 성능 최적화, 되돌릴 수 있는 작은 마이그레이션, 시각 결과물(UI 디자인, 3D 모델링, CAD 도면) |
| Architecture | 아키텍처 결정, 대형 리팩터, 스키마·데이터를 바꾸거나 여러 모듈에 걸친 마이그레이션 |
| Critical | 운영 경로(배포, 결제), 보안, 데이터 손실 위험, 최종 릴리스 리뷰 |
| Hardware (프로필) | 실제 장비로 가는 값·경로를 바꾸는 작업: 명령값, 정지·안전 경로, 리밋, 펌웨어, 제어 주기, 캘리브레이션, 장비 버스(CAN 등), 제작으로 넘어가는 CAD 치수 |

난이도와 상관없이 종류로 정해지는 일도 있어요.

| 작업 | 보내는 곳 |
|---|---|
| 찾기: 파일, 심볼, 호출 위치, 설정값, 로그 위치 | 탐색 (`scout`) |
| 읽기·요약: 이미 가진 파일, 로그, 붙여 넣은 문서, 주소를 아는 웹 페이지 | 읽기 (`reader`) |
| 조사: 메일, 채팅, 드라이브, 여러 웹 페이지를 뒤져 사실 모으기 | 도구 조사 (`extractor`) |

헷갈리기 쉬운 경계:

- 장비 저장소 안의 일이라도 시뮬레이션, 벤치마크, 측정(로그·녹화·시뮬레이션 결과), UI 스타일링은 Hard예요.
  Hardware가 아니에요.
- 장비로 명령이나 리밋을 보내는 UI 컨트롤(비상 정지 핸들러, 속도 슬라이더 리밋)은 달라요. 프로필을 켜면
  Hardware, 꺼도 최소 Hard예요.
- 프로필을 꺼 둬도 장비로 가는 값을 바꾸면 최소 Hard예요. 명령값, 정지·안전 경로, 리밋, 펌웨어, 제어 주기,
  캘리브레이션, 장비 버스가 여기 들어가요.
- 스펙이 분명해도 마이그레이션과 성능 작업은 Hard 이상이에요.
- 결과를 자동으로 검사할 수 있는 일괄 작업은 싼 등급으로 먼저 돌리고, 실패한 것만 한 등급 위에서 다시 돌려요.
  Critical, Hardware, 장비로 가는 값을 바꾸는 작업은 빼고요. 이건 처음부터 자기 등급에서 시작해요.

</details>

모델마다 값 차이가 커요. 같은 작업이라면 `scout`(Haiku low)는 `implementer-hard`(Opus medium)의 약 9분의 1 값이에요.

<p align="center"><img src="assets/cost-claude.ko.svg" alt="Claude 에이전트별 작업당 비용과 시간 막대그래프. scout 0.18달러부터 Critical 리뷰 3.48달러까지" width="880"></p>

그렇다고 싼 것만 고르지는 않아요. 등급마다 품질 하한을 두고, 그 선을 넘는 것 중 가장 싼 모델을 써요.

<p align="center"><img src="assets/picks-claude.ko.svg" alt="Claude 모델의 작업당 비용과 Terminal-Bench 점수. Standard는 Sonnet medium, Hard는 Opus medium, Architecture와 Critical은 Opus high를 고른다" width="880"></p>

<details>
<summary>전체 등급표 (Claude Code · Codex)</summary>

| 등급 | 쓰는 곳 | Claude Code | Codex |
|---|---|---|---|
| 탐색 | 파일, 심볼, 설정, 로그 찾기 | `scout` haiku / low | `scout` terra / low |
| 읽기 | 파일, 로그, 붙여 넣은 문서, URL 하나에서 사실 뽑기 | `reader` sonnet / low | `reader` terra / high |
| 도구 조사 | 메일·채팅·드라이브, 여러 웹 페이지 조사 | `extractor` sonnet / medium | `extractor` sol / medium |
| Standard | 테스트 있는 2-5개 파일 수정·리뷰 | `implementer`, `reviewer-lite` sonnet / medium | `implementer`, `reviewer-lite` terra / high |
| Hard | 원인 불명, 동시성, 모듈 경계, 테스트 없음, 성능, 시각 결과물, 장비로 가는 값을 바꾸는 변경 | `implementer-hard`, `reviewer` opus / medium (실패하면 high, 그다음 xhigh) | `implementer-hard`, `reviewer` sol / medium (실패하면 sol / high) |
| Architecture | 아키텍처 결정, 대형 리팩터, 스키마·데이터 마이그레이션 | `architect`, `reviewer` opus / high (실패하면 xhigh) | `implementer-high`, `reviewer-high` sol / high |
| Critical | 운영 경로(배포, 결제), 보안, 데이터 손실, 최종 릴리스 리뷰 | `implementer-hard` opus / high (실패하면 xhigh), 리뷰는 `reviewer` opus / xhigh | `astra-hard`, `reviewer-critical` astra / high |
| 승급 | 구현만: 같은 작업에서 체인의 마지막 선택이 두 번 실패한 뒤에만 | 없음: opus xhigh까지 실패하면 멈춤 | `architect` astra / xhigh |

플러그인은 자기 회사 모델만 써요. 세션 기본값, 난이도 기준, 위임 체크리스트, 승급 순서는 두 플러그인이
[`core/RULES.md`](core/RULES.md)를 같이 써요.

</details>

<details>
<summary>품질 하한과 숫자를 보고 정한 것</summary>

Standard부터 Critical까지는 품질 하한을 넘는 변형 중 가장 싼 것을 골라요. Claude 하한은 Standard가
Terminal-Bench 0.50, Hard가 0.65, Architecture가 지능 지수 60, Critical이 Terminal-Bench 0.67이에요. Codex는
0.40, 0.50, 지능 지수 50, 0.62예요. 값이 같으면 빠른 쪽을 고르고,
`max`는 고르지 않아요. `scripts/refresh.py --pick`을 돌리면 저장된 숫자로 다시 계산해요.

- 숫자는 모두 AA 기준이에요. Claude Opus 5.6 xhigh는 high보다 작업당 1.6배 비싸요($3.48 vs $2.20). 그런데
  Terminal-Bench는 0.01만 높아요(0.687 vs 0.677). 그래서 구현은 high까지 실패했을 때만 xhigh로 올리고,
  마지막 확인인 Critical·Hardware 리뷰만 xhigh에서 시작해요.
- Opus 단계끼리의 Terminal-Bench 차이(0.01-0.02)는 측정 오차(표준오차 약 0.03-0.06, 66문제 × 3회로 어림)보다 작아요. 이렇게
  가까운 선택은 수치가 증명한 게 아니라 판단이에요.
- Architecture는 Opus high에 보내요. 지능 지수 하한 60을 넘는 것 중 가장 싸요(61.2, 작업당 $2.20). Opus medium은 58.9라 조금 모자라요.
- Codex는 하한대로 고르면 Standard가 terra high(Terminal-Bench 0.429, $0.31)로 내려가요. Hard는 sol medium,
  Architecture는 sol high(지능 지수 51.1, $0.65), Critical은 astra high(Terminal-Bench 0.641, $2.39)예요. Hard가 막히면 sol high로 올려요.
- 읽기는 Sonnet low에 보내요. Haiku high보다 3배 빠르고(158초 vs 481초) 환각률은 조금 높아요(0.417 vs 0.389).
  Codex는 환각률이 낮은 terra high(0.370)를 써요.
- Critical은 변경이 운영에 닿는 경우만이에요. 장비 제어는 Hardware 프로필로 따로 뺐어요. 장비를 다루지 않는
  사람에게는 필요 없는 규칙이라 기본은 꺼 뒀어요. 켜도 시뮬레이션, 로컬 벤치마크, 측정(로그·녹화·시뮬레이션
  결과), UI 스타일링은 Hard로 남아요. 꺼 둬도 장비로 가는 값을 바꾸면 최소 Hard예요.
- Codex 사용량은 rollout 파일이 아니라 `state_<n>.sqlite`에서 읽어요. 지금 Codex는 서브에이전트 기록을 DB에
  둬서, 파일만 읽으면 329건 중 1건만 잡혔어요. 호출 단위 토큰은 DB에 없어서 `--tokens`만 rollout 파일을 읽어요.

</details>

## 일 맡기는 순서

작은 일은 맡기지 않고 메인 세션이 끝내요. 맡길 때는 아래 순서를 따라요.

<p align="center"><img src="assets/lifecycle.ko.svg" alt="맡긴 일의 순서: 정하기, 맡기기, 확인과 리뷰를 동시에, 비우기. 확인이나 리뷰에서 걸리면 맡기기로 돌아간다" width="880"></p>

<details>
<summary>규칙 자세히: 세션, 위임, 시각 결과물, 벤치마크 갱신</summary>

- 세션 기본값: 작업 하나가 끝나면 `/clear`, 300K 토큰쯤에서 `/compact`를 해요. 하루 넘긴 세션은 쓰지 않아요.
  이 명령은 사용자만 쓸 수 있어서, 할 때가 되면 에이전트가 한 줄로 알려 줘요. 검색 한두 번이나 이미 열어 둔 파일
  1-2개 수정은 메인이 직접 해요. 같은 범위의 후속 작업은 새로 띄우지 않고 하던 에이전트에게 이어서 맡겨요.
  파일 3개 이상 훑기, 로그 읽기, 검색은 메인이 직접 하지 않고 `scout`/`reader`에 맡겨요. 서로 독립인 일은
  한 메시지에서 같이 띄워요(읽기 전용 5개, 쓰기 3개까지, 쓰는 쪽은 worktree 따로). 구현이 끝나면 바로 다른
  에이전트에게 리뷰를 맡겨요. 브리프에는 읽을 파일과 범위를 적고, 결론은 `path:line`으로 받아요.
  탐색·읽기 에이전트의 보고는 200단어 안으로 받아요.
  모델 고르기보다 이쪽이 토큰을 더 많이 아껴 줘요.
- 작업에 맞는 모델: 탐색은 가장 싼 모델, 범위가 정해진 수정은 중간 모델에 보내요. 원인 불명이나 운영 경로는
  강한 모델이 맡아요. 파일 1-2개짜리 쉬운 일은 위임하지 않고 메인 세션에서 끝내요.
- 위임 체크리스트: 맡기기 전에 목표, 성공 기준, 비목표, 허용 파일, 검사 명령을 정해요. 끝나면 diff와 검사를
  직접 확인해요. 전체 검사는 메인이 한 번만 돌리고, 리뷰어는 지적을 재현할 검사만 돌려요. 통과한 검사는 코드를
  더 고쳤을 때만 다시 돌려요. Critical, Hardware, 마이그레이션, 재현이 어려운 버그는 필요한 만큼 검사해요.
  검사 명령이 없으면 맡기지 않아요.
- 단계별 승급: 실패하면 같은 워커가 한 번 더 고치고, 다음엔 추론강도를 한 단계, 그다음엔 등급을 하나 올려요.
  체인 끝까지 실패하면 멈추고 알려요. `max`는 사용자가 이름으로 부를 때만 써요.
- 시각 결과물: UI 디자인, 3D 모델링, CAD 도면은 최소 Hard라서 Hard 등급 모델이 맡아요. 싼 모델에는 보내지
  않아요. 워커는 결과를 렌더해서 이미지를 직접 보고 경로를 알려 줘요. 메인도 그 이미지를 직접 열어 봐요.
  제작으로 넘어가는 CAD는 Hardware 프로필에서 다루고, 치수표를 숫자로 확인해요. 사람들이 볼 결과물은 만들지
  않은 새 에이전트가 까다롭게 비평하고 한 번 더 고쳐요. 최대 2라운드이고, 아직 약한 부분도 보고해요.
- 벤치마크 갱신: `scripts/refresh.py`가 [Artificial Analysis](https://artificialanalysis.ai)에서 지능 지수,
  Terminal-Bench, 환각률, 작업당 비용과 시간을 다시 받아 와요.
- 사용량 집계: `scripts/usage.py`는 이 PC의 기록을 읽어요. 서브에이전트가 어떤 모델과 추론강도로 몇 번
  돌았는지 보여 주고, `--tokens`를 주면 토큰이 어느 에이전트에서 나갔는지도 보여 줘요.

</details>

## 승급

처음부터 비싼 모델을 쓰지 않아요. 실패했을 때만 한 칸씩 올리고, 끝까지 안 되면 멈추고 알려요.

<p align="center"><img src="assets/escalation-claude.ko.svg" alt="Claude 승급 계단. 구현은 Sonnet medium, Opus medium, high, xhigh 순서이고 리뷰는 같은 순서에 Fable high가 더해져 읽기 전용 에이전트 안에서 올라간다" width="880"></p>

구현은 Opus xhigh까지 실패하면 멈춰요. Fable은 리뷰의 마지막 칸에만 남겼어요. 점수는 Opus xhigh보다 낮고 더 비싸지만, Opus가 놓친 걸
다른 모델은 찾을 수도 있어서예요.

<details>
<summary>승급 순서 전체 (Claude Code · Codex)</summary>

승급은 이렇게 해요. 실패하면 먼저 같은 워커에게 한 번 더 고치게 해요. 그래도 안 되면 다음 단계로 올리고,
끝까지 안 되면 멈추고 사용자에게 알려요.

- Claude 구현 Hard: opus medium → high → xhigh → 멈춤
- Claude 구현 Architecture(`architect`)와 Critical·Hardware(`implementer-hard`): opus high → xhigh → 멈춤
- Claude 리뷰: `reviewer-lite` sonnet / medium → `reviewer` opus / medium → high → xhigh → `reviewer`에 `model: "fable"`, `effort: "high"` → 멈춤
- Claude Critical·Hardware 리뷰: `reviewer` xhigh → fable high → 멈춤
- Claude Architecture 리뷰: `reviewer` high → xhigh → fable high → 멈춤
- Codex 구현: terra high → sol medium → sol high(`implementer-high`, Architecture 첫 선택) → `astra-hard` astra / high → 두 번 실패하면 `architect` astra / xhigh
- Codex 구현 Critical·Hardware: `astra-hard` → 두 번 실패하면 `architect`
- Codex 리뷰: `reviewer-lite` terra / high → `reviewer` sol / medium → `reviewer-high` sol / high(Architecture 리뷰 첫 선택) → `reviewer-critical` astra / high(읽기 전용, Critical·Hardware 리뷰 첫 선택) → 멈춤

리뷰는 끝까지 읽기 전용 에이전트 안에서만 올려요. 쓰기 권한이 있는 `architect`, `astra-hard`에는
리뷰를 보내지 않아요.

</details>

## 가드

에이전트가 위험한 명령을 돌리려고 하면 훅이 먼저 막아요.

<p align="center"><img src="assets/guard.ko.svg" alt="가드 예시 여덟 줄. 읽기와 테스트는 통과, 파일 삭제와 git push, ssh, 장비 명령은 막고, effort max는 먼저 물어본다" width="880"></p>

`PreToolUse` 훅이 이 플러그인의 에이전트(`model-routing:*`)가 돌리려는 명령을 먼저 확인해요. 메인 세션, 내장 에이전트,
직접 만든 에이전트, 다른 플러그인의 에이전트는 건드리지 않아요.

| 대상 | 막는 것 |
|---|---|
| 이 플러그인의 모든 에이전트 | `ssh`, `scp`, `sftp`, 원격 `rsync`, `ansible`, CAN·GPIO·I2C 도구, 실제 CAN 인터페이스 설정, 시리얼·SPI·I2C·GPIO·HID 장치 파일, 로봇을 움직이는 ROS 명령(`ros2 topic pub`, `ros2 service call` 등), 펌웨어 굽기(`openocd`, `esptool`, `pio run -t upload`, `make flash` 등), 내부망의 다른 장비 호출(`curl`, `nc`, `WebFetch`, 브라우저), 장비나 다른 컴퓨터를 직접 여는 Python·셸 스크립트, `ros2 run`·`ros2 launch`. `ROS_LOCALHOST_ONLY=1`과 0이 아닌 `ROS_DOMAIN_ID`를 앞에 붙이고 인자에 `sim`이나 `gazebo` 같은 말이 있는 시뮬레이션은 통과해요. 시뮬레이션에 토픽을 보내는 명령은 여전히 막아요 |
| `reviewer`, `reviewer-lite`, `researcher` | 파일, git 상태, PR(`gh`), 설치된 패키지, 서비스를 바꾸는 흔한 명령. 읽기, 테스트, 임시 폴더에 만든 복사본 작업은 통과해요. `git push`와 패키지 배포는 복사본에서도 막아요 |
| 이 플러그인 에이전트 호출 | 수정할 수 있는 에이전트에 리뷰를 맡기거나, 읽기 전용 에이전트에 구현을 맡기는 것. 이 플러그인의 에이전트가 다른 에이전트를 부를 때도 이 플러그인 것만 부를 수 있어요(다른 에이전트는 가드가 보지 않으니까요). `effort: "max"`는 먼저 물어봐요(답할 사람이 없는 `claude -p`에서는 거절돼요) |

끄려면 `~/.claude/settings.json`에 `{ "env": { "MODEL_ROUTING_GUARD": "off" } }`를 넣으세요. 꺼도 에이전트 지침에는
같은 금지 규칙이 남아 있어요.

에이전트를 `~/.claude/agents`에 복사해 쓴다면 `"all"`을 넣으세요. 내장 에이전트와 직접 만든 에이전트까지 모든
서브에이전트를 확인해요. 메인 세션은 이때도 건드리지 않아요.

## Hardware 프로필

로봇이나 장비로 나가는 값을 바꿀 때는 한 단계 더 조심해요.

<p align="center"><img src="assets/hardware.ko.svg" alt="장비로 가는 값이 바뀌는 변경은 Opus high로 구현하고 다른 에이전트가 Opus xhigh로 리뷰한 뒤, 실제 장비 시험은 사람이 한다" width="880"></p>

로봇, 장비, 펌웨어처럼 실제 장비로 값을 보내는 코드를 다룬다면 규칙 파일에 한 줄만 넣으세요.
Claude는 `~/.claude/CLAUDE.md`, Codex는 `~/.codex/AGENTS.md`예요.

```
model-routing: Hardware profile on.
```

켜면 장비로 가는 값을 바꾸는 변경은 Critical 첫 선택으로 시작해요. 실제 장비로 시험하기 전에는 다른 리뷰어가
Critical 수준으로 체크리스트를 확인해요(Codex는 읽기 전용 `reviewer-critical`). 체크리스트는 리밋과 포화,
비상 정지, 타임아웃과 링크 끊김, 단위와 좌표계, 모든 실패가 정지로 끝나는지예요.

<details>
<summary>등급표와 모든 에이전트에 걸린 장비 규칙</summary>

| 등급 | 쓰는 곳 | Claude Code | Codex |
|---|---|---|---|
| Hardware | 실제 장비로 가는 값이 바뀌는 변경: 명령값, 정지·안전 경로, 리밋, 펌웨어, 제어 주기, 캘리브레이션, 장비 버스, 제작용 CAD 치수 | `implementer-hard` opus / high, 다른 `reviewer` opus / xhigh가 리뷰 | `astra-hard` astra / high, 읽기 전용 `reviewer-critical` astra / high가 리뷰 |
| 승급 | 구현만: Opus xhigh / astra high가 두 번 실패한 뒤에만 | 없음: 멈춤 | `architect` astra / xhigh |
| 리뷰 승급 | 리뷰가 부실해서 한 번 보완한 뒤에도 부족할 때 | `reviewer`에 `model: "fable"`, `effort: "high"` | 없음: `reviewer-critical`에서 멈춤 |

장비 규칙은 프로필과 상관없이 모든 에이전트에 걸려 있어요.

- 실제 장비, 로봇, 장비 버스로 명령을 보내지 않아요.
- 다른 머신에 로그인하거나 명령을 돌리지 않아요(ssh, 원격 셸, 장비의 웹·API 엔드포인트).
- 브리프가 시켜도 하지 않고, 필요하면 멈추고 알려요. 수정하거나 명령을 돌릴 수 있는 에이전트에서는 이 규칙이
  파일이나 브리프의 어떤 허용보다 우선해요.
- 이런 에이전트는 오프라인 테스트나 시뮬레이션만 돌려요. 배포는 변경과 정확한 명령만 준비해 두고, 사용자나
  메인 세션이 돌려요.
- 실제 장비 시험은 사람이 승인하고 직접 돌려요.

자세한 기준은 [`core/profiles/hardware.md`](core/profiles/hardware.md)에 있어요.

</details>

## Claude Code 에이전트

| 에이전트 | 모델 | 추론강도 | 쓰는 곳 |
|---|---|---|---|
| `scout` | haiku | low | 파일, 심볼, 호출처, 설정값, 로그 찾기 (읽기 전용) |
| `classifier` | haiku | medium | 짧은 항목 여러 개 분류, 태깅, 필드 추출 |
| `reader` | sonnet | low | 파일, 로그, 붙여 넣은 문서, URL 하나에서 사실이나 요약 |
| `extractor` | sonnet | medium | 메일, 채팅, 드라이브, 여러 웹 페이지 조사 (읽기 전용) |
| `implementer` | sonnet | medium | Standard 수정: 2-5개 파일, 명확한 스펙, 테스트 (장비로 가는 값을 바꾸는 변경은 안 받아요) |
| `reviewer-lite` | sonnet | medium | Standard 리뷰, 수정 없음 (장비로 가는 값을 바꾸는 변경은 안 받아요) |
| `writer` | sonnet | high | 문서, 슬라이드, 스프레드시트, 보고서 |
| `implementer-hard` | opus | medium (실패하면 high, 그다음 xhigh, Critical·Hardware는 high부터) | Hard 수정: 원인 불명, 동시성, 모듈 경계, 테스트 없음, 성능, 작은 마이그레이션, UI·3D·CAD, 장비로 가는 값 |
| `reviewer` | opus | medium (실패하면 high, 그다음 xhigh, 그다음 `model: "fable"` high, Critical·Hardware는 xhigh부터) | Hard·Critical 리뷰, 감사, 버그 찾기, 수정 없음. Architecture 리뷰는 `effort: "high"`부터 |
| `vision` | opus | medium | 브라우저, 컴퓨터 사용, 스크린샷·이미지가 많은 작업, 렌더 결과 확인 |
| `architect` | opus | high (실패하면 xhigh) | Architecture 구현 첫 선택: 대형 리팩터, 마이그레이션, 다단계 구조 변경. 읽기 전용 계획·조사는 `researcher`, 리뷰는 `reviewer` |
| `researcher` | opus | high | 읽기 전용 아키텍처 계획·설계 트레이드오프, 깊은 조사·정량 분석(수정·리뷰 안 함) |
| 메인 세션 | opus | medium | 1-2개 파일 쉬운 수정, 계획, 최종 확인 |

## Codex CLI

<p align="center"><img src="assets/route-codex.ko.svg" alt="같은 요청 8가지가 Codex에서 Terra, Sol, Astra 에이전트로 가는 그림" width="880"></p>

<details>
<summary>Codex 비용, 모델 고르기, 승급 그림</summary>

<p align="center"><img src="assets/cost-codex.ko.svg" alt="Codex 에이전트별 작업당 비용과 시간 막대그래프" width="880"></p>

<p align="center"><img src="assets/picks-codex.ko.svg" alt="Codex 모델의 작업당 비용과 Terminal-Bench 점수. Standard는 Terra high, Hard는 Sol medium, Architecture는 Sol high, Critical은 Astra high를 고른다" width="880"></p>

<p align="center"><img src="assets/escalation-codex.ko.svg" alt="Codex 승급 계단. Terra high, Sol medium, Sol high, Astra high, Astra xhigh 순서" width="880"></p>

</details>

| 역할 | 모델 | 추론강도 | 샌드박스 | 쓰는 곳 |
|---|---|---|---|---|
| `scout` | gpt-6.1-terra | low | read-only | 파일, 심볼, 호출처, 설정 찾기 |
| `reader` | gpt-6.1-terra | high | read-only | 가진 텍스트에서 사실이나 요약 |
| `extractor` | gpt-6.2-sol | medium | read-only | 메일, 채팅, 드라이브, 여러 웹 페이지 조사 |
| `implementer` | gpt-6.1-terra | high | workspace-write | Standard 수정: 2-5개 파일, 명확한 스펙, 테스트 (장비로 가는 값은 안 받아요) |
| `reviewer-lite` | gpt-6.1-terra | high | read-only | Standard 리뷰, 수정 없음 (장비로 가는 값은 안 받아요) |
| `implementer-hard` | gpt-6.2-sol | medium | workspace-write | Hard 수정, UI·3D·CAD 포함 |
| `reviewer` | gpt-6.2-sol | medium | read-only | Hard 리뷰 |
| `implementer-high` | gpt-6.2-sol | high | workspace-write | Architecture 수정 (첫 선택), 막힌 Hard 수정 |
| `reviewer-high` | gpt-6.2-sol | high | read-only | Architecture 리뷰 (첫 선택), 막힌 Hard 리뷰. 또 막히면 `reviewer-critical` |
| `astra-hard` | gpt-6.3-astra | high | workspace-write | Critical·Hardware 구현 첫 선택, `implementer-high`가 두 번 실패한 뒤 승급. 리뷰는 안 해요 |
| `reviewer-critical` | gpt-6.3-astra | high | read-only | Critical·Hardware 리뷰 첫 선택, Hardware 체크리스트, 모든 리뷰 체인의 끝 |
| `architect` | gpt-6.3-astra | xhigh | workspace-write | 구현 승급, `astra-hard`가 두 번 실패한 뒤에만. 리뷰는 안 해요 |
| 메인 세션 | gpt-6.2-sol | medium | - | 1-2개 파일 쉬운 수정, 계획, 최종 확인 |

## 측정

```
python3 -I claude/scripts/usage.py 2026-11-01 [CUTOFF]   # ~/.claude/projects
python3 -I claude/scripts/usage.py --tokens 7 [--normalize]  # 최근 7일 토큰이 어느 에이전트에서 나갔는지
python3 -I codex/scripts/usage.py 2026-11-01 [CUTOFF]    # ~/.codex/state_<n>.sqlite
python3 -I codex/scripts/usage.py --tokens 7             # 같은 보기, rollout 파일 기준
python3 -I <plugin>/scripts/refresh.py --dry-run         # AA 숫자 다시 받기
python3 -I <plugin>/scripts/refresh.py --pick            # 저장된 숫자로 등급별 선택 다시 계산 (네트워크 안 씀)
```

`CUTOFF`를 주면 규칙을 바꾸기 전과 후로 나눠 보여 줘요. Claude는 출력 토큰을 세고, Codex는 Codex가 기록한
입력+출력 합계를 세요. `--tokens`는 에이전트별로 호출 수, 입력 쪽 토큰과 비중, 호출당 평균 컨텍스트, 200K 넘은
호출 수, 출력, 추정 API 비용을 보여 줘요. 세션 하나가 토큰을 절반 넘게 쓰거나, Standard 에이전트(`implementer`)가
한 번도 안 돌았거나, 단가를 모르는 모델이 있으면 경고도 띄워요. Codex는 오래된 rollout 파일을 압축해 둬서,
`--tokens`가 그것까지 읽으려면 `zstd` 명령이 필요해요. 없으면 몇 개를 건너뛰었는지 알려 줘요.

## 아쉬운 점

- AA 숫자는 API 가격과 공개 벤치마크라서 제 작업과 똑같지는 않아요. 자주 하는 일이라면 결과를 확인할 수 있는
  실제 작업 몇 개를 두 모델로 돌려 보고, 점수와 비용을 비교하는 게 정확해요.
- `writer`, `vision`, UI·3D·CAD 결과물은 AA에 맞는 벤치마크가 없어서 숫자로 검증하지 못했어요. 그 대신 렌더해서
  직접 보는 확인 절차로 메워요.
- `--tokens`의 비용은 정가로 어림한 값이에요. Claude 캐시 읽기는 `references/costs.md`의 모델별 단가를 써요.
  캐시 쓰기는 5분짜리가 입력가의 1.25배, 1시간짜리가 2배예요. Haiku의 100K 초과 단가는 반영하지 않아요. Codex 캐시는 정가의 0.1배로 어림해요.
  구독 요금제의 실제 청구액도 아니라서, 에이전트끼리 비교하는 용도로만 보세요.
- `extractor`, `writer`, `vision`은 커넥터 쓰기 도구를 CLI 이름(`mcp__claude_ai_Gmail__send_message` 등)으로 막아요. 커넥터를 id로
  부르는 앱에서는 지침으로만 막혀요.
- 가드는 흔한 명령만 알아요. 스크립트나 `python3 -c`가 파일을 바꾸는 것, 포매터(`black .`, `prettier --write`), `mkdir`, `tar x`, `curl -O`, `docker`, `pkill`은 통과해요.
  장비 쪽은 명령이 실행하는 Python·셸 파일까지 읽지만, 그 파일이 불러오는 모듈, `pytest`가 돌리는 코드, Node, 빌드된 프로그램은 보지 못하고 스크립트의 `--mock`·`--sim` 옵션은 그대로 믿어요. 이런 것은 에이전트 지침으로만 막혀요. 실수를 잡아 주는 장치이지 샌드박스는 아니에요.
- AA 무료 API에는 개별 평가 점수(Terminal-Bench)가 없어서 웹 페이지에 든 데이터를 읽어요. 페이지 구조가 바뀌면 `refresh.py`가 "no records found"를
  내고 멈춰요. 오프라인이면 페이지를 못 읽었다고 알려 줘요. 저장된 값이 비게 되거나, 채점 버전이나 등급별 선택이 바뀌어도 이유를 보여 주고 파일은 그대로 둬요. 확인한 뒤
  받아들이려면 `--force`를 주고, 채점 버전이 바뀌었다면 `tiers`의 하한도 다시 맞추세요.

## 구성

| 경로 | 내용 |
|---|---|
| `core/` | 공통 규칙, Hardware 프로필 `profiles/hardware.md`, AA 수집 코드 `aa.py`, 이걸 각 플러그인에 복사하는 `sync.py` |
| `claude/` | Claude Code 플러그인: 스킬, 에이전트 12개, `SessionStart`·`PreToolUse` 가드 훅(`hooks/`), `routing/routing.json` |
| `codex/` | Codex 플러그인: 스킬, 역할 파일 12개 + `install.sh`, `routing/gpt_rows.json` |
| `assets/` | README 그림과 그 그림을 그리는 `build.py`. 숫자는 `routing/`의 JSON에서 읽어요 |

`core`, `claude`, `codex` 브랜치는 처음 만들 때의 스냅샷이에요. 지금 내용은 `main`에 있어요.

MIT 라이선스.
