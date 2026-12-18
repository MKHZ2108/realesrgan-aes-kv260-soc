(function (root) {
  'use strict';
  const clip = n => Math.max(-128, Math.min(127, n));
  const byte = n => n & 255;
  const signed = n => (n & 127) - (n & 128);
  const vector = n => Array(n).fill(0);
  const matrix = (r, c) => Array.from({ length: r }, () => vector(c));
  const slot = y => y & 3;
  const address = (y, x) => slot(y) * 1024 + x;

  function weight(layer, tap, r, c, preset) {
    if (preset === 'zero') return 0;
    if (layer === 0 && tap === 3 && c === 0) return 1;
    if (tap !== 4) return 0;
    if (layer === 0) return [1, -1, 2][c] ?? 0;
    if (layer === 5 && c === 3) return r === 0 ? -1 : 0;
    return r === c ? 1 : 0;
  }

  class Stage {
    constructor(index, width, height, preset) {
      this.index = index; this.width = width; this.height = height;
      this.ci = index === 0 ? 1 : 16;
      this.co = index === 5 ? 4 : 16;
      this.latency = this.ci + this.co + 2;
      this.weights = Array.from({ length: 9 * this.ci }, (_, a) =>
        Array.from({ length: this.co }, (_, c) => weight(index, Math.floor(a / this.ci), a % this.ci, c, preset)));
      this.line = new Map(); this.acc = new Map();
      this.state = 'IDLE'; this.tap = 0; this.x = 0; this.y = 0;
      this.writes = 0; this.flush = 0; this.wave = 0; this.completed = 0;
      this.track = Array(this.latency).fill(null);
      this.weightWord = this.weights[0]; this.weightHistory = [];
      this.syncAct = null; this.diagonal = Array(this.ci + this.co - 1).fill(false);
      this.actHistory = []; this.deskewHistory = [];
      this.a = matrix(this.ci, this.co); this.w = matrix(this.ci, this.co);
      this.m = matrix(this.ci, this.co); this.p = matrix(this.ci, this.co);
      this.tags = Array.from({ length: this.ci }, () => Array(this.co).fill(null));
      this.accRead = null; this.accInput = null;
      this.s1 = null; this.s2 = null; this.out = null; this.last = {};
    }

    get ready() { return Math.floor(this.writes / this.width) < this.y + 3; }

    tick(cycle, incoming, downstreamReady) {
      const { width, height, ci, co, state, tap, x, y } = this;
      const active = state !== 'IDLE';
      const fed = state === 'STREAM_ROW' && (x < width - 1 || this.wave === 0 || x === 0);
      const swap = state === 'WAVE_SWAP';
      const srcY = y + Math.floor(tap / 3) - 1;
      const srcX = (state === 'STREAM_ROW' ? x : 0) + tap % 3 - 1;
      const pad = srcX < 0 || srcX >= width || srcY < 0 || srcY >= height;
      const readAddress = address(srcY, srcX < 0 || srcX >= width ? 0 : srcX);
      const read = fed ? { cycle, y, x, tap, srcY, srcX, address: readAddress, pad, word: this.line.get(readAddress) } : null;
      const weightAddress = tap * ci + this.wave;
      const weightRead = swap || this.wave > 0;
      const prev = this.syncAct;
      const token = this.track.at(-1);
      const pushRows = Math.floor(this.writes / width);
      const launch = !active && downstreamReady && y < height && (pushRows >= y + 2 || pushRows === height);

      const a = matrix(ci, co), w = matrix(ci, co), m = matrix(ci, co), p = matrix(ci, co);
      const tags = Array.from({ length: ci }, () => Array(co).fill(null));
      for (let r = 0; r < ci; r++) {
        const input = r === 0 ? prev : this.actHistory[r - 1];
        for (let c = 0; c < co; c++) {
          a[r][c] = c ? this.a[r][c - 1] : (!input?.pad ? input?.word?.v[r] ?? 0 : 0);
          tags[r][c] = c ? this.tags[r][c - 1] : input;
          const wWord = c ? this.weightHistory[c - 1] : this.weightWord;
          w[r][c] = this.diagonal[r + c] ? wWord?.[c] ?? 0 : this.w[r][c];
          m[r][c] = this.a[r][c] * this.w[r][c];
          p[r][c] = ((r ? this.p[r - 1][c] : 0) + this.m[r][c]) | 0;
        }
      }

      const straight = Array.from({ length: co }, (_, c) => {
        const delay = co - 1 - c;
        return delay ? this.deskewHistory[delay - 1]?.[c] ?? 0 : this.p[ci - 1][c];
      });
      const nextAccRead = token ? this.acc.get(token.x) : null;
      const carry = this.accInput;
      const accEvent = carry ? {
        ...carry.token, partial: carry.v, prior: carry.token.tap === 0 ? vector(co) : this.accRead?.v ?? vector(co),
      } : null;
      if (accEvent) {
        accEvent.v = accEvent.partial.map((v, c) => (v + accEvent.prior[c]) | 0);
        if (accEvent.tap !== 8) this.acc.set(accEvent.x, accEvent);
      }
      let write = null;
      if (incoming && this.ready) {
        const wy = Math.floor(this.writes / width), wx = this.writes % width;
        write = { ...incoming, y: wy, x: wx, address: address(wy, wx) };
        this.line.set(write.address, write);
        this.writes++;
      }

      this.out = this.s2;
      this.s2 = this.s1 ? { ...this.s1, v: this.s1.v.map(clip) } : null;
      this.s1 = accEvent?.tap === 8 ? accEvent : null;
      this.accInput = token ? { token, v: straight } : null;
      this.accRead = nextAccRead;
      if (active) {
        this.actHistory.unshift(prev); this.actHistory.length = ci - 1;
        this.deskewHistory.unshift(this.p[ci - 1]); this.deskewHistory.length = co - 1;
      }
      const latchedDiagonals = this.diagonal.flatMap((on, d) => on ? [d] : []);
      this.diagonal.unshift(swap); this.diagonal.pop();
      this.weightHistory.unshift(this.weightWord); this.weightHistory.length = co - 1;
      this.weightWord = this.weights[weightAddress];
      this.a = a; this.w = w; this.m = m; this.p = p; this.tags = tags;
      this.syncAct = read;
      this.track.unshift(read); this.track.pop();

      const ending = state === 'FINAL_FLUSH' && this.flush === this.latency;
      if (state === 'IDLE') {
        this.x = 0; this.tap = 0; this.flush = 0;
        if (launch) this.state = 'WAVE_SWAP';
      } else if (swap) {
        this.state = 'STREAM_ROW'; this.x = 0;
        this.wave = ci > 1 ? 1 : 0;
      } else if (state === 'STREAM_ROW') {
        if (x < width - 1) this.x++;
        else if (!this.wave) {
          this.x = 0;
          if (tap === 8) { this.state = 'FINAL_FLUSH'; this.flush = 0; }
          else { this.state = 'WAVE_SWAP'; this.tap++; }
        }
        if (this.wave) this.wave = this.wave === ci - 1 ? 0 : this.wave + 1;
      } else if (ending) {
        this.state = 'IDLE'; this.flush = 0; this.tap = 0;
        this.y = y === height - 1 ? 0 : y + 1;
        if (y === height - 1) this.completed++;
      } else this.flush++;
      this.last = { state, read, weightRead, weightAddress, prev, write, launch, ending, acc: accEvent,
        latchedDiagonals, emitted: this.out, s1: this.s1, s2: this.s2, y, tap, x };
    }
  }

  class Model {
    constructor({ width = 8, height = 5, preset = 'demo', packing = 'padded' } = {}) {
      this.width = width; this.height = height; this.count = width * height;
      this.cycle = 0; this.source = 0; this.rx = 0; this.tx = 0;
      this.skips = new Map(); this.output = new Map(); this.dropped = [];
      this.packing = packing;
      this.pixels = Array.from({ length: this.count }, (_, i) => ((i * 7 + 13) % 61) - 30);
      this.stages = Array.from({ length: 6 }, (_, i) => new Stage(i, width, height, preset));
      this.last = {};
    }

    tick(ready = true) {
      this.cycle++;
      const n = this.source, packed = this.packing === 'packed';
      const inValid = n < this.count;
      const inReady = this.stages[0].ready;
      const source = inValid ? { index: n, v: [this.pixels[n]],
        lanes: Array.from({ length: 16 }, (_, l) => packed ? this.pixels[n + l] ?? null : l ? 0 : this.pixels[n]) } : null;
      const upstream = this.stages.map((s, i) => i ? this.stages[i - 1].out : source);
      const readyList = this.stages.map((s, i) => i === 5 ? ready : this.stages[i + 1].ready);
      const conv = this.stages[5].out;
      const skip = this.skips.get(this.tx % 16384);
      const out = conv ? { ...conv, conv: conv.v, v: conv.v.map(v => skip ? clip(v + skip.v[0]) : null),
        skip, sequence: this.tx, tlast: this.tx % this.count === this.count - 1, ready } : null;
      if (out) {
        if (ready) { this.output.set(this.tx, out); this.tx++; }
        else this.dropped.push(out);
      }
      if (source && inReady) {
        this.skips.set(this.rx % 16384, source);
        this.source += packed ? 16 : 1;
        this.rx++;
      }
      for (let i = 0; i < 6; i++) this.stages[i].tick(this.cycle, upstream[i], readyList[i]);
      this.last = { source, out, inReady, ready, skipAddress: out?.sequence % 16384, readyList };
    }
  }

  const api = { Model, byte, signed, clip, address };
  if (typeof module !== 'undefined') module.exports = api;
  else root.FlowModel = api;
})(globalThis);
