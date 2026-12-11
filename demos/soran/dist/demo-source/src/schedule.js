const demoSchedule = [
  { spaceId: 'workshop', date: '2026-11-16', time: '10:00', available: true },
  { spaceId: 'workshop', date: '2026-11-16', time: '11:00', available: false },
  { spaceId: 'workshop', date: '2026-11-16', time: '14:00', available: true }
];

function getAvailableSlots(spaceId, date) {
  return demoSchedule.filter(slot =>
    slot.spaceId === spaceId && slot.date === date && slot.available
  );
}
