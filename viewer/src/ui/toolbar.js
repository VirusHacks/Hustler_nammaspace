// Top-right toolbar: one icon button per tool, each with an accessible name and its keyboard shortcut.

export const ICONS = {
  tour: '<path d="M8 5.5v13l10.5-6.5z"/>',
  outline: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  plan: '<rect x="4" y="4" width="16" height="16" rx="1"/><path d="M4 12h7v8M11 4v5h9"/>',
  compare: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 3v18"/>',
  minimap: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
  share: '<path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1"/><path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"/>',
  game: '<circle cx="12" cy="12" r="7"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>',
  fullscreen: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.7v.5M12 17h.01"/>',
  labels: '<path d="M4 5h11l5 7-5 7H4z"/><circle cx="9" cy="12" r="1.5"/>',
  rooms: '<path d="M4 4h9v7h7v9H4z"/><path d="M13 11H4"/>',
};

export function createToolbar(container, buttons) {
  const els = {};
  for (const b of buttons) {
    if (b.hidden) continue;
    const el = document.createElement("button");
    el.type = "button";
    el.className = "tool";
    el.setAttribute("aria-label", b.label);
    el.title = b.key ? `${b.label} (${b.key})` : b.label;
    el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[b.id]}</svg>`;
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      b.onClick();
    });
    container.appendChild(el);
    els[b.id] = el;
  }
  return {
    setActive(id, on) {
      els[id]?.classList.toggle("active", !!on);
      els[id]?.setAttribute("aria-pressed", on ? "true" : "false");
    },
  };
}
