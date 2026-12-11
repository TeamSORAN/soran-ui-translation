function renderSpaceCard(space, labels) {
  const card = document.createElement('article');
  const info = document.createElement('p');
  info.textContent = `${space.name} · ${space.capacity} people · ${space.pricePerHour} / hour`;
  const button = document.createElement('button');
  button.textContent = labels['room.availability'];
  button.addEventListener('click', () => openAvailability(space.id));
  card.append(info, button);
  return card;
}
