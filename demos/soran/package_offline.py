from pathlib import Path
import base64, shutil
ROOT=Path(__file__).resolve().parent
D=ROOT/'dist'
h=(D/'index.html').read_text()
h=h.replace('<link rel="stylesheet" href="styles.css">','<style>'+(D/'styles.css').read_text()+'</style>')
h=h.replace('<script src="demo-data.js" defer></script>','').replace('<script src="app.js" defer></script>','')
h=h.replace('</body>','<script>'+(D/'demo-data.js').read_text()+'\n'+(D/'app.js').read_text()+'</script></body>')
h=h.replace('href="icon.svg"','href="data:image/svg+xml;base64,'+base64.b64encode((D/'icon.svg').read_bytes()).decode()+'"')
(D/'offline.html').write_text(h)
out=ROOT.parents[1]/'outputs'/'soran-service-demo';out.mkdir(exist_ok=True)
(out/'SORAN-시연.html').write_text(h)
for source,target in [('page-before.html','번역이전-Gather.html'),('page-after.html','번역이후-Gather.html'),('ko.json','ko.json'),('experience-graph.json','experience-graph.json')]:
 shutil.copyfile(D/source,out/target)
(out/'시연안내.txt').write_text('소란 MCP · Codex 스타일 채팅 시연\n\nSORAN-시연.html을 브라우저에서 열고, 입력된 요청을 전송하세요.\n설치, 서버, 로그인 없이 작동합니다.\n\n1. 내가 만든 이 웹은 영어로 이루어져 있어. 이걸 소란 MCP를 이용해서 한국어로 번역해줘.\n2. 전체 코드 읽기 → 사용 경험 그래프 생성·표시 → 그래프 근거로 함수 문맥 추출 → 번역 → 렌더링 검토 → 의미를 유지한 수정 → 완료\n3. 번역 이전 페이지 / 번역 이후 페이지 링크 클릭\n4. 그래프 노드를 눌러 관련 함수와 근거 코드 확인\n5. experience-graph.json / ko.json / translation-report.html 다운로드\n\n가상 공간 예약 서비스 Gather의 한 페이지를 영어/한국어로 보여줍니다. 페이지 안의 예약 기능은 정적 화면입니다. 실제 MCP 또는 모델 호출 없이 정해진 흐름을 재생합니다.\n\n완료 화면 먼저 보기를 누르면 바로 결과를 확인할 수 있습니다. 상단 초기화 버튼으로 다시 시작할 수 있습니다.\n\n온라인 비공개 시연 (ChatGPT 로그인 필요)\nhttps://soran-capstone-demo.hwang5672.chatgpt.site\n')
print('Offline HTML bundled:',len(h.encode()),'bytes')
