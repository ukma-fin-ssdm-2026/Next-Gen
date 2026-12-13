// На широких екранах (2K і більше) верстка виглядала б «розтягнутою», а дрібною.
// Вище за BASE_WIDTH збільшуємо масштаб, але повільніше за ширину екрана:
// на моніторі піксель фізично більший, ніж на ноутбуці, тож «повний» масштаб виглядає надто крупно.
const BASE_WIDTH = 1728; // MacBook Pro 16: тут масштаб = 1, вигляд не змінюється
const GROWTH = 0.4; // яка частка «зайвої» ширини йде в масштаб, а не в розтягування
const MAX_ZOOM = 2;

function apply(): void {
  const root = document.documentElement;
  const width = window.innerWidth;
  const effective = BASE_WIDTH + Math.max(0, width - BASE_WIDTH) * GROWTH; // ширина верстки в CSS-пікселях
  const zoom = width > BASE_WIDTH ? Math.min(width / effective, MAX_ZOOM) : 1;

  if (zoom === 1) {
    root.style.removeProperty("zoom");
    root.removeAttribute("data-zoomed");
    return;
  }

  root.style.setProperty("zoom", String(zoom));
  root.setAttribute("data-zoomed", "");

  // Запобіжник: якщо браузер порахував vw інакше і з'явилась горизонтальна прокрутка,
  // скасовуємо масштаб (далі працює CSS-колонка для широких екранів).
  if (root.scrollWidth > width + 2) {
    root.style.removeProperty("zoom");
    root.removeAttribute("data-zoomed");
  }
}

export function fitWideScreen(): void {
  apply();
  let frame = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(apply);
  });
}
