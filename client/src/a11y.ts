/** Keyboard activation for ``onPointerDown``-only buttons, which get no native
 *  Enter / Space ``click``. ``preventDefault`` stops Space scrolling the page. */
export function onActivate<E extends { key: string; preventDefault: () => void }>(
  action: () => void,
): (e: E) => void {
  return (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    action();
  };
}

/** True when a keystroke belongs to the focused element, not a global shortcut. */
export function isTypingTarget(el: HTMLElement): boolean {
  if (el instanceof HTMLInputElement) {
    return !el.readOnly && el.type !== "checkbox" && el.type !== "radio" && el.type !== "button";
  }
  if (el instanceof HTMLTextAreaElement) return true;
  if (el.isContentEditable) return true;
  return false;
}