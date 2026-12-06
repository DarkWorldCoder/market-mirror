// Option (Alt) + 1..4 switches the chat mode on the Results tab only.
// Matches on the physical key (e.code), because on macOS Option+1 types '¡' as e.key.
const DIGIT_CODES = ['Digit1', 'Digit2', 'Digit3', 'Digit4']

export function modeIndexFromShortcut(event, activeTab) {
  if (!event || !event.altKey || event.ctrlKey || event.metaKey) return -1
  if (activeTab !== 'results') return -1
  return DIGIT_CODES.indexOf(event.code)
}
