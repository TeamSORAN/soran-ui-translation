# 웹 UI 번역 평가 LLM 선정 방법

**선정 모델은 Qwen 3.8 Flash다.** 2026년 12월 4일 기준, 15개 LLM이 같은 한국어 번역 후보 92개를 채점했다. 설문 참가자 11명의 평균 평점과 비교한 결과, Qwen 3.8 Flash의 평균 절대 오차(MAE)가 **0.632727점**으로 가장 낮았다. 클릭 전후 DOM을 제공한 문항과 클릭 전 HTML만 제공한 문항에서 각각 2위를 기록했다. [전체 순위와 비용](../judge-results/conditional/ranking-with-credits.csv)

## 1. 사람 평가의 기준값

Joe와 Shin(2026)은 같은 번역에 대해 사람들의 평균 점수와 각 평가 LLM의 점수를 구하고, 두 값의 절대 차이가 평균적으로 가장 작은 LLM을 평가자로 선정한다. 이 실험에서는 그 선정 기준을 한국어 웹 UI 번역 설문에 적용한다. [논문 §5.4 및 부록 A.4.1](https://doi.org/10.1016/j.eswa.2026.133227)

참가자 11명은 영어 UI 문구 30개에 대한 한국어 번역을 1~5점으로 평가했다. 각 문항에는 Chrome 번역, 사람 번역, GPT 6 Sol 단독 번역, GPT 6 Sol의 HTML 맥락 번역, GPT 6.2 Sol의 그래프 에이전트 번역이 대응한다. 같은 문항에서 여러 방식이 같은 한국어 문구를 만들면 참가자에게 한 번만 제시한다.

| 단위 | 개수 | 용도 |
| --- | ---: | --- |
| 문항별 고유 번역 후보 | 92개 | 참가자와 평가 LLM이 각각 점수를 매기는 단위 |
| 참가자별 실제 응답 | 1,012건 | 후보마다 같은 11명의 평점을 평균해 사람 기준값 산출 |
| 문항 × 번역 방식 | 150행 | 후보 점수를 해당 방식에 연결해 최종 MAE 산출 |

사람 평균은 실제 응답에서 계산한다. 문항별 평점 파일은 같은 응답을 150행으로 요약한 자료다. [실제 응답](../experiments/data/survey-11/responses.csv) · [문항별 평점](../experiments/data/survey-11/item-ratings.csv) · [계산된 사람 평균](../judge-results/conditional/human_means.csv)

## 2. 블라인드 채점과 맥락 선택

평가 LLM은 한 번에 한국어 번역 후보 하나를 보고 점수를 매긴다. 한 문항의 모든 후보에는 같은 페이지 근거를 붙이고, 이 입력을 15개 모델에 공통으로 사용한다. 번역 방식, 사람 평점, 다른 후보, 그래프 에이전트가 해석한 페이지·요소 기능은 공개하지 않는다. 클릭 전 HTML에는 영어 원문을 `<TRAN_0>`로 표시하고 그 양옆을 최대 512자씩 담는다.

| 대상 요소의 상태 | 모델에 제공하는 페이지 근거 | 문항 | 고유 후보 | MAE 계산 행 |
| --- | --- | ---: | ---: | ---: |
| 클릭 후 변화가 확인됨 | 클릭 전 HTML, 클릭 직후 가시 DOM, 전후 URL·제목 및 DOM 추가·삭제 기록 | 18 | 55 | 90 |
| 정적 요소이거나 클릭 후 가시 변화가 없음 | 클릭 전 HTML | 12 | 37 | 60 |

변화는 **번역 대상 자체를 클릭한 단계**에서 확인한다. 예를 들어 `Letter`는 용지 크기 메뉴를 연 다음 선택하는 항목이므로, 메뉴가 열린 상태인 `s1`에서 `Letter`를 선택한 직후의 `s2`를 사용한다. 클릭 후 가시 DOM이 32,000자를 넘으면 앞 28,000자와 뒤 4,000자를 제공한다. [문항별 맥락과 스냅샷](../judge-results/conditional/context-audit.csv) · [설문 맥락 구성 코드](../experiments/survey_dom.py)

채점 척도는 **1점** 의미가 틀리고 오류 원인을 판단하기 어려움, **2점** 의미가 틀림, **3점** 문맥에서 의미가 전달됨, **4점** 의미는 맞지만 한국어 표현이 어색함, **5점** 의미가 맞고 웹 UI에서 자연스러움이다. DOM 조건에서는 짧은 근거와 최종 점수를, HTML 단독 조건에서는 최종 점수를 요청한다. 응답 끝의 1~5 정수를 사용하며, 92개 후보 모두에서 유효한 점수를 얻은 모델을 순위에 포함한다. [채점 프롬프트](../evaluation/dom_context.py) · [점수 판독과 집계](../experiments/select_translation_judge.py)

## 3. MAE 계산과 선정 결과

문항 $q$와 번역 방식 $m$에 대해 $H_{q,m}$은 해당 번역에 대한 11명의 평균 평점이고, $S_{q,m}$은 평가 LLM이 같은 번역에 준 점수다. 공식 선정 지표는 다음과 같다.

$$
\mathrm{MAE}=\frac{1}{150}\sum_{q=1}^{30}\sum_{m=1}^{5}\left|S_{q,m}-H_{q,m}\right|
$$

같은 문항에서 세 방식이 동일한 번역을 냈다면 모델은 한 번 채점하고, 그 점수와 사람 평균의 차이를 세 방식에 각각 반영한다. 이 방식으로 모든 문항과 번역 방식에 동일한 비중을 준다. 전체 MAE는 **DOM 조건 MAE × 90/150 + HTML 단독 조건 MAE × 60/150**으로도 계산할 수 있다.

| 전체 순위 | 요청 모델 ID | 전체 MAE | 클릭 전후 DOM 순위 / MAE | 클릭 전 HTML 순위 / MAE |
| ---: | --- | ---: | ---: | ---: |
| 1 | `qwen3.8-flash` | 0.632727 | 2 / 0.622222 | 2 / 0.648485 |
| 2 | `deepseek-v4.1-flash` | 0.652121 | 3 / 0.641414 | 4 / 0.668182 |
| 3 | `k-exaone_v2.5` | 0.665455 | 5 / 0.667677 | 3 / 0.662121 |
| 4 | `gpt-6-luna` | 0.666061 | 12 / 0.707071 | 1 / 0.604545 |
| 5 | `qwen4-max` | 0.671515 | 1 / 0.618182 | 13 / 0.751515 |
| 6 | `gemini-4-neon` | 0.684242 | 4 / 0.646465 | 12 / 0.740909 |
| 7 | `claude-haiku-5-5` | 0.686667 | 10 / 0.695960 | 5 / 0.672727 |
| 8 | `gpt-6.2-sol` | 0.687879 | 9 / 0.684848 | 6 / 0.692424 |
| 9 | `gemini-3.8-flash` | 0.691515 | 7 / 0.675758 | 8 / 0.715152 |
| 10 | `gemini-4-hydrogen` | 0.700606 | 7 / 0.675758 | 11 / 0.737879 |
| 11 | `seed-2-0-pro-260328` | 0.708485 | 11 / 0.698990 | 9 / 0.722727 |
| 12 | `glm-5.3-flash` | 0.710303 | 13 / 0.709091 | 7 / 0.712121 |
| 13 | `grok-4-1-fast` | 0.752121 | 14 / 0.770707 | 10 / 0.724242 |
| 14 | `google/gemma-4-31B-it` | 0.764242 | 6 / 0.668687 | 14 / 0.907576 |
| 15 | `solar-pro4` | 1.076364 | 15 / 1.049495 | 15 / 1.116667 |

DOM 문항에서는 **Qwen 4 Max**, HTML 단독 문항에서는 **GPT 6 Luna**가 사람 평가에 가장 가까웠다. 두 조건은 서로 다른 문항으로 구성되므로 이 수치는 각 문항군에서의 일치도를 나타낸다. 같은 문항에 DOM을 추가했을 때의 효과를 추정하려면 해당 문항을 두 입력 조건으로 각각 평가해야 한다.

비용은 별도로 기록한다. BAZE 11개 모델의 실측 사용량은 총 **1,909.68크레딧**이다. Google Batch 3개 모델의 응답 토큰 사용량과 배치 요율로 계산한 합계는 **약 US$1.7967**이며, EXAONE 직접 API 비용은 미측정이다. Grok은 92건 모두 요청 ID가 `grok-4-1-fast`, 응답 ID가 `grok-4.3`이었다. Solar는 86건에서 `solar-pro4-260806`을 확인했고 6건은 응답 모델 ID가 미기록이다. [모델별 호출 수·비용·응답 ID](../judge-results/conditional/ranking-with-credits.csv)

## 4. 재현과 결과 확인

저장소 루트에서 다음 두 명령으로 API 호출 없이 150개 사람 평균과 92개 후보의 구성을 확인하고, 실제 채점 메시지 한 건을 열람할 수 있다.

```bash
python experiments/select_translation_judge.py --context conditional --prepare-only
python experiments/select_translation_judge.py --context conditional --show-prompt
```

- **저장된 점수 확인.** `ratings-*.csv`에는 모델별 고유 후보 92개의 점수·원문 응답이, `comparisons-*.csv`에는 150개 문항·방식별 비교 행이 있다. 후자의 `absolute_error` 열 평균이 전체 MAE다. 조건별 MAE는 `question`으로 `context-audit.csv`의 `mode`를 연결하고 `before_after`와 `before_only`별로 같은 열을 평균한다. [Qwen 후보별 응답](../judge-results/conditional/ratings-baze_qwen3.8-flash.csv) · [Qwen 150행 비교표](../judge-results/conditional/comparisons-baze_qwen3.8-flash.csv) · [문항별 맥락](../judge-results/conditional/context-audit.csv)
- **채점 실행.** BAZE 모델은 `--baze-models`와 `BAZE_API_KEY`, EXAONE은 `--models k-exaone_v2.5`와 `EXAONE_API_KEY`를 사용한다. Gemini는 `GEMINI_API_KEY`로 모델별 배치를 제출하고 결과를 수집한다. [실행 예시](../experiments/README.md) · [제공자 설정](../experiments/judge-selection/providers.json) · [Gemini Batch 실행기](../experiments/gemini_batch_judge.py)
- **별도 100문항에 적용.** `evaluation/run_eval.py judge`의 기본 모드도 대상 클릭의 변화 유무에 따라 맥락을 선택한다. 이 데이터셋은 100문항 모두에서 변화가 확인돼 두 번역 후보씩 200개 입력이 DOM 조건에 해당한다. 이 단계에서는 두 번역 방식의 점수를 비교하며, 위 평가자 선정에는 11명 설문의 30문항을 사용한다. [평가 실행 방법](../evaluation/README.md) · [100문항 데이터셋](../datasets/interactive-graph-eval-100/README.md)
