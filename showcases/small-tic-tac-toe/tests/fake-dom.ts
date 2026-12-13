// A very small DOM stand-in, just enough for the real GameView to build and
// render into. Every write a DOM node receives (text, innerHTML, classes,
// attributes, children) is recorded in `domLog`, so a test can check what the
// real render() actually put on the page without knowing how it builds it.

export interface LogEntry {
  kind: string;
  name?: string;
  value: string;
}

export const domLog: LogEntry[] = [];

/** Every node created since the last reset, with the text it currently shows. */
const createdNodes: FakeElement[] = [];
const latestText = new Map<FakeElement, string>();

export function resetDomLog(): void {
  domLog.length = 0;
  createdNodes.length = 0;
  latestText.clear();
}

/** The text the page currently shows: the last text each node was given. */
export function currentText(): string {
  return createdNodes
    .map((node) => latestText.get(node) ?? '')
    .filter((text) => text !== '')
    .join('\n');
}

/** What the page currently looks like (text, classes, attributes), so two
 * snapshots taken around an action can be compared to see if anything changed. */
export function pageSnapshot(): string[] {
  return createdNodes
    .map((node) => {
      const attrs = [...node.attrs.entries()]
        .map(([name, value]) => `${name}=${value}`)
        .sort()
        .join(',');
      return `${node.tagName}|${node.className}|${attrs}|${latestText.get(node) ?? ''}`;
    })
    .sort();
}

/** The readable text written to the page (text, html and attribute values),
 * as one searchable string. Class names are left out so that a highlight class
 * called "win" is not mistaken for a winner announcement. */
export function writtenText(): string {
  return domLog
    .filter((entry) => entry.kind === 'text' || entry.kind === 'html' || entry.kind === 'attr')
    .map((entry) => entry.value)
    .join('\n');
}

/** A stable, order-free picture of the writes: two equal signatures mean the
 * same kind of things were written with the same values. */
export function writeSignature(): string[] {
  return [...new Set(domLog.map((entry) => `${entry.kind}|${entry.name ?? ''}|${entry.value}`))].sort();
}

function stripTags(html: string): string {
  return html.replace(/<[^>]*>/g, '');
}

function classesOf(el: FakeElement): string[] {
  return String(el.className ?? '')
    .split(/\s+/)
    .filter(Boolean);
}

export class FakeClassList {
  constructor(private readonly node: FakeElement) {}

  private write(name: string, on: boolean): void {
    domLog.push({ kind: on ? 'class.add' : 'class.remove', name, value: name });
    const parts = new Set(classesOf(this.node));
    if (on) parts.add(name);
    else parts.delete(name);
    this.node.className = [...parts].join(' ');
  }

  add(...names: string[]): void {
    for (const name of names) this.write(name, true);
  }

  remove(...names: string[]): void {
    for (const name of names) this.write(name, false);
  }

  toggle(name: string, force?: boolean): boolean {
    const on = force === undefined ? !this.contains(name) : force;
    this.write(name, on);
    return on;
  }

  contains(name: string): boolean {
    return classesOf(this.node).includes(name);
  }

  replace(from: string, to: string): void {
    this.write(from, false);
    this.write(to, true);
  }

  get length(): number {
    return classesOf(this.node).length;
  }

  get value(): string {
    return this.node.className;
  }
}

export class FakeElement {
  tagName: string;
  className = '';
  id = '';
  style: Record<string, unknown> = {
    setProperty(name: string, value: string) {
      (this as Record<string, unknown>)[name] = value;
    },
    removeProperty(name: string) {
      delete (this as Record<string, unknown>)[name];
    },
    getPropertyValue(name: string) {
      return (this as Record<string, unknown>)[name] ?? '';
    },
  };
  dataset: Record<string, string> = {};
  attrs = new Map<string, string>();
  listeners = new Map<string, Array<(event: unknown) => void>>();
  childNodes: FakeElement[] = [];
  parentNode: FakeElement | null = null;
  classList: FakeClassList;
  value = '';
  checked = false;
  disabled = false;
  hidden = false;
  type = '';

  private text: string | null = null;
  private html: string | null = null;
  private virtual: Map<string, FakeElement> = new Map();

  constructor(tagName: string) {
    this.tagName = String(tagName ?? 'div').toLowerCase();
    this.classList = new FakeClassList(this);
    createdNodes.push(this);
  }

  get nodeType(): number {
    return 1;
  }

  get children(): FakeElement[] {
    return this.childNodes;
  }

  get parentElement(): FakeElement | null {
    return this.parentNode;
  }

  get firstChild(): FakeElement | null {
    return this.childNodes[0] ?? null;
  }

  get lastChild(): FakeElement | null {
    return this.childNodes[this.childNodes.length - 1] ?? null;
  }

  get nextSibling(): FakeElement | null {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.childNodes;
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }

  get firstElementChild(): FakeElement | null {
    return this.firstChild;
  }

  get childElementCount(): number {
    return this.childNodes.length;
  }

  get textContent(): string {
    if (this.html !== null) return stripTags(this.html);
    if (this.text !== null) return this.text;
    return this.childNodes.map((child) => child.textContent).join('');
  }

  set textContent(value: string) {
    const text = String(value ?? '');
    domLog.push({ kind: 'text', value: text });
    latestText.set(this, text);
    this.text = text;
    this.html = null;
    this.childNodes = [];
  }

  get innerText(): string {
    return this.textContent;
  }

  set innerText(value: string) {
    this.textContent = value;
  }

  get nodeValue(): string | null {
    return this.text;
  }

  set nodeValue(value: string | null) {
    this.textContent = String(value ?? '');
  }

  get innerHTML(): string {
    if (this.html !== null) return this.html;
    return this.childNodes.map((child) => child.outerHTML).join('');
  }

  set innerHTML(value: string) {
    const html = String(value ?? '');
    domLog.push({ kind: 'html', value: html });
    latestText.set(this, stripTags(html));
    this.html = html;
    this.text = null;
    this.childNodes = [];
    this.virtual.clear();
  }

  get outerHTML(): string {
    const classes = this.className ? ` class="${this.className}"` : '';
    const attrs = [...this.attrs.entries()].map(([key, value]) => ` ${key}="${value}"`).join('');
    const data = Object.entries(this.dataset)
      .map(([key, value]) => ` data-${key}="${value}"`)
      .join('');
    return `<${this.tagName}${classes}${attrs}${data}>${this.innerHTML}</${this.tagName}>`;
  }

  appendChild<T extends FakeElement>(child: T): T {
    child.parentNode = this;
    this.childNodes.push(child);
    this.html = null;
    domLog.push({ kind: 'append', name: child.tagName, value: child.tagName });
    return child;
  }

  append(...nodes: unknown[]): void {
    for (const node of nodes) {
      if (node instanceof FakeElement) this.appendChild(node);
      else {
        domLog.push({ kind: 'text', value: String(node) });
        this.text = (this.text ?? '') + String(node);
      }
    }
  }

  prepend(...nodes: unknown[]): void {
    for (let index = nodes.length - 1; index >= 0; index -= 1) {
      const node = nodes[index];
      if (node instanceof FakeElement) {
        node.parentNode = this;
        this.childNodes.unshift(node);
        this.html = null;
      }
    }
  }

  insertBefore<T extends FakeElement>(child: T): T {
    return this.appendChild(child);
  }

  removeChild<T extends FakeElement>(child: T): T {
    this.childNodes = this.childNodes.filter((existing) => existing !== child);
    child.parentNode = null;
    return child;
  }

  replaceChildren(...nodes: unknown[]): void {
    this.childNodes = [];
    this.text = null;
    this.html = null;
    for (const node of nodes) if (node instanceof FakeElement) this.appendChild(node);
  }

  remove(): void {
    this.parentNode?.removeChild(this);
  }

  setAttribute(name: string, value: unknown): void {
    const text = String(value ?? '');
    domLog.push({ kind: 'attr', name, value: text });
    this.attrs.set(name, text);
    if (name === 'class') this.className = text;
    if (name === 'id') this.id = text;
    if (name === 'value') this.value = text;
  }

  getAttribute(name: string): string | null {
    return this.attrs.get(name) ?? null;
  }

  hasAttribute(name: string): boolean {
    return this.attrs.has(name);
  }

  removeAttribute(name: string): void {
    domLog.push({ kind: 'attr.remove', name, value: name });
    this.attrs.delete(name);
    if (name === 'class') this.className = '';
  }

  toggleAttribute(name: string, force?: boolean): boolean {
    const on = force === undefined ? !this.hasAttribute(name) : force;
    if (on) this.setAttribute(name, '');
    else this.removeAttribute(name);
    return on;
  }

  addEventListener(type: string, handler: (event: unknown) => void): void {
    const handlers = this.listeners.get(type) ?? [];
    handlers.push(handler);
    this.listeners.set(type, handlers);
  }

  removeEventListener(type: string, handler: (event: unknown) => void): void {
    const handlers = this.listeners.get(type) ?? [];
    this.listeners.set(
      type,
      handlers.filter((existing) => existing !== handler),
    );
  }

  dispatchEvent(event: { type?: string }): boolean {
    const handlers = this.listeners.get(String(event?.type)) ?? [];
    for (const handler of handlers) handler(event);
    return true;
  }

  click(): void {
    this.dispatchEvent({
      type: 'click',
      target: this,
      currentTarget: this,
      preventDefault() {},
      stopPropagation() {},
    });
  }

  matches(selector: string): boolean {
    return matchesSelector(this, selector);
  }

  closest(): FakeElement {
    return this;
  }

  contains(other: unknown): boolean {
    if (other === this) return true;
    return this.childNodes.some((child) => child.contains(other));
  }

  cloneNode(): FakeElement {
    return new FakeElement(this.tagName);
  }

  focus(): void {}
  blur(): void {}
  scrollIntoView(): void {}

  getBoundingClientRect(): Record<string, number> {
    return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0 };
  }

  descendants(): FakeElement[] {
    const found: FakeElement[] = [];
    const walk = (node: FakeElement): void => {
      for (const child of node.childNodes) {
        found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }

  querySelectorAll(selector: string): FakeElement[] {
    const matched = this.descendants().filter((node) => matchesSelector(node, selector));
    if (matched.length > 0) return matched;
    // Keep the game code working whatever structure it expects: an unmatched
    // selector yields a stable node that simply records what is written to it.
    if (!this.virtual.has(selector)) {
      // Enough stable nodes for a nine-square board, so the game code can index
      // them by square even when it looks for a structure we did not build.
      for (let index = 0; index < 9; index += 1) {
        this.virtual.set(`${selector}#${index}`, new FakeElement('div'));
      }
    }
    return Array.from({ length: 9 }, (_, index) => this.virtual.get(`${selector}#${index}`)!);
  }

  querySelector(selector: string): FakeElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAllFresh(selector: string): FakeElement[] {
    return this.descendants().filter((node) => matchesSelector(node, selector));
  }
}

function matchesSelectionList(el: FakeElement, selector: string): boolean {
  const parts = selector.trim().split(/\s+/);
  const last = parts[parts.length - 1] ?? '';
  return matchesCompound(el, last);
}

function matchesCompound(el: FakeElement, compound: string): boolean {
  if (compound === '' || compound === '*') return true;
  const tag = /^[a-zA-Z][\w-]*/.exec(compound);
  if (tag && tag[0].toLowerCase() !== el.tagName) return false;
  for (const match of compound.matchAll(/[#.]([\w-]+)/g)) {
    const token = match[0][0];
    const name = match[1];
    if (token === '#') {
      if (el.id !== name) return false;
    } else if (!classesOf(el).includes(name)) {
      return false;
    }
  }
  for (const match of compound.matchAll(/\[([\w-]+)(?:=["']?([^\]"']*)["']?)?\]/g)) {
    const name = match[1];
    const expected = match[2];
    const actual = el.getAttribute(name);
    if (actual === null) return false;
    if (expected !== undefined && actual !== expected) return false;
  }
  return true;
}

export function matchesSelector(el: FakeElement, selector: string): boolean {
  return selector
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
    .some((part) => matchesSelectionList(el, part));
}

const fakeDocument = {
  body: new FakeElement('body'),
  documentElement: new FakeElement('html'),
  createElement(tagName: string): FakeElement {
    return new FakeElement(tagName);
  },
  createTextNode(text: string): FakeElement {
    const node = new FakeElement('#text');
    node.textContent = String(text);
    return node;
  },
  createDocumentFragment(): FakeElement {
    return new FakeElement('#fragment');
  },
  getElementsByClassName(name: string): FakeElement[] {
    return fakeDocument.body.querySelectorAll(`.${name}`);
  },
  getElementById(id: string): FakeElement | null {
    const found = fakeDocument.body.descendants().find((node) => node.id === id);
    if (found) return found;
    const created = new FakeElement('div');
    created.id = id;
    fakeDocument.body.appendChild(created);
    return created;
  },
  querySelector(selector: string): FakeElement | null {
    return fakeDocument.body.querySelector(selector);
  },
  querySelectorAll(selector: string): FakeElement[] {
    return fakeDocument.body.querySelectorAll(selector);
  },
  addEventListener(): void {},
  removeEventListener(): void {},
};

const fakeWindow: Record<string, unknown> = {
  document: fakeDocument,
  addEventListener(): void {},
  removeEventListener(): void {},
  localStorage: {
    getItem(): null {
      return null;
    },
    setItem(): void {},
    removeItem(): void {},
    clear(): void {},
  },
};

const globals = globalThis as Record<string, unknown>;
globals['document'] = globals['document'] ?? fakeDocument;
globals['window'] = globals['window'] ?? fakeWindow;
globals['HTMLElement'] = globals['HTMLElement'] ?? FakeElement;
globals['Element'] = globals['Element'] ?? FakeElement;
globals['Node'] = globals['Node'] ?? FakeElement;

export function makeRoot(): FakeElement {
  const root = new FakeElement('div');
  fakeDocument.body.appendChild(root);
  return root;
}

export const domDocument = fakeDocument;
