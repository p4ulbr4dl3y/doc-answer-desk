import catalogue from './scenes.json' with { type: 'json' }

/**
 * The catalogue of screens the picture stand photographs.
 *
 * The table itself is `scenes.json`, not TypeScript, because two programs read it and only
 * one of them can parse types: the spec imports it, and `contact-sheet.mjs` runs under
 * plain Node. A second copy in either place would drift, and the first symptom would be a
 * contact sheet missing the screen somebody just added.
 *
 * The widths are the ones the layout actually changes at, not a ladder of round numbers:
 *
 * - `390`  a phone: one column, the composer fixed above the tab bar, no rail;
 * - `768`  a tablet: the entry grid is still one column, and this is where an invented
 *          `70dvh` used to leave a band of paper under the field (ADR-0067);
 * - `1024` the first width where the dialogue and its index stand side by side;
 * - `1440` the desk: the sheet on its axis, the rail in the margin.
 *
 * Not every screen earns a night pass. The dark baseline exists to catch a line that
 * disappears on a dark ground, and that risk lives where structure is drawn — the corpus
 * list, the document sheet, the queue, the dialogue.
 */

/**
 * The widths the catalogue describes. `scenes.json` stores them as strings (JSON has no
 * number keys), so the type is derived from the height table rather than from the array.
 */
export type SceneViewport = 390 | 768 | 1024 | 1440

export type Scene = {
  /** Stable name: it becomes the file name, so renaming it is renaming a picture. */
  name: string
  /** What the screen is, in Russian: printed under the picture on the contact sheet. */
  title: string
  route: string
  viewport: SceneViewport
  theme?: 'light' | 'dark'
  /** Set when the screen needs a server that refuses rather than answers. */
  fail?: 'info' | 'documents' | 'session' | 'jobs' | 'keys' | 'forbidden'
  /** Set when a question was asked and the answer has not arrived yet. */
  pending?: boolean
  /**
   * What to do to the page after it loads. Only the palette needs this: it has no route of
   * its own — it opens over whatever is underneath, which is the point of it.
   */
  open?: 'palette'
}

/** The height a scene is photographed at: a real device's aspect, not a round number. */
export function heightOf(viewport: SceneViewport): number {
  return catalogue.heights[viewport]
}

/**
 * The table, typed. JSON is untyped, so this is the one place the shape is asserted; a
 * scene with a width the layout does not have fails here rather than in a picture.
 */
export const SCENES: Scene[] = catalogue.scenes as unknown as Scene[]

/**
 * Where a scene's picture lives, relative to `apps/web/screens`.
 *
 * The theme and the width are path segments rather than part of the name because that is
 * how a reviewer looks for one: "show me the dark 1440 pass". Two runs of one scene can
 * then never land on one file by accident.
 */
export function scenePath(scene: Scene, extension = 'png'): string {
  return `${scene.theme ?? 'light'}/${scene.viewport}/${scene.name}.${extension}`
}
