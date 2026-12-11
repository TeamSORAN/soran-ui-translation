# 웹 UI 번역 그래프 에이전트

30개 항목의 실제 실행 결과, 실패 사유, 키별 그래프·번역 입력과 API 사용량은 [전체 실행 보고](batch30/README.md)와 [CSV](batch30/results.csv)에서 확인할 수 있다.

2026년 11월 23일 CSV 일괄 실행기로 OpenResume 한 행을 다시 테스트했다. Chromium에서 `Add Job`을 클릭한 뒤 `gpt-6.2-sol`이 **경력 추가**를 반환했다. API 호출 4회에 총 28,582토큰을 사용했다. [입력 CSV](examples/openresume-csv/input.csv) · [결과 CSV](examples/openresume-csv/result/results.csv) · [API 사용량](examples/openresume-csv/result/summary.json)

OpenResume의 **Add Job → 경력 추가**를 실제 Chromium과 GPT-6.2 Sol로 확인했다. 브라우저에서 `WORK EXPERIENCE`의 버튼을 누르자 회사·직책·기간·업무 설명 입력 묶음이 1개에서 2개로 늘었다. 같은 URL에 있는 두 상태를 그래프의 서로 다른 페이지로 등록했다. [클릭 전](examples/openresume/snapshots/before.png) · [클릭 후](examples/openresume/snapshots/after.png) · [번역 입력 전문](examples/openresume/translation-input.json) · [한국어 결과](examples/openresume/translation.json)

## 실행

**최초 설정** — Python 3.11 이상과 Poetry 2.x가 설치된 환경에서 저장소 루트에서 실행한다. [Poetry 설치 안내](https://python-poetry.org/docs/#installation)

```bash
cd graph_agent
poetry install
poetry run playwright install --with-deps chromium
cp -n .env.example .env
```

`graph_agent/.env`에 `OPENAI_API_KEY`를 입력한다. 이후에는 `graph_agent/`에서 CSV 하나만 넘기면 모든 행을 순서대로 탐색하고 번역한다.

```bash
poetry run python run.py "내 데이터.csv"
```

- **기본 데이터**는 `poetry run python run.py`로 30행 전체를 실행한다. 한 항목만 실행하려면 `--site OpenResume --source "Add Job"`을 붙인다. [기본 CSV](targets.csv)
- **입력 형식**은 UTF-8 CSV이며 필수 열은 `사이트`, `검수 주소`, `원문`이다. 열 순서와 행 수는 자유롭다. 기존 번역과 사람의 UI 설명 등 추가 열은 읽어 들인 뒤 제외한다. 로컬 검수 주소는 해당 앱이 그 주소에서 실행 중이어야 탐색할 수 있다.
- **결과**는 터미널에 표시된 `runs/<실행 시각>/`에 저장한다. `results.csv`에는 행별 번역·실패 사유·토큰이, `summary.json`에는 전체 성공·실패 수와 API 토큰 합계가 들어간다. 번호 폴더(`001/`, `002/` 등)에서 해당 행의 이력과 생성된 그래프를 확인할 수 있다. 실패한 행이 있어도 끝까지 처리한 뒤 종료 코드 1을 반환한다.

## 이력과 모델을 독립적으로 재생하기

아래 명령은 저장한 실제 HTML과 이력을 시간순으로 읽고 당시 프롬프트와 정확히 일치하는 기록 응답을 사용한다. Python 표준 라이브러리만 필요하다. `--recorded`를 생략하면 저장 이력에 대해 실제 Sol과 로컬 기능 캐시를 사용한다.

```bash
poetry run python run.py --history examples/openresume/history.json --recorded examples/openresume/calls.json
```

아래 파일은 각 항목의 결과 폴더에서 확인한다. `--output`으로 실행 결과를 저장할 새 폴더를 지정할 수 있다.

| 파일 | 확인할 내용 |
|---|---|
| `history.json`, `snapshots/` | 선택 후보와 근거, 대상 위치, 조작 전 스냅샷·행동·후 스냅샷, 영역별 관찰, 종료 사유. 각 스냅샷에는 원 DOM과 모델에 전달한 가시 UI HTML이 있다. |
| `graph.json` | 페이지·요소의 기능 해석, 최초 관찰 전이, 후속 관찰, 단계별 이전·현재·다음 페이지 ID |
| `translation-input.json`, `translation.json` | 모델에 전달한 두 메시지 전문과 한국어 출력 |
| `calls.json`, `summary.json` | 단계별 실제 요청 메시지, 응답 ID, 반환 모델, 사용량, 시간과 실행 합계 |
| `function-cache-hits.json` | 다른 실행의 기능을 재사용했을 때 이번 그래프에 넣은 설명과 해당 입력. 기록 재생에서도 사용할 수 있다. |

## GraphPilot Algorithm 1의 구현

논문의 §3.2와 Figure 3을 따라 페이지·요소에 기능 설명을 붙이고, 조작한 요소에서 도착 페이지로 전이를 만든다. Figure 4에서 참고한 부분은 페이지·요소·전이를 읽을 수 있게 모델 입력에 싣는 방식이다. 이 구현의 마지막 단계는 키 하나의 번역이다. [GraphPilot 원문](https://arxiv.org/html/2601.17418v1)

| 알고리즘 동작 | 코드 |
|---|---|
| 빈 그래프에서 시작해 순서대로 스냅샷을 해석하고 첫 단계의 이전 상태·행동을 비움 | `build.py`의 `build` 반복문과 `trace` |
| 마지막 단계의 행동은 `stop/0`, 다음 상태는 현재 상태 | `explore.py`의 종료 기록, `build.py`의 `terminal` 검증 |
| 미등록 페이지 기능에 이전 HTML·이전 행동·현재 HTML·현재 행동·다음 HTML 전달 | `build.py`의 `if current not in pages`. 마지막 화면도 이 분기를 거침 |
| 미등록 요소에 현재 HTML·현재 행동·다음 HTML 전달, 요소와 전이를 함께 추가 | `build.py`의 `if element and pair not in elements`. 동일 페이지 전이도 보존 |
| 이미 등록된 요소 재조작 | 원본 이력 전체 유지. `additional_observations`에 재관찰을 기록하고 최초 전이를 유지 |

기능 질의의 목적과 입력은 논문에서 가져왔다. 두 질의의 문안, 탐색과 번역 프롬프트는 이 프로젝트에서 작성했다. 모든 모델 판단은 LangChain의 `ChatOpenAI`와 OpenAI Responses API를 거친다. 최초 호출 시 인증된 모델 목록의 지정 ID를 조회하고 각 응답의 실제 모델 ID를 기록한다. API 오류는 실행 결과에 남기고 종료 코드 1을 반환한다. [그래프 구축기](build.py) · [프롬프트와 모델 어댑터](models.py) · [OpenAI 모델 명세](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [LangChain 어댑터](https://reference.langchain.com/python/langchain-openai/chat_models/base/ChatOpenAI)

## 웹 번역에 추가한 정책

- **탐색 범위**는 검수 주소에서 시작해 기본 최대 3회 조작이다. 보이는 텍스트나 컨트롤 이름이 정확히 일치하는 후보를 찾고 같은 컨트롤을 가리키는 하위 노드는 합친다. 고유 후보는 직접 선택하고 서로 다른 후보가 남으면 위치와 함께 `ambiguous_target`으로 종료한다. 문구가 보이지 않을 때만 Sol이 후보 목록에서 다음 조작을 고른다.
- **근거**는 실제 화면에서 수집한다. 컨트롤은 클릭 또는 텍스트 입력 전후의 DOM을, 읽는 문구는 표시 위치와 도달 경로를 저장한다. 조작이 끝나면 텍스트·컨트롤·상태의 출현 횟수를 비교한다. 변화가 없는 조작도 이력에 남는다. URL 이동, 조작 영역의 변화, 패널 개폐를 확인하지 못하면 `no_visible_change`로 기록한다. 미발견·한도 도달·비활성·재현 실패도 구분한다.
- **페이지 ID**는 정규화한 경로·쿼리·프래그먼트와 보이는 영역·제목·컨트롤의 순서, 역할, 이름, 선택·펼침 상태 등을 직렬화해 해시한다. 같은 URL에서 폼이 하나 늘거나 탭·모달이 바뀌면 새 ID가 될 수 있다. DOM ID, CSS 클래스, 좌표는 제외하고 시각 형식은 정규화한다. 메인 프레임의 DOM이 관찰 범위이며, 현재 휴리스틱은 비동기 콘텐츠 로딩으로도 화면을 나눌 수 있다.
- **요소 ID**는 영역 이름·역할·표시 이름과 동일 조합의 출현 순번이다. 실제 조작용 CSS 경로는 별도로 저장한다. 같은 이름·역할의 요소가 재정렬되는 화면에서는 순번이 바뀔 수 있다.
- **캐시**는 SQLite에 사이트·오리진·모델·식별 정책 버전·프롬프트·페이지·요소별 기능을 보관한다. 그래프는 키마다 새로 만들고, 캐시가 적중해도 해당 그래프의 요소와 이번에 관찰한 도착 상태를 함께 등록한다.
- **번역 HTML**은 Joe & Shin의 공개 QA 기본 설정을 따른다. 번역 대상이 보였던 스냅샷을 정제하고 첫 일치 문구를 `<TRAN_0>`로 표시해 양옆 128문자씩 추출한다. 첫 일치가 선택한 요소와 다르거나 정제 후 문구를 찾을 수 없으면 사유를 기록한다. [저자들의 QA 실행 코드](https://github.com/byunggilljoe/contextful-web-translation/blob/62cdb7fe3bb6dd3ec07dbeca065c6e6e8c2a352a/run.py#L58) · [사용한 원본 함수](vendor/joe_shin/process_html.py)
- 비교에 사용할 파일은 이력의 `translation_html.source_snapshot`에 기록한다. 공개 웹은 원본 DOM을 사용하고, 로컬 앱은 승인된 UI만 담은 `.view.html`을 `<html><body>…</body></html>`로 감싸 사용한다. 구형 이력의 새 API 번역에도 같은 규칙을 적용하며 필요한 스냅샷이 없으면 실패한다. `--recorded`는 당시 입력을 그대로 재생한다.

## 실제 실행 및 사후 검수

2026년 11월 22일 Chromium에서 보이는 `Add Job` 버튼은 하나였다. 클릭 전 상태 `p-5fb506bcd287c8ba`에서 `WORK EXPERIENCE / button / Add Job / 1`을 누르자 `p-13f3579c2b044f0c`가 됐다. 회사·직책·날짜·업무 설명의 두 번째 묶음이 생겼다. 그래프에는 페이지 2개, 요소 1개, 전이 1개가 들어갔다. 모델은 해당 요소를 “두 번째 빈 경력 항목을 추가”하는 기능으로 해석했고 **경력 추가**를 반환했다. [이력](examples/openresume/history.json) · [그래프](examples/openresume/graph.json)

번역이 끝난 뒤 원본 CSV의 29행과 대조했다. 사람이 기술한 “이전에 일한 직장과 업무 내용을 한 건 더 입력”하는 용도와 관찰이 일치한다. 원문만 제공한 기존 후보는 **채용 공고 추가**, HTML을 제공한 기존 후보는 **경력 추가**였다. 이 사례에서는 HTML 기준선과 그래프 번역이 같은 결과를 냈다. [프로젝트 연구 메모](https://app.notion.com/p/41e9ebc95d96802b873de477b2873adf) · [Joe & Shin 기준선 코드·데이터](https://github.com/byunggilljoe/contextful-web-translation)

| 실행 | LLM 호출 | 기능 캐시 적중 | 입력 토큰 | 출력 토큰 | 총 토큰 | 소요 시간 |
|---|---:|---:|---:|---:|---:|---:|
| 초기 공개 웹 실행 | 4 | 0 | 20,669 | 104 | 20,773 | 25.849초 |
| 영역별 변화·스크린샷을 저장한 최종 공개 웹 실행 | 4 | 0 | 21,056 | 98 | 21,154 | 20.415초 |
| 최종 기록 응답 4개로 재생 | 0 | 0 | 0 | 0 | 0 | 0.007초 |
| **구축 중 에이전트 API 사용 합계** | **8** | **0** | **41,725** | **202** | **41,927** | |

최종 실행의 실제 응답 모델은 네 번 모두 `gpt-6.2-sol`이었다. 페이지 분석 2회, 요소 분석 1회, 번역 1회였다. 고유 버튼을 바로 찾았으므로 탐색 판단 호출은 0회였다. 기록 응답을 사용하는 재생에서 그래프와 번역 입력이 실제 실행본과 바이트 단위로 같았다. [실제 실행 집계](examples/openresume/summary.json) · [기록 재생 집계](examples/openresume-replay/summary.json)

## 테스트

```bash
poetry run python -m unittest discover -s tests -v
```

고정 응답 이력 테스트는 페이지·요소 질의의 정확한 인자, 첫 단계와 마지막 단계, 재방문, 동일 페이지 클릭, 같은 요소의 다른 도착지, 정적 화면, 키 간 캐시 적중 후 새 그래프의 전이를 검증한다. 로컬 Chromium 테스트는 중복 버튼, 탐색 한도, 모달, 시각 변화, 탭 구분을 검증한다. CSV 테스트는 필수 열, 추가 열 제외, 첫 행 실패 후 같은 원문의 서로 다른 주소 처리, 행별 결과와 토큰 합계를 검증한다. [저장된 테스트 이력](tests/short-history.json)
