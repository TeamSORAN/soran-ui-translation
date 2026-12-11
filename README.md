# SORAN — 결정론적 경량 구조화 UI 그래프 기반 웹 UI 번역

경희대학교 2026-2 데이터분석캡스톤디자인 **Team SORAN(소란)**의 웹 UI 번역 연구·평가·시연 통합 저장소입니다.

웹 UI의 버튼·메뉴·링크는 대부분 1–2단어로 짧아 원문만으로는 다의성 해소가 어렵습니다(예: `Press` → `누르기` vs `뉴스룸`). 본 연구는 기존 LLM 에이전트 기반 그래프(GraphPilot)의 한계—높은 탐색 비용(문항당 약 10.8만 토큰)과 LLM 요약에 의한 해석 편향—를 절제 실험으로 규명하고, **LLM 호출 없이 100% 결정론적 DOM 파싱으로 클릭 전·후 핵심 사실만 압축하는 경량 구조화 UI 그래프**를 제안·검증했습니다.

---

## 핵심 요약

- **자동 평가 LLM 선정**: 사람 평가(30문항 · 11명 · 1,012건 응답) 대비 MAE가 가장 낮은 `qwen3.8-flash`(**`0.632727`**, 15개 후보 모델 중 1위)를 블라인드 평가 모델로 선정했습니다.
- **기존 그래프 방식의 한계 규명**: 200문항 기준 기존 그래프 에이전트(GraphPilot)는 `4.555`점(`108,266.04` tok/건)에 머물러, 클릭 전후 원시 HTML·DOM 맥락만 그대로 제공한 기준선(`4.685`점, `7,982.07` tok/건)보다 오히려 성능이 낮았습니다.
- **제안 경량 UI 그래프 성과 (200문항 통합)**:
  - 전체 평균 **`4.710 / 5.0` (10개 대조 방식 중 1위)**, 홀드아웃 검증셋(100문항) 치명적 오역(2점) **0건**
  - 문항당 평균 **`1,187.95` 토큰**으로 기존 GraphPilot 대비 **약 91배**, 클릭 전후 원시 HTML 맥락 대비 **약 6.7배** 절감
  - 문장 내 인라인 링크 자동 판별 19건 중 **17건 만점(5점)**, **2점 0건**

---

## 제안 아키텍처: 결정론적 경량 구조화 UI 그래프

별도의 LLM 요약이나 탐색 에이전트 없이, 클릭 전·후 DOM 스냅샷에서 규칙 기반 파서(`evaluation/eval_200_pure_context.py`)가 아래 3요소 JSON을 결정론적으로 생성하고 기본 1줄 번역 지시문과 함께 전달합니다.

```mermaid
flowchart LR
  Pre["클릭 전 UI 구조 노드\n(화면 위계 · 배치 유형 · 병렬 형제 라벨 · ±256자 HTML)"]
  Edge["상호작용 전이 간선\n(전이 유형 5종 · 원문-도착지 관계 4종 · DOM 변화)"]
  Post["클릭 후 화면 구조 노드\n(도착 제목 · h1/h2 목차 · 활성 컨트롤 · 핵심 스니펫)"]
  Pre --> Edge --> Post
```

1. **클릭 전 UI 구조 노드**: URL·제목, **배치 유형 자동 판별**(단독 UI 컨트롤 181건 vs 문장 내 인라인 링크 19건 + 포함 문장 추출), 요소 역할·속성(`href`, `aria-label` 등), 조상 랜드마크·상위 제목, 병렬 형제 라벨(`[TARGET]` 표기), ±256자 국소 HTML 조각
2. **상호작용 전이 간선**: URL·DOM 차분 비교로 **5가지 전이 유형** 자동 분류(`페이지 이동` 165건 · `페이지 내 UI 상태 변화` 18건 · `필터·앵커 변경` 11건 · `변화 없음` 4건 · `보안 검증 차단` 2건 — 봇 차단 화면 감지 시 도착 노드 자동 격리) 및 원문–도착지 제목 관계 4종
3. **클릭 후 화면 구조 노드**: 도착 페이지 제목, `h1` 대제목(최대 2개), `h2`/`h3` 섹션 목차(최대 10개), 활성 상태 컨트롤, 본문 주요 컨트롤 샘플(최대 12개), 본문 핵심 도입 문장(최대 5개)

---

## 주요 실험 결과

### 1. 자동 평가 모델(LLM Judge) 선정 (상위 5개 모델 / 전체 15개)

| 순위 | 모델 ID | 전체 MAE | 클릭 전후 DOM (순위 / MAE) | 클릭 전 HTML (순위 / MAE) |
| --- | --- | ---: | :---: | :---: |
| **1** | **`qwen3.8-flash`** | **`0.632727`** | **2 / 0.622222** | **2 / 0.648485** |
| 2 | `deepseek-v4.1-flash` | `0.652121` | 3 / 0.641414 | 4 / 0.668182 |
| 3 | `k-exaone_v2.5` | `0.665455` | 5 / 0.667677 | 3 / 0.662121 |
| 4 | `gpt-6-luna` | `0.666061` | 12 / 0.707071 | 1 / 0.604545 |
| 5 | `qwen4-max` | `0.671515` | 1 / 0.618182 | 13 / 0.751515 |

> 전체 15개 모델 상세 비교 및 방법론은 [`docs/llm-judge-selection.md`](docs/llm-judge-selection.md)와 [`judge-results/`](judge-results/)에서 확인할 수 있습니다.

### 2. 기존 GraphPilot 한계 규명 절제 실험 (`interactive-graph-eval-100`, 100문항)

| 실험 조건 | 평균 점수 | 비교 승 / 무 / 패 | 핵심 시사점 |
| --- | ---: | :---: | --- |
| **클릭 전후 원시 HTML 맥락 (기준)** | **4.72** | vs 기존 GraphPilot: 18 / 75 / 7 | 객관적 전후 맥락만으로 기존 그래프(4.53) 크게 상회 |
| + 화면·요소 기능 요약 추가 | 4.73 | vs 원시 맥락: 6 / 89 / 5 | 70건 완전 동일 (`+0.01`, 추가 이득 미미) |
| + 요소 기능 요약만 추가 | 4.68 | vs 원시 맥락: 5 / 89 / 6 | LLM 요약 단독 주입 시 `-0.04` 하락 |
| + 화면 기능 요약만 추가 | 4.62 | vs 원시 맥락: 4 / 86 / 10 | LLM 요약 단독 주입 시 `-0.10` 하락 |
| 기존 GraphPilot − 주변 HTML | 4.61 | vs 기존 GraphPilot: 9 / 86 / 5 | 최종 호출 `2,392.31` tok (기존 `2,529.80` tok) |
| 기존 GraphPilot − 조작·변화 | 4.51 | vs 기존 GraphPilot: 8 / 81 / 11 | 클릭 후 관찰 제거 시 성능 하락 |

> 상세 사례 및 검증 해시는 [`docs/2026-12-06-interactive-graph-eval-100/README.md`](docs/2026-12-06-interactive-graph-eval-100/README.md)에 정리되어 있습니다.

### 3. 200문항 종합 대조 실험 리더보드

동일 200문항(평가셋 A `interactive-graph-eval-100` 100문항 + 홀드아웃 검증셋 B `interactive-graph-ui-100-20261203` 100문항), 번역 모델 `gpt-6.2-sol (low)`, 블라인드 Judge `qwen3.8-flash` 기준 결과입니다.

| 비교 방식 (Method) | 평가셋 A (100) | 검증셋 B (100) | **통합 200 평균** | 점수 분포 (`5 / 4 / 3 / 2`) | 문항당 평균 토큰 |
| --- | ---: | ---: | ---: | :---: | ---: |
| **제안 경량 UI 그래프 (`compact_clean_graph`)** | **4.77** | **4.65** | **4.710** | **`150 / 44 / 4 / 2`** | **`1,187.95`** |
| 클릭 전후 원시 HTML 맥락 (`judge_context_only`) | 4.72 | **4.65** | 4.685 | `151 / 38 / 8 / 3` | `7,982.07` |
| 규칙 강화 프롬프트 + 정제 그래프 (`hierarchy_v3_clean_graph`) | **4.77** | 4.60 | 4.685 | `146 / 46 / 7 / 1` | `8,812.57` |
| 규칙 강화 프롬프트 + 기본 그래프 (`hierarchy_v2`) | **4.77** | 4.56 | 4.665 | `147 / 43 / 6 / 4` | `8,646.33` |
| 제안 그래프 + 간선별 조건부 지시문 (`compact_graph_edge_conditioned`) | 4.68 | 4.64 | 4.660 | `144 / 48 / 4 / 4` | `1,289.42` |
| DOM 구조 보존 그래프 (`preserved_dom_graph`) | 4.65 | 4.64 | 4.645 | `147 / 39 / 10 / 4` | `5,091.11` |
| 원시 HTML + 제안 그래프 병행 (`prepended_clean_graph`) | 4.62 | 4.58 | 4.600 | `139 / 47 / 9 / 5` | `8,317.98` |
| 기존 그래프 에이전트 (`graph_agent`, GraphPilot) | 4.53 | 4.58 | 4.555 | `142 / 37 / 11 / 10` | `108,266.04` |
| 주변 HTML 문맥 (`html_qa`) | 4.39 | 4.40 | 4.395 | `123 / 52 / 6 / 19` | `271.99` |
| 원문 단독 번역 (`source_only`) | 4.37 | 4.27 | 4.320 | `112 / 64 / 0 / 24` | `69.14` |

#### 대표 개선 사례 (실제 스냅샷 기준 Worst vs Best 비교)

> 아래 이미지는 200문항 실험에서 실제 수집한 클릭 전·후 스냅샷(`before.png` / `after.png`)과 블라인드 평가(`qwen3.8-flash`) 결과를 그대로 비교한 사례입니다.

![사례 1 — mathoverflow.net 푸터 Press 번역 비교 (Worst vs Best)](docs/assets/case-press-comparison.png)

![사례 2 — nps.gov 메인 카드 Natural Highs 번역 비교 (Worst vs Best)](docs/assets/case-natural-highs-comparison.png)

- **문장 내 인라인 링크 자동 판별 사례 (`debian.org` 본문의 `"available"`)**: 원문 단독 `사용 가능`(4점) → 문장 내 인라인 링크 자동 탐지 + 포함 문장(`"Web site source code is available."`) + 도착지 GitLab 저장소 결합으로 **제안 경량 UI 그래프 `공개되어 있습니다`(5점, `971` tok)** 달성 (전체 인라인 링크 19건 중 17건 5점 만점 · 2점 0건).

---

## 저장소 구조

```text
soran-ui-translation/
├── evaluation/                          # 핵심 평가 파이프라인, 제안 경량 그래프, 절제 실험 & 결과
│   ├── eval_200_pure_context.py         # 제안 결정론적 경량 UI 그래프 + 200문항 평가 스크립트
│   ├── eval_200_preserved_and_compact.py# DOM 보존 그래프 및 간선별 조건부 분기 200문항 대조
│   ├── eval_ui_100_comparison.py        # 홀드아웃 100문항 규칙 강화 프롬프트(v2/v3) 비교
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
├── docs/                                # Judge 선정 보고서 및 100문항 절제 실험 상세 문서
├── demos/soran/                         # SORAN UI 번역 정적 시연 데모 (오프라인 HTML 포함)
└── contextless-web-translation/         # 선행연구(HTML QA) 기준선 서브모듈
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

# GraphPilot 핵심 모듈 단위 테스트
python -m unittest discover -s graph_agent/tests
```

### 3. 라이브 수집·평가 실행 (선택)

1. `.env.example`을 `.env`로 복사한 뒤 `OPENAI_API_KEY`와 `BAZE_API_KEY`를 입력합니다.
2. Chromium을 설치하고(`python -m playwright install chromium`) 평가 파이프라인을 실행합니다. 자세한 단계별 명령은 [`evaluation/README.md`](evaluation/README.md)를 참고하세요.

### 4. 정적 UI 번역 시연 데모

[`demos/soran/`](demos/soran/README.md)의 `dist/offline.html`을 브라우저로 열거나 로컬 HTTP 서버로 시연 화면을 바로 확인할 수 있습니다.
