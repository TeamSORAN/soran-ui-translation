"""Illustrative source and an authored experience graph for the Gather service demo."""
import json

def build_graph_fixture(output):
    sources = {
      'src/space-card.js': '''function renderSpaceCard(space, labels) {
  const card = document.createElement('article');
  const info = document.createElement('p');
  info.textContent = `${space.name} · ${space.capacity} people · ${space.pricePerHour} / hour`;
  const button = document.createElement('button');
  button.textContent = labels['room.availability'];
  button.addEventListener('click', () => openAvailability(space.id));
  card.append(info, button);
  return card;
}
''',
      'src/availability.js': '''const bookingState = { selectedDate: null, activeSpaceId: null };

function openAvailability(spaceId) {
  bookingState.activeSpaceId = spaceId;
  if (!bookingState.selectedDate) {
    showDatePicker((date) => {
      bookingState.selectedDate = date;
      openAvailability(spaceId);
    });
    return;
  }
  const slots = getAvailableSlots(spaceId, bookingState.selectedDate);
  renderAvailableSlots(spaceId, slots);
}
''',
      'src/schedule.js': '''const demoSchedule = [
  { spaceId: 'workshop', date: '2026-11-16', time: '10:00', available: true },
  { spaceId: 'workshop', date: '2026-11-16', time: '11:00', available: false },
  { spaceId: 'workshop', date: '2026-11-16', time: '14:00', available: true }
];

function getAvailableSlots(spaceId, date) {
  return demoSchedule.filter(slot =>
    slot.spaceId === spaceId && slot.date === date && slot.available
  );
}
''',
      'src/availability-view.js': '''function showDatePicker(onSelect) {
  const panel = document.querySelector('#availability-panel');
  const input = document.createElement('input');
  input.type = 'date';
  input.setAttribute('aria-label', 'Choose a date');
  input.addEventListener('change', () => onSelect(input.value));
  panel.replaceChildren(input);
  panel.hidden = false;
}

function renderAvailableSlots(spaceId, slots) {
  const panel = document.querySelector('#availability-panel');
  const title = document.createElement('h2');
  title.textContent = `Available times · ${spaceId}`;
  const times = slots.map(slot => {
    const item = document.createElement('p');
    item.textContent = slot.time;
    return item;
  });
  panel.replaceChildren(title, ...times);
  panel.hidden = false;
}
''',
      'locales/en.json': json.dumps({'room.availability':'Check availability','availability.date':'Choose a date','availability.times':'Available times'},indent=2)+'\n'
    }
    def evidence(eid, path, start, end, title, meaning):
        lines=sources[path].splitlines()
        assert 1 <= start <= end <= len(lines)
        return {'id':eid,'file':path,'start':start,'end':end,'title':title,'meaning':meaning,'code':'\n'.join(lines[start-1:end])}
    proofs=[
      evidence('E1','src/space-card.js',3,8,'버튼 클릭과 함수 연결','공간의 요금·인원 안내 옆에 있는 번역 키 room.availability가 클릭 시 현재 공간 ID로 openAvailability를 호출합니다.'),
      evidence('E2','src/availability.js',3,10,'날짜 상태에 따른 분기','선택 날짜가 없으면 날짜 선택기를 열고, 날짜가 정해지면 같은 공간 ID로 함수를 다시 호출합니다.'),
      evidence('E3','src/availability.js',12,13,'조회 결과를 화면에 표시','선택한 공간과 날짜로 예약 가능한 시간 목록을 가져온 뒤 그 결과를 표시합니다.'),
      evidence('E4','src/schedule.js',7,11,'예약 가능한 시간만 조회','공간 ID, 날짜, 예약 가능 여부를 모두 만족하는 시간만 반환합니다.'),
      evidence('E5','src/availability-view.js',11,21,'사용자가 확인하는 결과','조회된 시간 목록을 availability-panel에 넣고 패널을 표시합니다.')
    ]
    nodes=[
      {'id':'screen','kind':'화면','label':'공간 카드 탐색','detail':'요금 · 이용 인원 · 공간 정보','x':18,'y':26,'evidence':['E1']},
      {'id':'action','kind':'사용자 행동','label':'Check availability','detail':'선택한 공간의 버튼 클릭','x':262,'y':26,'evidence':['E1']},
      {'id':'handler','kind':'연결 함수','label':'openAvailability()','detail':'현재 공간 ID 전달','x':506,'y':26,'evidence':['E1','E2','E3']},
      {'id':'result','kind':'사용자 경험','label':'예약 가능한 시간 확인','detail':'시간 목록이 패널에 표시됨','x':18,'y':194,'evidence':['E3','E5']},
      {'id':'query','kind':'조회 함수','label':'getAvailableSlots()','detail':'공간 · 날짜 · 가용 여부로 조회','x':262,'y':194,'evidence':['E3','E4']},
      {'id':'date','kind':'상태 · 조건','label':'날짜가 선택되어 있나요?','detail':'bookingState.selectedDate','x':506,'y':194,'evidence':['E2']},
      {'id':'picker','kind':'화면 · 후속 행동','label':'날짜 선택 패널','detail':'날짜 선택 후 같은 함수 재호출','x':506,'y':353,'evidence':['E2']}
    ]
    edges=[
      {'from':'screen','to':'action','label':'표시 · 클릭','evidence':['E1'],'path':'M 222 68 H 262','tx':242,'ty':54,'used':True},
      {'from':'action','to':'handler','label':'E1 · 호출','evidence':['E1'],'path':'M 466 68 H 506','tx':486,'ty':54,'used':True},
      {'from':'handler','to':'date','label':'E2 · 날짜 확인','evidence':['E2'],'path':'M 608 110 V 194','tx':648,'ty':156,'used':True},
      {'from':'date','to':'query','label':'선택됨','evidence':['E2','E3'],'path':'M 506 236 H 466','tx':486,'ty':220,'used':True},
      {'from':'query','to':'result','label':'E3 · 표시','evidence':['E3','E5'],'path':'M 262 236 H 222','tx':242,'ty':220,'used':True},
      {'from':'date','to':'picker','label':'미선택','evidence':['E2'],'path':'M 608 278 V 353','tx':636,'ty':320,'used':False},
      {'from':'picker','to':'handler','label':'날짜 선택 후 재호출','evidence':['E2'],'path':'M 710 395 H 740 V 68 H 710','tx':714,'ty':325,'used':False}
    ]
    graph={'demo':True,'title':'Gather 사용자 경험 그래프','goal':'원하는 공간에서 예약 가능한 시간을 확인한다','scope':'가상 Gather의 시연용 코드 5개. 자동 코드 분석 및 실제 사용자 로그 기반 그래프가 아닌 고정 예시입니다.','sources':[{'file':p,'line_count':len(c.splitlines()),'content':c} for p,c in sources.items()],'nodes':nodes,'edges':edges,'evidence':proofs,'translation':{'key':'room.availability','source':'Check availability','contextual':'예약 가능한 시간 확인하기','final':'예약 가능 시간','evidence':['E1','E2','E3','E4','E5'],'function':'openAvailability(spaceId)','meaning':'선택한 공간과 날짜에 대해 예약 가능한 시간 목록을 확인한다'}}
    for p,c in sources.items():
      dest=output/'demo-source'/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(c, encoding='utf-8')
    (output/'experience-graph.json').write_text(json.dumps(graph,ensure_ascii=False,indent=2)+'\n', encoding='utf-8')
    return graph
