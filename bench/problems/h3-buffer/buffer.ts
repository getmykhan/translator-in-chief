// Editor text buffer with undo/redo. Offsets are UTF-16 code units, the same as the browser's.

interface Edit {
  at: number;
  removed: string;
  inserted: string;
}

export class TextBuffer {
  private text: string;
  private undoStack: Edit[] = [];
  private redoStack: Edit[] = [];

  constructor(initial: string) {
    this.text = initial;
  }

  getText(): string {
    return this.text;
  }

  insert(offset: number, s: string): void {
    this.apply(offset, offset, s);
  }

  delete(start: number, end: number): string {
    return this.apply(start, end, '');
  }

  replace(start: number, end: number, s: string): string {
    return this.apply(start, end, s);
  }

  undo(): boolean {
    const e = this.undoStack.pop();
    if (!e) return false;
    this.text = this.text.slice(0, e.at) + e.removed + this.text.slice(e.at + e.inserted.length);
    this.redoStack.push(e);
    return true;
  }

  redo(): boolean {
    const e = this.redoStack.pop();
    if (!e) return false;
    this.text = this.text.slice(0, e.at) + e.inserted + this.text.slice(e.at + e.removed.length);
    this.undoStack.push(e);
    return true;
  }

  // 1-based line, 0-based column. Only \n ends a line.
  lineCol(offset: number): [number, number] {
    this.check(offset, offset);
    const before = this.text.slice(0, offset);
    const line = before.split('\n').length;
    return [line, offset - (before.lastIndexOf('\n') + 1)];
  }

  // Columns past the end of a line clamp to the line's end.
  offsetOf(line: number, col: number): number {
    const lines = this.text.split('\n');
    if (!Number.isInteger(line) || line < 1 || line > lines.length) throw new RangeError(`no line ${line}`);
    if (!Number.isInteger(col) || col < 0) throw new RangeError(`bad column ${col}`);
    let offset = 0;
    for (let i = 0; i < line - 1; i++) offset += lines[i].length + 1;
    return offset + Math.min(col, lines[line - 1].length);
  }

  // The run of word characters touching `offset`.
  wordAt(offset: number): string {
    this.check(offset, offset);
    let start = offset;
    let end = offset;
    while (start > 0 && /\w/.test(this.text[start - 1])) start--;
    while (end < this.text.length && /\w/.test(this.text[end])) end++;
    return this.text.slice(start, end);
  }

  private apply(start: number, end: number, s: string): string {
    this.check(start, end);
    const removed = this.text.slice(start, end);
    this.text = this.text.slice(0, start) + s + this.text.slice(end);
    this.undoStack.push({ at: start, removed, inserted: s });
    this.redoStack = [];
    return removed;
  }

  private check(start: number, end: number): void {
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || end > this.text.length) {
      throw new RangeError(`bad range ${start}..${end}`);
    }
  }
}
