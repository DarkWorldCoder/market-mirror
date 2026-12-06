// Whether the browser can put an element full screen. iPhone Safari reports document.fullscreenEnabled as false
// for a plain div, so the map hides its Full screen button there instead of offering a control that does nothing.
export function canGoFullscreen(doc) {
  return !!doc && doc.fullscreenEnabled !== false
}
