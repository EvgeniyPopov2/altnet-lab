// Только три страницы демонстрационного журнала. В хранилище попадают коды разделов и доли, без адресов.
export const journalPages = ["alt://site/atlas", "alt://site/atlas/field.html", "alt://site/atlas/about.html"] as const;
const points = {
  start: "Начало страницы", summary: "Ночная смена", chart: "Полоса коротких волн",
  cover: "Тишина на коротких волнах", field: "Между станциями",
  intro: "У полуночи нет собственной частоты", cape: "Мыс, 00:18", editors: "Редакция",
} as const;
type Point = keyof typeof points;
export type ReadingFold = { page: number; point: Point; fraction: number };
export const foldKeyPrefix = "altnet.designReview.readingFold.v1.";

export function readFolds(): ReadingFold[] {
  try {
    const result: ReadingFold[] = [];
    for (let page = 0; page < journalPages.length; page++) {
      const raw = localStorage.getItem(foldKeyPrefix + page);
      if (!raw || raw.length > 32) continue;
      const [point, value, extra] = raw.split("/");
      if (!Object.hasOwn(points, point) || extra !== undefined || !/^\d{1,4}$/.test(value)) continue;
      const fraction = Number(value);
      if (fraction <= 1000) result.push({ page, point: point as Point, fraction });
    }
    return result;
  } catch { return []; }
}

export function writeFold(page: number, fold?: ReadingFold) {
  try {
    if (fold) localStorage.setItem(foldKeyPrefix + page, fold.point + "/" + fold.fraction);
    else localStorage.removeItem(foldKeyPrefix + page);
  } catch { /* В текущем окне отметки работают и без хранилища. */ }
}

function landmarks(pane: HTMLElement) {
  const top = pane.getBoundingClientRect().top;
  const anchors: { point: Point; y: number }[] = [{ point: "start", y: 0 }];
  for (const el of pane.querySelectorAll<HTMLElement>("[data-reading-point]")) {
    const point = el.dataset.readingPoint;
    if (point && Object.hasOwn(points, point))
      anchors.push({ point: point as Point, y: Math.max(0, el.getBoundingClientRect().top - top + pane.scrollTop) });
  }
  return anchors.sort((a, b) => a.y - b.y);
}

export function foldAt(page: number, pane: HTMLElement): ReadingFold {
  const anchors = landmarks(pane);
  const y = Math.max(0, pane.scrollTop);
  const next = anchors.findIndex(anchor => anchor.y > y);
  const index = next < 0 ? anchors.length - 1 : next - 1;
  const start = anchors[index];
  const end = anchors[index + 1]?.y ?? pane.scrollHeight;
  const fraction = Math.min(1000, Math.round((y - start.y) * 1000 / Math.max(1, end - start.y)));
  return { page, point: start.point, fraction };
}

export function unfoldAt(fold: ReadingFold, pane: HTMLElement) {
  const anchors = landmarks(pane);
  const index = Math.max(0, anchors.findIndex(anchor => anchor.point === fold.point));
  const start = anchors[index].y;
  const end = anchors[index + 1]?.y ?? pane.scrollHeight;
  return start + (end - start) * fold.fraction / 1000;
}

export function foldCaption(fold: ReadingFold) { return points[fold.point]; }
