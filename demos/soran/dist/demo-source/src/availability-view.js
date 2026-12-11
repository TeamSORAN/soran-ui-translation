function showDatePicker(onSelect) {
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
