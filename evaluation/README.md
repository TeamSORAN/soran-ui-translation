# 웹 UI 번역 평가

## 화면 기능 설명과 요소 기능 설명을 따로 추가한 100문항 실험

같은 앞뒤 맥락 입력에 보관된 화면 기능 설명만 추가하거나 요소 기능 설명만 추가해 각각 100건을 번역했다. 기존의 앞뒤 맥락 단독 조건과 두 설명을 함께 넣은 조건을 같은 문항 ID로 짝지었다. 네 조건에 동일한 블라인드 채점 입력을 적용하고, 같은 문항에서 동일한 번역 문구는 점수를 공유했다.

| 추가한 설명 | 평균 (5점) | 앞뒤 맥락 단독 대비 상승 / 동점 / 하락 |
| --- | ---: | ---: |
| 없음 | 4.72 | 0 / 100 / 0 |
| 화면 기능 | 4.62 | 4 / 86 / 10 |
| 요소 기능 | 4.68 | 5 / 89 / 6 |
| 화면·요소 기능 | 4.73 | 6 / 89 / 5 |

두 설명을 함께 넣어 점수가 바뀌었던 11문항에서, 결합 조건의 점수 변화가 화면 단독에서만 재현된 것은 4건, 요소 단독에서만 재현된 것은 1건, 두 단독 조건에서 각각 재현된 것은 4건이었다. 나머지 2건은 결합 조건에서만 점수가 바뀌었다. 문항·조건별 번역은 한 번씩 실행했다.

[11문항의 네 번역·점수·기능 설명](results/interactive-graph-eval-100/context_split_functions/changed-11.csv) · [전체 100문항](results/interactive-graph-eval-100/context_split_functions/paired.csv). 재현 명령은 `python -m evaluation.context_split_functions`이다.

## 앞뒤 맥락에 그래프의 화면·요소 기능 해석을 추가한 100문항 실험

`interactive-graph-eval-100`의 기존 앞뒤 맥락 번역 입력을 문항별 해시로 검증하고, 원래 그래프 번역 요청에서 화면·요소 기능을 설명한 문장만 순서대로 덧붙였다. 같은 번역 모델(`gpt-6.2-sol`, 추론 강도 `low`)로 100문항을 번역했다. 평가자는 기존과 같은 화면 근거와 후보 번역만 보았다. 문항 내 기존 후보와 일치한 82건은 점수를 재사용했고, 새로운 후보 18건은 `qwen3.8-flash`로 블라인드 채점했다.

평균은 앞뒤 맥락만 제공했을 때 4.72점, 기능 해석 추가 시 4.73점이었다. 6문항에서 상승하고 5문항에서 하락했으며 89문항에서 동점이었다. 동점 중 70문항은 번역 문구도 동일했다. 기존 그래프가 앞뒤 맥락을 앞섰던 7문항 중에서는 `Copy us`와 `HTML Computercode` 두 문항에서 점수가 올랐다.

[100문항의 두 번역·점수 차이·추가한 기능 설명](results/interactive-graph-eval-100/context_plus_functions/paired.csv) · [집계](results/interactive-graph-eval-100/context_plus_functions/summary.json). 저장소 루트에서 `python -m evaluation.context_plus_functions`로 실행하거나 `--check`로 입력만 검증할 수 있다.

## 주변 HTML을 유지하고 조작·변화 기록을 제외한 실험

같은 100문항의 기존 그래프 번역 요청에서 화면 전이(`observed_transitions`), 추가 관찰(`additional_observations`), 단계별 변화(`observed_changes`)를 제거했다. 추가 관찰 필드는 모든 문항에서 빈 배열이었다. 주변 HTML, 원문, 대상 요소, 시스템 지침, 페이지·요소 기능 설명은 기존 요청과 동일하다. 기능 설명에는 클릭 결과에 대한 요약이 포함될 수 있다.

`gpt-6.2-sol`(추론 강도 `low`)로 다시 번역했을 때 기존 그래프 번역과 문구가 일치한 문항은 54개, 달라진 문항은 46개였다. 최종 번역의 입력·출력 토큰 합계는 62,478개(문항당 624.78개)였다.

| 그래프 번역 조건 | 평균 (5점 만점) | 5점 문항 | 기존 그래프 대비 상승 / 동점 / 하락 |
| --- | ---: | ---: | --- |
| 기존 그래프 | 4.53 | 71 | — |
| 주변 HTML만 제외 | 4.61 | 74 | 9 / 86 / 5 |
| 조작·변화 기록만 제외 | 4.51 | 66 | 8 / 81 / 11 |

평가자 `qwen3.8-flash`는 방식 이름을 가린 번역 후보와 기존 채점 때와 동일한 화면 근거를 사용했다. 조작·변화 기록 제외 번역 중 77개는 같은 문항에서 이미 채점한 후보와 일치하여 점수를 재사용했고, 23개는 새로 채점했다. 주변 HTML만 제외한 조건과 직접 비교하면 조작·변화 기록만 제외한 조건이 6문항에서 높았고 82문항에서 같았으며 12문항에서 낮았다.

[세 조건의 문항별 번역과 점수](results/interactive-graph-eval-100/graph_without_observations/paired.csv) · [점수 분포와 조건별 비교](results/interactive-graph-eval-100/graph_without_observations/summary.json). 번역 명령은 `python -m evaluation.graph_without_observations`, 저장된 번역을 채점하는 명령은 `python -m evaluation.score_graph_ablations`이다.

## 그래프 번역에서 주변 HTML을 제외한 실험

`interactive-graph-eval-100`의 기존 그래프 번역 요청 100개에서 최종 입력 필드 `marked_surrounding_html`만 제거했다. 영어 원문, 대상 요소 정보, 페이지·요소 기능 설명, 실제 조작·변화 기록과 시스템 지침은 동일하다. 기존 탐색과 그래프 생성 결과를 재사용했다.

| 최종 그래프 번역 입력 | 평균 점수 (5점 만점) | 5점 문항 | 최종 번역의 문항당 평균 토큰 |
| --- | ---: | ---: | ---: |
| 주변 HTML 포함 | 4.53 | 71 | 2,529.80 |
| 주변 HTML 제외 | 4.61 | 74 | 2,392.31 |

주변 HTML을 제외했을 때 9문항의 점수가 올랐고 86문항은 같았으며 5문항은 낮아졌다. 69문항에서 기존 그래프 번역과 문구가 정확히 일치했다. 두 조건은 같은 번역 모델(`gpt-6.2-sol`, 추론 강도 `low`)을 사용했다. 기존 결과는 Batch API, 새 번역은 동기 Responses API로 생성했다. 토큰 수는 최종 번역 호출의 입력과 출력 합계다.

평가자(`qwen3.8-flash`)에게는 기존 평가의 문항별 화면 근거를 제공했다. 기존 세 방식 중 같은 문항에 동일한 후보가 있던 71건은 검증된 기존 점수를 사용했고, 새 후보 29건은 번역 방식 이름을 숨기고 개별 채점했다. 과거 번역 간 의미 차이로 선별한 100문항에서 조건별로 한 번씩 번역한 결과다.

[문항별 번역·점수 비교](results/interactive-graph-eval-100/graph_without_html/paired.csv) · [결과 요약](results/interactive-graph-eval-100/graph_without_html/summary.json). 기존 실행 폴더에서 `python -m evaluation.graph_without_html`로 재개할 수 있으며, `--check`로 API 호출 없이 원래 요청과 평가 근거를 검증할 수 있다.

## interactive-graph-eval-100에서 평가 맥락을 번역에 제공한 실험

같은 100문항에서 평가자가 본 화면 근거를 번역 모델에도 그대로 제공했을 때 평균 **4.72/5점**을 받았다. 문항별로 그래프 방식과 비교하면 18문항에서 점수가 높았고, 75문항에서 같았으며, 7문항에서 낮았다. 기존에 번역 간 의미 차이가 관찰되어 선별된 표본이며, 점수는 해당 맥락을 본 자동 평가자의 판단이다.

| 번역 방식 | 평균 점수 (5점 만점) | 5점 문항 수 | 문항당 평균 토큰 |
| --- | ---: | ---: | ---: |
| 원문만 | 4.37 | 59 | 69.56 |
| 선행연구 (클릭 전 HTML ±128자) | 4.39 | 65 | 270.81 |
| 앞뒤 맥락만 제공 (이번 실험) | **4.72** | **79** | 8,002.98 |
| 그래프 | 4.53 | 71 | 103,022.68 |

새 조건은 원문 단독 조건의 시스템 지침과 영어 원문을 유지했다. 98문항에는 기존 채점 요청의 클릭 전 HTML(대상 양옆 각 512자), 관찰된 URL·제목·DOM 변화, 클릭 직후 가시 DOM을 복사했다. 나머지 2문항에는 평가자와 동일하게 클릭 전 HTML만 제공했다. 번역 모델에 추가한 정보는 이 화면 근거뿐이다. 98개는 기존 실험에서 다시 수집한 화면이고, 2개(`eval-043`, `eval-060`)는 기존 실험에서 사용한 데이터셋 저장 화면이다.

기존 세 방식의 번역과 점수를 재사용했다. 저장 화면으로 복원한 채점 요청 300개의 해시가 기존 기록과 일치하는지 확인한 뒤, 새 조건만 같은 모델(`gpt-6.2-sol`, 추론 강도 `low`)의 동기 Responses API로 번역했다. 61문항은 번역이 기존 후보와 정확히 같아 해당 점수를 재사용했고, 새 후보 39개는 같은 평가자(`qwen3.8-flash`)가 방식 이름을 가린 채 개별 채점했다. 표의 토큰은 번역 방식별 입력·출력 합계의 문항 평균이다. 그래프에는 탐색·기능 해석 호출이 포함되고, 앞뒤 맥락 조건은 이미 수집한 화면을 사용했다. 채점 토큰은 네 방식 모두에서 제외했다.

[문항별 번역과 점수 400건](results/interactive-graph-eval-100/scores.csv) · [방식별 점수 분포와 토큰](results/interactive-graph-eval-100/summary.csv)

기존 `ui-200`, `ui-200-snapshot-supplement`, `ui-200-results` 실행 폴더가 있는 저장소 루트에서 `python -m evaluation.context_control`로 재개하거나 재현할 수 있다. `--check`를 붙이면 API 호출 없이 기존 채점 입력의 일치 여부만 검증한다.

## 고유 277문항 실험 결과

처음 수집한 100문항과 누적 표본 177문항을 합산했다. 누적 표본은 1차 100문항과 추가 77문항으로 구성된다. 문항 ID와 도메인·영어 원문 조합은 각각 277개로 고유하다. 점수는 5점 만점이며, 문항당 토큰은 해당 방식의 입력·출력 토큰 합계를 277로 나눈 값이다.

| 방식 | 평균 점수 | 문항당 평균 토큰 | 총 토큰 |
| --- | ---: | ---: | ---: |
| 그래프 기반 | 4.560 | 106,083.53 | 29,385,138 |
| HTML 문맥 | 4.375 | 272.74 | 75,550 |
| 원문 단독 | 4.285 | 69.30 | 19,196 |
| 블라인드 채점 | — | 25,165.14 | 6,970,744 |

그래프 기반에는 탐색과 기능 해석이 포함된다. 번역 831건에서 문항별 고유 후보 694개를 채점했다. 새 화면을 수집한 문항은 271개, 데이터셋에 저장된 화면을 사용한 문항은 6개다. [초기 200문항 결과](runs/ui-200-results/) · [추가 77문항 및 누적 177문항 결과](runs/ui-177-results/) · [누적 표본의 문항별 토큰](runs/ui-177-results/tokens-by-item.csv)

## 200문항 신규 수집 및 평가

[`evaluation.pipeline`](pipeline.py)는 [첫 번째 100건](datasets/interactive-graph-eval-100/targets.jsonl)과 [두 번째 100건](datasets/interactive-graph-ui-100-20261203/targets.jsonl)의 **진입 URL**에서 Chromium을 열어 각 요소를 다시 찾는다. 두 입력 파일에는 원본 문항 ID, 사이트, 도메인, 분야, 진입 URL, 영어 원문, 요소 역할만 담았다. 출처는 각각 [기존 데이터셋](../datasets/interactive-graph-eval-100/dataset.csv)과 [누적 검증표본](../experiments/data/interactive-graph-ui/누적_검증표본.csv)의 1차 수집분이다. 두 표본 모두 과거 번역 간 의미 차이가 관찰된 사례로 선별되어 결과 평균의 해석 범위도 이 표본이다.

저장소 루트에서 Python 3.11 이상으로 실행한다. 먼저 입력과 실험 규모를 확인할 수 있다.

```bash
git submodule update --init contextless-web-translation
python -m pip install -r evaluation/requirements.txt
python -m evaluation.pipeline plan
```

실측을 시작할 때 Chromium을 설치하고 저장소 루트 또는 `evaluation/.env`에 번역용 `OPENAI_API_KEY`와 채점용 `BAZE_API_KEY`를 설정한다. 두 키 모두 프로세스 환경 변수로도 지정할 수 있다.

```bash
python -m playwright install chromium
python -m evaluation.pipeline run
```

| 번역 방식 | GPT-6.2 Sol에 주는 입력 |
| --- | --- |
| `graph_agent` | [graph_agent](../graph_agent/)가 탐색한 화면, 요소 기능, 실제 전후 변화, 대상 표시 HTML로 구성한 원래 번역 프롬프트 |
| `html_qa` | [선행연구 실행기](../contextless-web-translation/run.py)의 `fragment(window=128)`, `qa_messages`, `parse_translation`. 대상 조작 직전 HTML에서 표시한 원문 양옆 각 128자 |
| `source_only` | 그래프 번역과 같은 시스템 지침 중 간결하고 자연스러운 한국어 UI 문구 하나를 요구하는 문장과 영어 원문만 제공 |

탐색 결정, 그래프 기능 해석, 세 번역 조건은 모두 OpenAI Batch API에서 `/v1/responses`로 처리한다. 모델은 `gpt-6.2-sol`, 추론 강도는 `low`다. 같은 입력·출력 토큰량 기준으로 동기 API 대비 비용이 50% 낮다. 24시간 처리 창은 제출한 배치 하나에 적용된다. [OpenAI Batch 안내](https://developers.openai.com/api/docs/guides/batch)

200문항에서 현재 준비된 요청을 모아 제출한다. 탐색 결정이 필요한 페이지는 배치 응답을 받은 뒤 다시 열고, 각 단계의 후보가 일치하는지 검증한 후 조작한다. 캡처가 완료되면 같은 화면으로 HTML 대조군과 그래프 번역을 만들고 표시된 원문 조각의 일치를 확인한다. 페이지·요소 기능 해석과 두 대조군 번역은 함께 제출할 수 있다. 그래프 번역은 해당 문항의 기능 해석이 모두 도착한 다음 제출한다.

**블라인드 채점.** [평가자 선정 절차](../docs/llm-judge-selection.md)와 같은 BAZE 모델 ID `qwen3.8-flash`를 사용한다. 한 요청에 한국어 후보 하나와 동일 문항의 공통 근거만 제시한다. 대상 자체의 클릭에서 변화가 확인되면 클릭 전 ±512자 HTML, URL·제목·DOM 변화, 직후 가시 DOM(최대 32,000자)을 제공한다. 정적 요소 또는 관찰된 가시 변화가 없는 클릭에는 클릭 전 ±512자 HTML만 제공한다. 문항 내 동일한 번역은 한 번 채점하고 해당 방식마다 그 점수를 반영한다. 미완료 응답과 최종 1~5점을 판독할 수 없는 응답은 재시도 대상으로 남긴다.

**실행과 재개.** 기본 실행 폴더는 `evaluation/runs/ui-200/`이다. `run`은 다음 세 단계를 순서대로 실행한다. 각 단계에 동일한 `--run-dir 경로`를 지정하면 별도 실험으로 실행할 수 있다.

```bash
python -m evaluation.pipeline translate
python -m evaluation.pipeline judge
python -m evaluation.pipeline report
```

- `translate`는 문항별 `capture/`에 수집 이력과 전후 raw/view HTML을, 문항 폴더에 새 그래프와 세 번역을 저장한다. `openai-batch.sqlite`의 `jobs`에는 원격 배치 ID, `requests`에는 문항·단계별 프롬프트와 판독 결과, `results`에는 요청 ID별 원본 응답과 API가 반환한 토큰 사용량이 남는다.
- 중단 후 같은 명령으로 재개하면 제출한 배치의 결과를 회수한다. 일부 요청이 실패하거나 배치가 만료된 경우 완료된 결과를 보존하고, 재실행 때 필요한 요청만 다시 제출한다. 사이트 차단이나 요소 변경 등은 `translation-failures.json`과 시도 폴더에서 확인한다. 계정의 대기 토큰 한도에 맞춰 파일당 요청 수를 줄이려면 예를 들어 `python -m evaluation.pipeline run --batch-size 50`을 사용한다.
- `judge`는 세 번역이 모두 준비된 200문항을 채점한다. `ratings.sqlite`에 후보별 응답과 점수를 보존하여 중단 후 재개할 수 있다. `scores.csv`의 600행으로 후보와 각 방식의 대응을 확인할 수 있다.
- `report`는 200문항 × 3방식이 빠짐없이 채점되었는지 확인하고 `means.csv`와 터미널에 결과를 표시한다. 행은 두 데이터셋과 합산 표본, 열은 표본 수(100·100·200)와 방식별 1~5점 산술평균이다. 각 문항의 가중치는 동일하다.

`python -m evaluation.token_usage`는 같은 실행 폴더에서 회수한 API 응답을 읽어 `tokens-by-item.csv`(200문항), `tokens-by-dataset.csv`(두 표본과 전체), `tokens-by-stage.csv`(문항별 탐색·그래프 해석·번역·채점 단계)를 작성한다. 별도 실행 폴더에는 `--run-dir`을 지정한다. 입력·출력·총 토큰은 공급자가 세 수치를 모두 보고한 응답의 합이다. 재시도로 여러 응답이 생기면 모두 집계하고, 공통 번역 후보를 한 번 채점한 경우 한 번만 집계한다. `responses_without_usage`는 토큰 수치가 누락된 응답 수다. 실행 도중 내보낸 파일은 그 시점까지 회수한 응답만 포함한다.

## 기존 100문항 저장 스냅샷 평가 (`run_eval.py`)

`capstone-ui-translation` 저장소 내부만으로 독립 실행되는 OpenAI API 평가 도구입니다.  
외부 경로 의존 없이 저장소 내부의 벤더 HTML 정제기([`graph_agent/vendor/joe_shin/process_html.py`](../graph_agent/vendor/joe_shin/process_html.py))와 100개 평가 데이터셋([`datasets/interactive-graph-eval-100`](../datasets/interactive-graph-eval-100))의 저장된 스냅샷을 사용합니다.

## 1. API 키 설정 (`.env`)

아래 우선순위로 `OPENAI_API_KEY`를 자동 탐색합니다(직접 `--env-file` 지정 시 최우선).

1. `evaluation/.env`
2. `capstone-ui-translation/.env` (저장소 루트)
3. `graph_agent/.env`
4. 프로세스 환경 변수 `OPENAI_API_KEY`

예시 설정:
```bash
cp evaluation/.env.example .env
# .env 파일에 OPENAI_API_KEY=sk-... 입력
```

## 2. 문항별 심사 맥락

- 기본값인 **`--mode conditional`**은 두 번역 후보에 같은 근거를 제공합니다. 대상 요소의 클릭으로 URL 또는 DOM 변화가 확인된 문항은 아래 DOM 입력을 사용합니다. 변화가 없거나 비활성 정적 요소로 확인된 문항은 클릭 전 HTML만 사용합니다. 준비 클릭이 있으면 실제 대상 클릭 직전·직후 스냅샷을 선택합니다. 대상 식별이나 변화 근거가 불분명한 기록은 오류로 표시합니다.
- **`--mode dom` (모든 문항에 전후 DOM 제공)**
  1. **클릭 전 HTML (`±512자`)**: `s0.raw.html`에 선행연구 정제(`clean`) 및 `<TRAN_0>` 마킹 적용
  2. **클릭 후 객관적 변화 (`history.json`)**: `url_before → url_after`, 제목 변화, DOM 추가/삭제 팩트
  3. **클릭 후 가시 DOM (`s1.view.html`)**: 상호작용 직후 실제 화면 DOM(최대 32,000자)
  - 자기 해석 편향(circularity bias)을 막기 위해 `graph_agent`가 생성한 `interpreted_page_functions` / `interpreted_element_functions`는 제외합니다.
- **`--mode static` (선행연구 방식 대조군)**: 클릭 전 `±512자` 정제 HTML만 제공

세 모드 모두 번역 출처를 숨긴 **블라인드 단독 채점(1~5점)** 으로 실행됩니다. 각 결과의 `context_mode`에 실제 제공한 맥락(`dom` 또는 `static`)을, 요약의 `items_by_context_mode`에 문항 수를 기록합니다. 기본 출력 파일명은 실행 모드별로 구분합니다.
자세한 입력 맥락, 전체 프롬프트 원문, 실제 입력 예시는 [JUDGE_PROMPT.md](./JUDGE_PROMPT.md)를 참고하세요.

## 3. 실행 예시

`graph_agent/.venv/bin/python` (또는 `evaluation/requirements.txt`가 설치된 Python)으로 실행하세요.

```bash
cd /home/ubuntu/projects/capstone/capstone-ui-translation

# 1) 객관적 상호작용 전후 DOM 맥락 JSONL 내보내기 (API 호출 없음)
graph_agent/.venv/bin/python evaluation/run_eval.py export-contexts \
  --output evaluation/outputs/dom_contexts.jsonl

# 2) 대상 클릭의 변화 유무에 따라 맥락을 선택하는 블라인드 채점
graph_agent/.venv/bin/python evaluation/run_eval.py judge \
  --mode conditional \
  --model gpt-6.2-sol \
  --workers 8

# 3) 선행연구 정적 ±512 HTML Judge 대조 실험
graph_agent/.venv/bin/python evaluation/run_eval.py judge \
  --mode static \
  --model gpt-6.2-sol \
  --output evaluation/outputs/static_judge_results.jsonl \
  --summary evaluation/outputs/static_judge_summary.json

# 4) 다른 OpenAI 모델(예: gpt-5.4-nano / gpt-4o)로 양측 번역 재실행 후 블라인드 채점
graph_agent/.venv/bin/python evaluation/run_eval.py translate-prior \
  --model gpt-5.4-nano --output evaluation/outputs/prior_54nano.jsonl

graph_agent/.venv/bin/python evaluation/run_eval.py translate-graph \
  --model gpt-5.4-nano --output evaluation/outputs/graph_54nano.jsonl

graph_agent/.venv/bin/python evaluation/run_eval.py judge \
  --mode conditional --model gpt-6.2-sol \
  --prior-predictions evaluation/outputs/prior_54nano.jsonl \
  --graph-predictions evaluation/outputs/graph_54nano.jsonl
```
