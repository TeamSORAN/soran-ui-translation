![문맥 인식 웹 UI 번역을 위한 결정론적 경량 구조 UI 그래프](docs/assets/soran-banner.png)

경희대학교 2026-2 데이터분석캡스톤디자인 <b>Team SORAN(소란)</b>의 <b>문맥 인식 웹 UI 번역을 위한 결정론적 경량 구조 UI 그래프</b> 연구·평가·시연 통합 저장소입니다.

웹 UI의 버튼·메뉴·링크는 대부분 1–2단어로 짧아 원문 텍스트만으로는 정확한 의미를 파악하기 어렵습니다. 이를 해결하기 위한 선행연구인 [<b>Joe & Shin(2026)</b>](#참고-문헌)은 클릭 전 정적 HTML의 주변 문맥을 활용한 선택적 Q&A 번역(<code>HTML QA</code>)을 제안했습니다. 그러나 정적 화면 텍스트만으로는 실제로 클릭했을 때 어떤 화면으로 이동하거나 어떤 상태 변화가 일어나는지 알 수 없어, 상호작용이 수반되는 웹 UI 요소를 정확히 번역하는 데 한계가 있습니다.

본 연구는 선행연구의 정적 주변 문맥을 <b>클릭 전·후 상호작용을 포착하는 UI 그래프 구조</b>로 확장하는 것을 목표로 합니다. 먼저 클릭 전후 상호작용을 탐색하는 기존 LLM 에이전트 기반 그래프([GraphPilot](#참고-문헌))를 검증했으나, 문항당 약 10.8만 토큰의 막대한 탐색 비용과 LLM 요약에 의한 해석 편향으로 인해 객관적 전후 원시 HTML 맥락보다 오히려 성능이 떨어지는 한계를 발견했습니다. 이에 본 연구는 <b>LLM 호출 없이 100% 결정론적 DOM 파싱만으로 클릭 전·후 핵심 구조와 전이 관계를 압축하는 결정론적 경량 구조 UI 그래프</b>를 제안하고 검증했습니다.

---

## 핵심 요약

- <b>자동 평가 LLM 선정</b>: 선행연구(Joe & Shin, 2026)의 5점 평가 척도와 하이브리드 인간–LLM 평가자 선정 방식을 적용하여, 사람 평가(30문항 · 11명 · 1,012건 응답) 대비 MAE가 가장 낮은 <code>qwen3.8-flash</code>(<b><code>0.632727</code></b>, 15개 후보 모델 중 1위)를 블라인드 평가 모델로 선정했습니다.
- <b>정적 문맥 및 기존 그래프 방식의 한계 규명</b>: 200문항 인터랙티브 UI 평가에서 정적 주변 HTML 문맥(Joe & Shin, 2026 / <code>HTML QA</code>)은 <code>4.395</code>점에 머물러 클릭 후 상호작용 정보의 필요성을 확인했습니다. 이어 검증한 기존 그래프 에이전트(GraphPilot) 역시 <code>4.555</code>점(<code>108,266.04</code> tok/건)으로, 클릭 전후 원시 HTML 맥락만 그대로 제공한 기준선(<code>4.685</code>점, <code>7,982.07</code> tok/건)보다 오히려 성능이 낮았습니다.
- <b>제안 경량 UI 그래프 성과 (200문항 통합)</b>:
  - 전체 평균 <b><code>4.710 / 5.0</code> (전체 대조 방식 중 1위)</b>, 선행연구 <code>HTML QA</code>(<code>4.395</code>) 대비 <b><code>+0.315</code>점</b> 향상, 홀드아웃 검증셋(100문항) 치명적 오역(2점) <b>0건</b>
  - 문항당 평균 <b><code>1,187.95</code> 토큰</b>으로 기존 GraphPilot 대비 <b>약 91배</b>, 클릭 전후 원시 HTML 맥락 대비 <b>약 6.7배</b> 절감
  - 문장 내 인라인 링크 자동 판별 19건 중 <b>17건 만점(5점)</b>, <b>2점 0건</b>

---

## 제안 아키텍처: 결정론적 경량 구조 UI 그래프

별도의 LLM 요약이나 탐색 에이전트 없이, 클릭 전·후 DOM 스냅샷에서 [규칙 기반 파서](evaluation/eval_200_pure_context.py)가 두 개의 노드와 하나의 전이 간선으로 구성된 JSON을 결정론적으로 생성하고 기본 1줄 번역 지시문과 함께 전달합니다.

![결정론적 경량 구조 UI 그래프 구조도](docs/assets/ui-graph-structure.png)

1. <b>클릭 전 UI 구조 노드</b>: URL·제목, <b>배치 유형 자동 판별</b>(단독 UI 컨트롤 181건 vs 문장 내 인라인 링크 19건 + 포함 문장 추출), 요소 역할·속성(<code>href</code>, <code>aria-label</code> 등), 조상 랜드마크·상위 제목, 병렬 형제 라벨(<code>[TARGET]</code> 표기), ±256자 국소 HTML 조각
2. <b>상호작용 전이 간선</b>: URL·DOM 차분 비교로 <b>5가지 전이 유형</b> 자동 분류(<code>페이지 이동</code> 165건 · <code>페이지 내 UI 상태 변화</code> 18건 · <code>필터·앵커 변경</code> 11건 · <code>변화 없음</code> 4건 · <code>보안 검증 차단</code> 2건, 봇 차단 화면 감지 시 도착 노드 자동 격리) 및 원문–도착지 제목 관계 4종
3. <b>클릭 후 화면 구조 노드</b>: 도착 페이지 제목, <code>h1</code> 대제목(최대 2개), <code>h2</code>/<code>h3</code> 섹션 목차(최대 10개), 활성 상태 컨트롤, 본문 주요 컨트롤 샘플(최대 12개), 본문 핵심 도입 문장(최대 5개)

---

## 주요 실험 결과

### 1. 자동 평가 모델(LLM Judge) 선정 (상위 5개 모델 / 전체 15개)

| 순위 | 모델 ID | 전체 MAE | 클릭 전후 DOM (순위 / MAE) | 클릭 전 HTML (순위 / MAE) |
| --- | --- | ---: | :---: | :---: |
| <b>1</b> | <b><code>qwen3.8-flash</code></b> | <b><code>0.632727</code></b> | <b>2 / 0.622222</b> | <b>2 / 0.648485</b> |
| 2 | <code>deepseek-v4.1-flash</code> | <code>0.652121</code> | 3 / 0.641414 | 4 / 0.668182 |
| 3 | <code>k-exaone_v2.5</code> | <code>0.665455</code> | 5 / 0.667677 | 3 / 0.662121 |
| 4 | <code>gpt-6-luna</code> | <code>0.666061</code> | 12 / 0.707071 | 1 / 0.604545 |
| 5 | <code>qwen4-max</code> | <code>0.671515</code> | 1 / 0.618182 | 13 / 0.751515 |

> 전체 15개 모델 상세 비교 및 방법론은 [자동 평가 모델 선정 보고서](docs/llm-judge-selection.md)와 [전체 평가 결과 아카이브](judge-results/)에서 확인할 수 있습니다.

### 2. 기존 GraphPilot 한계 규명 절제 실험 (`interactive-graph-eval-100`, 100문항)

| 실험 조건 | 평균 점수 | 비교 승 / 무 / 패 | 핵심 시사점 |
| --- | ---: | :---: | --- |
| <b>클릭 전후 원시 HTML 맥락 (기준)</b> | <b>4.72</b> | vs 기존 GraphPilot: 18 / 75 / 7 | 객관적 전후 맥락만으로 기존 그래프(4.53) 크게 상회 |
| + 화면·요소 기능 요약 추가 | 4.73 | vs 원시 맥락: 6 / 89 / 5 | 70건 완전 동일 (<code>+0.01</code>, 추가 이득 미미) |
| + 요소 기능 요약만 추가 | 4.68 | vs 원시 맥락: 5 / 89 / 6 | LLM 요약 단독 주입 시 <code>-0.04</code> 하락 |
| + 화면 기능 요약만 추가 | 4.62 | vs 원시 맥락: 4 / 86 / 10 | LLM 요약 단독 주입 시 <code>-0.10</code> 하락 |
| 기존 GraphPilot − 주변 HTML | 4.61 | vs 기존 GraphPilot: 9 / 86 / 5 | 최종 호출 <code>2,392.31</code> tok (기존 <code>2,529.80</code> tok) |
| 기존 GraphPilot − 조작·변화 | 4.51 | vs 기존 GraphPilot: 8 / 81 / 11 | 클릭 후 관찰 제거 시 성능 하락 |

> 상세 사례 및 검증 해시는 [100문항 절제 실험 상세 보고서](docs/2026-12-06-interactive-graph-eval-100/README.md)에 정리되어 있습니다.

### 3. 200문항 종합 대조 실험 리더보드

동일 200문항(평가셋 A <code>interactive-graph-eval-100</code> 100문항 + 홀드아웃 검증셋 B <code>interactive-graph-ui-100-20261203</code> 100문항), 번역 모델 <code>gpt-6.2-sol (low)</code>, 블라인드 Judge <code>qwen3.8-flash</code> 기준 결과입니다.

| 비교 방식 | 평가셋 A (100) | 검증셋 B (100) | <b>통합 200 평균</b> | 점수 분포 (<code>5 / 4 / 3 / 2</code>) | 문항당 평균 토큰 |
| --- | ---: | ---: | ---: | :---: | ---: |
| <b>제안 경량 UI 그래프</b> | <b>4.77</b> | <b>4.65</b> | <b>4.710</b> | <b><code>150 / 44 / 4 / 2</code></b> | <b><code>1,187.95</code></b> |
| 클릭 전후 원시 HTML 맥락 | 4.72 | <b>4.65</b> | 4.685 | <code>151 / 38 / 8 / 3</code> | <code>7,982.07</code> |
| 제안 그래프 + 간선별 조건부 지시문 | 4.68 | 4.64 | 4.660 | <code>144 / 48 / 4 / 4</code> | <code>1,289.42</code> |
| DOM 구조 보존 그래프 (대안 그래프) | 4.65 | 4.64 | 4.645 | <code>147 / 39 / 10 / 4</code> | <code>5,091.11</code> |
| 원시 HTML + 제안 그래프 병행 | 4.62 | 4.58 | 4.600 | <code>139 / 47 / 9 / 5</code> | <code>8,317.98</code> |
| 기존 그래프 에이전트 (GraphPilot) | 4.53 | 4.58 | 4.555 | <code>142 / 37 / 11 / 10</code> | <code>108,266.04</code> |
| 정적 주변 HTML 문맥 (Joe & Shin, 2026 / HTML QA) | 4.39 | 4.40 | 4.395 | <code>123 / 52 / 6 / 19</code> | <code>271.99</code> |
| 원문 단독 번역 | 4.37 | 4.27 | 4.320 | <code>112 / 64 / 0 / 24</code> | <code>69.14</code> |

#### 대표 개선 사례 (실제 스냅샷 기준 Worst vs Best 비교)

> 아래 이미지는 200문항 실험에서 실제 수집한 클릭 전·후 스냅샷과 블라인드 평가(<code>qwen3.8-flash</code>) 결과를 그대로 비교한 사례입니다.

![사례 1: mathoverflow.net 푸터 Press 번역 비교 (Worst vs Best)](docs/assets/case-press-comparison.png)

![사례 2: nps.gov 메인 카드 Natural Highs 번역 비교 (Worst vs Best)](docs/assets/case-natural-highs-comparison.png)

- <b>문장 내 인라인 링크 자동 판별 사례 (<code>debian.org</code> 본문의 <code>"available"</code>)</b>: 원문 단독 <code>사용 가능</code>(4점) → 문장 내 인라인 링크 자동 탐지 + 포함 문장(<code>"Web site source code is available."</code>) + 도착지 GitLab 저장소 결합으로 <b>제안 경량 UI 그래프 <code>공개되어 있습니다</code>(5점, <code>971</code> tok)</b> 달성 (전체 인라인 링크 19건 중 17건 5점 만점 · 2점 0건).

---

## 저장소 구조

```text
soran-ui-translation/
├── evaluation/                          # 핵심 평가 파이프라인, 제안 경량 그래프, 절제 실험 & 결과
│   ├── eval_200_pure_context.py         # 제안 결정론적 경량 UI 그래프 + 200문항 평가 스크립트
│   ├── eval_200_preserved_and_compact.py# DOM 보존 그래프 및 간선별 조건부 분기 200문항 대조
│   ├── context_plus_structural_graph.py # 클릭 전·후 UI 계층 및 전이 간선 추출 핵심 모듈
│   ├── context_control.py               # 클릭 전후 원시 HTML 맥락 기준선 실험
│   ├── context_plus_functions.py        # 화면·요소 요약 추가 절제 실험
│   ├── context_split_functions.py       # 화면/요소 요약 분리 절제 실험
│   ├── graph_without_html.py            # GraphPilot 주변 HTML 제거 절제 실험
│   ├── graph_without_observations.py    # GraphPilot 조작·변화 제거 절제 실험
│   ├── pipeline.py                      # 200문항 라이브 수집·배치 번역·블라인드 채점 파이프라인
│   ├── dom_context.py                   # 객관적 클릭 전후 DOM 근거 및 블라인드 채점 프롬프트 빌더
│   ├── datasets/                        # 200문항 타깃 명세 (eval-100, ui-100 targets.jsonl)
│   └── results/                         # 검증된 200문항·100문항 대조 및 절제 실험 CSV/JSON 결과
├── graph_agent/                         # 기존 GraphPilot 탐색·그래프 구축 기준선 및 단위 테스트
├── experiments/                         # 자동 평가 LLM(Judge) 선정 스크립트 및 벤치마크
├── judge-results/                       # 15개 후보 Judge 모델 MAE 평가 결과 아카이브
├── docs/                                # Judge 선정 보고서, 100문항 절제 문서, README 시각 자료
├── demos/soran/                         # SORAN UI 번역 정적 시연 데모 (오프라인 HTML 포함)
└── contextless-web-translation/         # 선행연구(Joe & Shin, 2026 / HTML QA) 기준선 서브모듈
```

---

## 설치 및 재현 방법

### 1. 저장소 클론 및 의존성 설치

```bash
git clone --recurse-submodules https://github.com/TeamSORAN/soran-ui-translation.git
cd soran-ui-translation
python -m pip install -r evaluation/requirements.txt
```

### 2. API 호출 없는 오프라인 무결성·단위 테스트

```bash
# 200문항 타깃 및 파이프라인 구성 확인
python -m evaluation.pipeline plan

# GraphPilot 핵심 모듈 오프라인 단위 테스트 (브라우저 불필요)
python -m unittest graph_agent/tests/test_graph.py graph_agent/tests/test_translation_html.py
```

> 브라우저 기반 테스트(`test_browser.py`, `test_batch.py`)까지 포함한 전체 `graph_agent/tests`는 아래 3단계에서 Chromium을 설치한 뒤 `python -m unittest discover -s graph_agent/tests`로 실행할 수 있습니다.

### 3. 라이브 수집·평가 실행 (선택)

1. [<code>.env.example</code>](.env.example)을 <code>.env</code>로 복사한 뒤 <code>OPENAI_API_KEY</code>와 <code>BAZE_API_KEY</code>를 입력합니다.
2. Chromium을 설치하고(<code>python -m playwright install chromium</code>) 평가 파이프라인을 실행합니다. 자세한 단계별 명령은 [평가 파이프라인 실행 가이드](evaluation/README.md)를 참고하세요.

### 4. 정적 UI 번역 시연 데모

[정적 시연 데모 안내](demos/soran/README.md)를 참고하여 [오프라인 데모 페이지](demos/soran/dist/offline.html)를 브라우저로 열거나 로컬 HTTP 서버로 시연 화면을 바로 확인할 수 있습니다.

---

## 참고 문헌

- Byunggill Joe, Saim Shin (2026). <i>Overcoming contextless web markup text translation: A parallel and selective Q&A-driven LLM approach</i>. Expert Systems With Applications, 331, 133227. <a href="https://doi.org/10.1016/j.eswa.2026.133227">DOI: 10.1016/j.eswa.2026.133227</a> · <a href="https://github.com/byunggilljoe/contextless-web-translation">공식 저장소</a>
- Mingxian Yu, Siqi Luo, Xu Chen (2026). <i>GraphPilot: GUI Task Automation with One-Step LLM Reasoning Powered by Knowledge Graph</i>. arXiv preprint arXiv:2601.17418. <a href="https://arxiv.org/abs/2601.17418">arXiv:2601.17418</a>

---

## 팀 구성 (Team SORAN)

| 역할 | 이름 | 소속 | 이메일 | GitHub |
| :---: | :---: | --- | --- | --- |
| 팀장 | 김연길 | 경희대학교 소프트웨어융합학과 | `mcladinz@khu.ac.kr` | [@ladinzgit](https://github.com/ladinzgit) |
| 팀원 | 황성훈 | 경희대학교 소프트웨어융합학과 | `hwang5672@naver.com` | [@HwangSunghoon](https://github.com/HwangSunghoon) |
