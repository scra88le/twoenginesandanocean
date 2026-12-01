import { cssGradient } from './colormaps';
import { formatReading, prettyUnits } from './format';
import { lowerFirst, maskLabel } from './info';
import type { LayerMeta } from './manifest';
import { ticks, type DisplayScale } from './scale';

export class Legend {
  private readonly value: HTMLElement;
  private readonly wind: HTMLElement;
  private readonly arrows: HTMLElement;
  private readonly ocean: HTMLElement;
  private oceanText = '';
  private meta?: LayerMeta;
  private signed = false;

  constructor(private readonly root: HTMLElement) {
    root.innerHTML = `
      <div class="legend-title"></div>
      <div class="legend-timescale"></div>
      <div class="legend-bar" role="img"></div>
      <div class="legend-ticks"></div>
      <div class="legend-notes"></div>
      <div class="legend-value" aria-live="polite">Hover over the map for a value</div>
      <div class="legend-wind" hidden></div>
      <div class="legend-arrows" hidden></div>
      <div class="legend-ocean" hidden><span class="ocean-swatches"></span><span class="ocean-text"></span></div>`;
    this.value = root.querySelector('.legend-value')!;
    this.wind = root.querySelector('.legend-wind')!;
    this.arrows = root.querySelector('.legend-arrows')!;
    this.ocean = root.querySelector('.legend-ocean')!;
  }

  /** `extra` notes go after the standard ones; `signed` shows values with a sign (anomalies);
   `timescale` says what period the map shows. */
  show(meta: LayerMeta, scale: DisplayScale, extra: string[] = [], signed = false, timescale = ''): void {
    this.meta = meta;
    this.signed = signed;
    const units = prettyUnits(meta.units);
    const title = this.root.querySelector('.legend-title')!;
    title.textContent = `${meta.title} `;
    const unitSpan = document.createElement('span');
    unitSpan.className = 'units';
    unitSpan.textContent = `(${units})`;
    title.append(unitSpan);
    this.root.querySelector('.legend-timescale')!.textContent = timescale;
    const bar = this.root.querySelector<HTMLElement>('.legend-bar')!;
    bar.style.background = cssGradient(meta.colour);
    bar.setAttribute('aria-label', `Colour scale from ${scale.lo} to ${scale.hi} ${units}${meta.log ? ', logarithmic' : ''}`);
    this.root.querySelector('.legend-ticks')!.innerHTML = ticks(scale)
      .map((t) => `<span style="left:${(t.t * 100).toFixed(2)}%">${t.label}</span>`)
      .join('');
    const notes = this.root.querySelector('.legend-notes')!;
    notes.innerHTML = '';
    const note = (cls: string, text: string) => {
      const p = document.createElement('div');
      p.className = `legend-note ${cls}`;
      p.textContent = text;
      notes.append(p);
    };
    if (meta.info.mask) note('note-mask', `Grey: ${lowerFirst(maskLabel(meta.info.mask))}`);
    if (meta.hatch_zero) note('note-hatch', 'Hatched: clamped at zero');
    if (meta.display === 'auto') note('note-auto', "Colour range: this day's 2nd–98th percentile");
    for (const text of extra) note('note-extra', text);
    this.showValue(null);
  }

  /** The particle line: what the particles show, or the wind under the cursor. null hides it. */
  showWind(text: string | null): void {
    this.wind.hidden = text === null;
    this.wind.textContent = text ?? '';
  }

  /** The arrows line: what they show and how long the longest one is. null hides it. */
  showArrows(text: string | null): void {
    this.arrows.hidden = text === null;
    this.arrows.textContent = text ?? '';
  }

  /** The ocean line: a swatch per limb drawn and what they show. null hides it. */
  showOcean(text: string | null, swatches: { colour: string; label: string }[] = []): void {
    this.ocean.hidden = text === null;
    this.oceanText = text ?? '';
    this.ocean.querySelector('.ocean-text')!.textContent = this.oceanText;
    const box = this.ocean.querySelector('.ocean-swatches')!;
    box.replaceChildren(
      ...swatches.map((s) => {
        const el = document.createElement('span');
        el.className = 'ocean-swatch';
        el.style.background = s.colour;
        el.title = s.label;
        return el;
      }),
    );
  }

  /** The ocean line while hovering: the currents under the cursor, or back to the caption. */
  showOceanHover(text: string | null): void {
    if (this.ocean.hidden) return;
    this.ocean.querySelector('.ocean-text')!.textContent = text ?? this.oceanText;
  }

  showMessage(text: string): void {
    this.value.textContent = text;
  }

  showValue(v: number | null, masked = false): void {
    if (!this.meta) return;
    if (v === null) this.value.textContent = 'Hover over the map for a value';
    else if (masked)
      this.value.textContent = `Not shown here: ${lowerFirst(maskLabel(this.meta.info.mask ?? 'masked'))}`;
    else this.value.textContent = formatReading(v, this.meta.units, this.meta.encode, this.signed);
  }
}
