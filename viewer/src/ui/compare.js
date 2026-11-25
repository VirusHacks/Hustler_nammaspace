// Photo-vs-twin: jump to a real capture pose and wipe between the photo and our render from the same camera.

// The render keeps the canvas aspect at the photo's vertical FOV, so the photo matches when it fills the height.
export function fitPhotoRect(canvasW, canvasH, aspect) {
  const width = canvasH * aspect;
  return { left: (canvasW - width) / 2, top: 0, width, height: canvasH };
}

export function createCompare(els, views, baseUrl, { onView, onExit }) {
  const { root, photo, divider, caption } = els;
  let index = -1;
  let split = 0.5; // fraction of the screen width showing the real photo (left side)
  let rect = null;

  function applySplit() {
    const x = split * innerWidth;
    divider.style.left = `${x}px`;
    const hidden = Math.max(0, rect.left + rect.width - x); // px of the photo's right side to clip away
    photo.style.clipPath = `inset(0 ${hidden}px 0 0)`;
  }
  function layout() {
    if (index < 0) return;
    rect = fitPhotoRect(innerWidth, innerHeight, views[index].aspect);
    Object.assign(photo.style, { left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px`, height: `${rect.height}px` });
    applySplit();
  }
  function show(i) {
    index = (i + views.length) % views.length;
    photo.src = baseUrl + views[index].image;
    caption.textContent = `◀ real photo · 3D twin ▶   view ${index + 1} / ${views.length}`;
    layout();
    onView(views[index]);
  }

  let dragging = false;
  const setSplit = (e) => {
    split = Math.min(1, Math.max(0, e.clientX / innerWidth));
    applySplit();
  };
  root.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    dragging = true;
    setSplit(e);
  });
  root.addEventListener("pointermove", (e) => dragging && setSplit(e));
  addEventListener("pointerup", () => (dragging = false));

  const api = {
    get active() {
      return index >= 0;
    },
    enter() {
      root.classList.remove("hidden");
      show(0);
    },
    exit() {
      root.classList.add("hidden");
      index = -1;
      onExit();
    },
    next: () => show(index + 1),
    prev: () => show(index - 1),
    relayout: layout,
  };
  root.querySelector(".next").addEventListener("click", api.next);
  root.querySelector(".prev").addEventListener("click", api.prev);
  root.querySelector(".done").addEventListener("click", api.exit);
  return api;
}
