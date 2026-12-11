const bookingState = { selectedDate: null, activeSpaceId: null };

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
