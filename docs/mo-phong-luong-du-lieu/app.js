(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const { Model, byte, address } = FlowModel;
  const MAX_CYCLE = 7200;
  const nodes = ['AXI vào', 'Lớp 1', 'Lớp 2', 'Lớp 3', 'Lớp 4', 'Lớp 5', 'Lớp 6', 'Skip FIFO', 'AXI ra'];
  const watchLog = [];
  let model, selected = 0, point = 1, readiness = [], timer = null, armed = 0, note = '';
  let rowOffset = 0, colOffset = 0;
  const show = n => n ?? '·';
  const hex = n => n == null ? '–' : byte(n).toString(16).toUpperCase().padStart(2, '0');
  const xy = p => p ? `(${p.y},${p.x})` : '—';
  const coords = () => ({ y: Math.floor(selected / model.width), x: selected % model.width });
  const isFocus = p => !!p && p.y === coords().y && p.x === coords().x;
  const readFocus = p => !!p && !p.pad && p.srcY === coords().y && p.srcX === coords().x;
  const track = () => !$('watch').checked;
  const activeLayer = () => model.stages[Number($('layer').value) - 1];
  const color = (ok, text) => `<span class="${ok ? 'ok' : 'warn'}">${text}</span>`;

  function options(el, count, prefix, selectedValue = 0, from = 0) {
    el.innerHTML = Array.from({ length: count }, (_, i) => `<option value="${i + from}">${prefix}${i + from}</option>`).join('');
    el.value = Math.min(count - 1 + from, Math.max(from, selectedValue));
  }

  function changeLayer() {
    const s = activeLayer();
    options($('ci'), s.ci, 'C', Number($('ci').value));
    options($('co'), s.co, 'C', Number($('co').value));
    rowOffset = Math.floor(Number($('ci').value) / 4) * 4;
    colOffset = Math.floor(Number($('co').value) / 8) * 8;
  }

  function reset() {
    pause();
    const [width, height] = $('shape').value.split(',').map(Number);
    model = new Model({ width, height, preset: $('preset').value, packing: $('packing').value });
    selected = Math.min(selected, model.count - 1);
    readiness = []; watchLog.length = 0; armed = 0; note = '';
    $('stall').checked = false;
    changeLayer(); render();
  }

  function events() {
    const { source, out, inReady } = model.last;
    const result = [];
    if (source && inReady) result.push({ point: 0, match: source.index === selected,
      text: `AXI vào · nhận P${source.index} · lane 0 = ${source.v[0]} · 0x${hex(source.v[0])}` });
    if (out) result.push({ point: 8, match: isFocus(out) || out.skip?.index === selected,
      text: `AXI ra · Conv ${xy(out)} + skip ${out.skip ? `P${out.skip.index}` : 'chưa ghi'} · ${out.ready ? `nhận beat ${out.sequence}${out.tlast ? ' · TLAST' : ''}` : 'TREADY=0 · beat không được nhận'}` });
    if (source && inReady) result.push({ point: 7, match: source.index === selected,
      text: `Skip · ghi P${source.index} vào ô ${model.rx - 1}` });
    if (out) result.push({ point: 7, match: isFocus(out) || out.skip?.index === selected,
      text: `Skip · ${out.ready ? 'tiến' : 'giữ'} con trỏ đọc sau ô ${model.last.skipAddress}` });
    model.stages.forEach((s, i) => {
      const { write, read, acc, emitted, launch, ending } = s.last;
      const name = `L${i + 1}`;
      const add = (match, text) => result.push({ point: i + 1, match, text: `${name} · ${text}` });
      if (write) add(isFocus(write) || write.index === selected, `ghi gói ${xy(write)} · RAM[${write.address}] · ${s.ci} byte song song`);
      if (read) add(isFocus(read) || readFocus(read), `tap ${read.tap} · đích ${xy(read)} · nguồn (${read.srcY},${read.srcX}) ${read.pad ? '→ vector 0' : `→ RAM[${read.address}]`}`);
      if (acc) add(isFocus(acc), `tap ${acc.tap} · ${xy(acc)} · ${acc.tap === 8 ? 'đưa tổng sang hậu xử lý' : `ghi RAM tổng[${acc.x}]`}`);
      if (emitted) add(isFocus(emitted), `phát ${xy(emitted)} · ${s.co} kênh cùng một beat${!model.last.readyList[i] ? ' · phía nhận đang chờ' : ''}`);
      if (launch) add(false, `bắt đầu tính hàng ${s.last.y}`);
      if (ending && s.y === 0) add(false, 'kết thúc hàng cuối · rd_row_cnt quay về 0');
    });
    return result;
  }

  function advance(forcedReady) {
    if (model.cycle >= MAX_CYCLE) return [];
    const ready = forcedReady ?? (!$('stall').checked && !armed);
    readiness[model.cycle] = ready;
    model.tick(ready);
    if (armed) {
      armed--;
      if (!armed) note = 'Đã nhả TREADY sau 4 clock. So hàng Conv và pixel skip ở beat kế.';
    }
    const now = events();
    now.filter(e => e.match || e.point === point && track()).forEach(e => watchLog.push({ ...e, cycle: model.cycle }));
    if (watchLog.length > 100) watchLog.splice(0, watchLog.length - 100);
    return now;
  }

  function nextEvent() {
    while (model.cycle < MAX_CYCLE) {
      if (advance().some(e => e.point === point && (track() || e.match))) return;
    }
    note = 'Không còn sự kiện phù hợp trong giới hạn mô phỏng. Thử đổi điểm quan sát hoặc bỏ lọc pixel rồi chạy lại.';
  }

  function pause() {
    if (timer !== null) clearInterval(timer);
    timer = null;
    $('play').textContent = 'Chạy chậm';
  }

  function run() {
    pause();
    let budget = 0;
    $('play').textContent = 'Tạm dừng';
    timer = setInterval(() => {
      if ($('skip-idle').checked) nextEvent();
      else {
        budget += Number($('speed').value) / 10;
        while (budget >= 1 && model.cycle < MAX_CYCLE) { advance(); budget--; }
      }
      if (model.cycle >= MAX_CYCLE) pause();
      render();
    }, 100);
  }

  function rewind() {
    pause();
    if (!model.cycle) return;
    const previous = readiness.slice(0, model.cycle - 1);
    const { width, height } = model;
    model = new Model({ width, height, preset: $('preset').value, packing: $('packing').value });
    readiness = []; watchLog.length = 0; armed = 0; note = '';
    previous.forEach(ready => advance(ready));
    render();
  }

  function pick(i) {
    selected = i; watchLog.length = 0; note = ''; render();
  }

  function setPoint(i) {
    point = i;
    if (i > 0 && i < 7) { $('layer').value = i; changeLayer(); }
    note = ''; render();
  }

  function renderRoute() {
    const edge = model.last;
    $('route').innerHTML = nodes.map((title, i) => {
      const s = model.stages[i - 1];
      let status, hot, packet = '';
      if (i === 0) {
        hot = edge.source && edge.inReady; status = edge.source ? (hot ? `V=1 · R=1` : 'V=1 · R=0') : 'Chờ nguồn';
        if (edge.source) packet = `P${edge.source.index} · ${hex(edge.source.v[0])}`;
      } else if (i === 7) {
        hot = edge.source && edge.inReady || edge.out?.ready; status = `WR ${model.rx} · RD ${model.tx}`;
        packet = edge.out?.skip ? `P${edge.out.skip.index}` : '';
      } else if (i === 8) {
        hot = edge.out?.ready; status = `V=${+!!edge.out} · R=${+(edge.ready ?? true)}`;
        if (edge.out) packet = xy(edge.out);
      } else {
        hot = s.last.write || s.last.emitted; status = `${s.ci} → ${s.co} kênh`;
        if (s.last.emitted) packet = `Ra ${xy(s.last.emitted)}`;
        else if (s.last.write) packet = `Vào ${xy(s.last.write)}`;
      }
      return `<button class="node${hot ? ' hot' : ''}" data-point="${i}" aria-pressed="${i === point}"><strong>${title}</strong><span>${status}</span>${packet ? `<span class="packet">${packet}</span>` : ''}</button>`;
    }).join('');
    const held = armed ? `Đã đặt TREADY=0 cho ${armed} cạnh lên kế tiếp.` : '';
    const moves = [];
    model.stages.forEach((stage, i) => {
      if (stage.last.write) moves.push([i ? `L${i}` : 'S_AXIS', `L${i + 1}`, xy(stage.last.write), `${stage.ci} B`]);
    });
    if (edge.source && edge.inReady) moves.push(['S_AXIS', 'Skip', `P${edge.source.index}`, '1 B']);
    if (edge.out?.ready) moves.push(['L6 + Skip', 'M_AXIS', xy(edge.out), '4 B']);
    const transit = moves.map(([from, to, pos, size]) => `<span class="transfer"><span>${from}</span><span class="track"><span class="parcel" title="${size}">${pos}</span></span><span>${to}</span></span>`).join('');
    $('ribbon').innerHTML = `<p>${note || held || `<b>${nodes[point]}</b> · Bấm vào khối để mở các tín hiệu và thanh ghi.`}</p><div class="transfers">${transit || '<span class="muted">Chưa có gói được ghi sang mô-đun kế tại cạnh lên này.</span>'}</div>`;
  }

  function renderPixels() {
    const { width, height, count, pixels, last } = model;
    const input = $('input'), output = $('output');
    input.style.setProperty('--cols', width);
    output.style.setProperty('--cols', width * 2);
    input.innerHTML = pixels.map((v, i) => `<button class="pixel${i < model.source ? ' sent' : ''}${i === selected ? ' selected' : ''}${last.source?.index === i && last.inReady ? ' pulse' : ''}" data-pixel="${i}" aria-pressed="${selected === i}" title="P${i} · INT8 ${v} · 0x${hex(v)}">P${i}</button>`).join('');
    output.innerHTML = Array.from({ length: width * height * 4 }, (_, i) => {
      const oy = Math.floor(i / (width * 2)), ox = i % (width * 2);
      const index = Math.floor(oy / 2) * width + Math.floor(ox / 2);
      const c = (oy % 2) * 2 + ox % 2, accepted = model.output.get(index), v = accepted?.v[c];
      const pulse = last.out?.ready && last.out.sequence === index;
      return `<span class="pixel ${accepted ? 'out' : 'pending'}${index === selected ? ' selected' : ''}${pulse ? ' pulse' : ''}" title="Y[${oy},${ox}] · beat ${index} · C${c}">${v == null ? '·' : v + 128}</span>`;
    }).join('');
    const { y, x } = coords();
    $('picked').textContent = `P${selected} · (y=${y}, x=${x}) · INT8 ${pixels[selected]} · 0x${hex(pixels[selected])}`;
    $('output-info').textContent = last.out ? `Conv ${xy(last.out)} · skip ${last.out.skip ? `P${last.out.skip.index}` : 'chưa ghi'} · beat ${last.out.sequence} ${last.out.ready ? 'đã nhận' : 'chưa nhận'}${last.out.tlast ? ' · TLAST=1' : ''}` : 'Mỗi beat được nhận điền một ô 2×2. Giá trị hiển thị đã cộng 128.';
    $('counts').textContent = `RX ${model.rx}/${count} · TX ${model.tx}/${count}`;
    $('lost').innerHTML = model.dropped.length ? color(false, `${model.dropped.length} beat đã trôi khi chờ`) : `TX dư ${Math.max(0, model.tx - count)}`;
  }

  function bits(value, label) {
    const cells = Array.from({ length: 8 }, (_, i) => {
      const n = 7 - i, bit = value == null ? '·' : (byte(value) >> n) & 1;
      return `<span class="${bit === 1 ? 'one' : ''}"><small>b${n}${n === 7 ? ' · dấu' : ''}</small>${bit}</span>`;
    }).join('');
    return `<p class="muted">${label} · INT8 ${show(value)} · 0x${hex(value)}</p><div class="bits">${cells}</div><p class="muted">Tám bit của byte đi cùng trên tám dây ở cùng một clock.</p>`;
  }

  function lanes(values, active, prefix = 'lane') {
    return `<div class="lane-grid">${values.map((v, i) => `<div class="lane${i === active ? ' selected' : ''}"><small>${prefix} ${i}</small>${hex(v)}<small>${show(v)}</small></div>`).join('')}</div>`;
  }

  function busInspection() {
    const { source, out, inReady, ready } = model.last;
    const chosen = model.pixels[selected];
    if (point === 0) return `<div class="two"><article><h3>S_AXIS · byte 0 đến byte 15</h3><p class="muted">${source ? `P${source.index} · TVALID=1 · TREADY=${+inReady}` : 'Chưa có beat trong lần chụp này.'}</p>${lanes(source?.lanes ?? Array(16).fill(null), 0)}<p>${source && inReady ? `<b class="ok">Ghi lane 0 vào line buffer và skip.</b> ${model.packing === 'packed' ? 'Các lane 1–15 của beat này không được lõi đọc.' : ''}` : 'RAM chỉ ghi gói ảnh khi VALID và READY đều bằng 1.'}</p></article><article><h3>Giải mã byte của gói chọn</h3>${bits(chosen, `P${selected}`)}</article></div>`;
    if (point === 8) {
      const data = out ? [...out.v, ...Array(12).fill(0)] : Array(16).fill(null);
      const c = Math.min(3, Number($('co').value));
      return `<div class="two"><article><h3>M_AXIS · byte 0 đến byte 15</h3><p class="muted">TVALID=${+!!out} · TREADY=${+(ready ?? true)} · TLAST=${+!!out?.tlast} · TKEEP=0xFFFF</p>${lanes(data, c)}<p>${out ? color(out.ready, out.ready ? 'Beat đã bắt tay.' : 'Beat chưa được nhận. Thanh ghi hậu xử lý có thể tiến ở clock sau.') : 'Chưa có beat trong lần chụp này.'}</p></article><article><h3>Cộng skip cho C${c}</h3><p class="equation">clip(${show(out?.conv?.[c])} + ${show(out?.skip?.v[0])}) = ${show(out?.v[c])}</p>${bits(out?.v[c], `TDATA[${c * 8 + 7}:${c * 8}]`)}</article></div>`;
    }
    const cells = Array.from({ length: Math.min(model.count, Math.max(8, model.rx + 1)) }, (_, i) => {
      const word = model.skips.get(i);
      return `<div class="lane${i === model.last.skipAddress ? ' selected' : ''}${word?.index === selected ? ' pulse' : ''}"><small>Ô ${i}</small>${word ? `P${word.index}` : '–'}<small>${show(word?.v[0])}</small></div>`;
    });
    return `<div class="two"><article><h3>RAM skip · 16 384 địa chỉ × 8 bit</h3><p class="muted">Con trỏ sau cạnh lên · WR=${model.rx} · RD=${model.tx}</p><div class="lane-grid">${cells.join('')}</div></article><article><h3>Pixel Y được giữ trễ</h3><p class="equation">${out ? `Conv ${xy(out)} + ${out.skip ? `P${out.skip.index} từ RAM[${model.last.skipAddress}]` : 'ô chưa ghi'}` : 'Chưa có vector lớp 6 đi tới bộ cộng.'}</p><p class="muted">Con trỏ đọc chỉ tiến khi beat đầu ra bắt tay. Mảng PE vẫn có thể phát tiếp khi con trỏ này đứng lại.</p>${bits(out?.skip?.v[0], 'Gói skip đang đi vào bộ cộng')}</article></div>`;
  }

  function stageInspection() {
    const s = activeLayer(), { read, write, prev, acc, emitted, weightRead, weightAddress, state, latchedDiagonals } = s.last;
    const r = Number($('ci').value), c = Number($('co').value);
    const target = coords(), focusAddress = address(target.y, target.x);
    const stored = s.line.get(focusAddress);
    const focusWord = isFocus(stored) ? stored : null;
    const ram = Array.from({ length: 4 }, (_, bank) => `<div class="ramrow"><span>Khe ${bank}</span>${Array.from({ length: s.width }, (_, x) => {
      const a = bank * 1024 + x, record = s.line.get(a);
      return `<div class="ramcell${a === write?.address ? ' write' : ''}${a === read?.address && !read.pad ? ' read' : ''}${a === focusAddress ? ' focus' : ''}" title="RAM[${a}] · ${record ? `hàng ${record.y}, cột ${record.x}` : 'chưa ghi'}">${show(record?.v[r])}<small>${a}</small></div>`;
    }).join('')}</div>`).join('');
    const taps = Array.from({ length: 9 }, (_, i) => `<span class="tap${(read?.tap ?? s.last.tap) === i ? ' on' : ''}">T${i} (${Math.floor(i / 3) - 1},${i % 3 - 1})</span>`).join('');
    const pes = Array.from({ length: Math.min(s.ci, 4) }, (_, rr) => Array.from({ length: Math.min(s.co, 8) }, (_, cc) => {
      const pr = rowOffset + rr, pc = colOffset + cc, tag = s.tags[pr][pc];
      const tracked = readFocus(tag);
      return `<div class="pe${latchedDiagonals?.includes(pr + pc) ? ' diag' : ''}${pr === r && pc === c ? ' focus' : ''}${tracked ? ' carry' : ''}" title="PE[${pr},${pc}] A=${s.a[pr][pc]} · W=${s.w[pr][pc]} · M=${s.m[pr][pc]} · P=${s.p[pr][pc]}"><small>PE ${pr},${pc}</small>A=${s.a[pr][pc]}<small>${tag ? tag.pad ? 'PAD' : `Y${tag.srcY} X${tag.srcX}` : '·'}</small></div>`;
    }).join('')).join('');
    const readText = read ? `Tap ${read.tap} · đích ${xy(read)} · nguồn (${read.srcY},${read.srcX}) ${read.pad ? '→ padding 0' : `→ RAM[${read.address}]`}` : 'Không phát yêu cầu đọc có valid tại cạnh lên này.';
    const reg = [[s.last.s1,'Bias'],[s.last.s2,'Requantize'],[emitted,'Linear']].map(([p, n]) => `<span class="${p ? 'on' : ''}">${n}${p ? ` ${xy(p)} · ${p.v[c]}` : ' ·'}</span>`).join('');
    const actValue = prev ? (prev.pad ? 0 : prev.word?.v[r]) : null;
    const tag = s.tags[r][c];
    return `<div class="stage-grid">
      <article class="detail"><h3>Line buffer · ${s.ci} byte ở mỗi địa chỉ</h3><p class="muted">Khe = y mod 4 · địa chỉ = khe × 1024 + x · mỗi ô hiển thị C${r}</p><div class="ram" style="--cols:${s.width}">${ram}</div><p class="muted">${write ? `<b class="cyan">Ghi ${xy(write)} vào RAM[${write.address}]</b>` : 'Không ghi mới.'} · Đã ghi ${s.writes} vector · ${isFocus(stored) ? `gói chọn còn ở RAM[${focusAddress}]` : stored ? 'khe của gói chọn đã quay vòng' : 'gói chọn chưa nằm trong khe'}</p></article>
      <article class="detail"><h3>Controller · ${state ?? s.state}</h3><p class="muted">Hàng ${s.last.y ?? 0} · cột ${s.last.x ?? 0} · số lần hoàn tất khung ${s.completed}</p><div class="taps">${taps}</div><p class="equation">${readText}</p><p class="muted">RAM đọc đồng bộ. Dữ liệu từ yêu cầu đọc trước đó đi vào input skew ở cạnh lên này.</p></article>
      <article class="detail"><h3>Vector vào skew · ${s.ci} lane</h3><p class="muted">${prev ? `Nguồn (${prev.srcY},${prev.srcX})${prev.pad ? ' · đệm 0' : ''} · tap ${prev.tap}` : 'Chưa đưa vector mới vào skew ở clock này.'}</p>${lanes(prev?.pad ? Array(s.ci).fill(0) : prev?.word?.v ?? Array(s.ci).fill(null), r, 'C')}${bits(actValue ?? focusWord?.v[r], actValue != null ? `C${r} tại skew` : `C${r} của gói đang chọn trong RAM`)}</article>
      <article class="detail"><h3>Weight RAM và thanh ghi PE đã chọn</h3><p class="equation">${weightRead ? `Đọc W[${weightAddress}] → ${s.co} trọng số theo cột` : 'Không có lần nạp word trọng số hữu hiệu.'}</p><p class="equation">PE[${r},${c}] · A=${s.a[r][c]} · W=${s.w[r][c]} · M=${s.m[r][c]} · P=${s.p[r][c]}</p><p class="muted">${tag ? `A lấy từ nguồn (${tag.srcY},${tag.srcX}) ở tap ${tag.tap}.` : 'Thanh ghi A chưa mang gói ảnh ở cạnh lên này.'} M giữ tích của nhịp trước. P cộng tích đã giữ với tổng từ PE phía trên.</p>${weightRead ? lanes(s.weightWord, c, 'C') : ''}</article>
      <article class="detail full"><h3>Mảng systolic · ${s.ci} hàng × ${s.co} cột</h3><div class="pe-axes"><span class="cyan">Activation từ trái sang phải · skew trì hoãn hàng r thêm r clock</span><span class="amber">Trọng số nạp theo đường chéo r+c</span><span>Tổng tạm chạy từ trên xuống · deskew trì hoãn cột c thêm ${s.co - 1}−c clock</span></div><div class="pe-grid" style="--cols:${Math.min(s.co, 8)}">${pes}</div><p class="muted">Viền vàng là PE đã chọn. Gạch xanh đánh dấu activation từ tọa độ đang theo dõi. Ô cam vừa chốt trọng số. Đổi kênh vào/ra để cuộn vùng PE.</p></article>
      <article class="detail"><h3>Cộng tap · RAM tổng[x] · 32 bit/kênh</h3><p class="equation">${acc ? `x=${acc.x} · tap ${acc.tap} · C${c}: ${acc.prior[c]} + ${acc.partial[c]} = ${acc.v[c]}` : 'Chưa có tổng từ output deskew ở cạnh lên này.'}</p><p class="muted">${acc ? (acc.tap === 8 ? 'Tap 8 chuyển tổng sang hậu xử lý.' : 'Tổng mới được ghi vào RAM.') : 'Tap 0 lấy tổng cũ bằng 0. Tap 1–7 ghi cập nhật. Tap 8 phát tổng cuối.'}</p></article>
      <article class="detail"><h3>Hậu xử lý · ba thanh ghi pipeline</h3><div class="reg-flow">${reg}</div><p class="muted">Bias = 0 · multiplier = 1 · shift = 0 · giới hạn INT8</p>${emitted ? lanes(emitted.v, c, 'C') : ''}</article>
    </div>`;
  }

  function render() {
    $('clock').textContent = model.cycle;
    $('run-state').textContent = timer !== null ? 'Đang chạy' : 'Đang dừng';
    $('back').disabled = model.cycle === 0;
    $('step').disabled = $('next').disabled = model.cycle >= MAX_CYCLE;
    renderRoute(); renderPixels();
    $('inspection').innerHTML = point > 0 && point < 7 ? stageInspection() : busInspection();
    const logged = watchLog.filter(e => e.point === point).slice(-12).reverse();
    $('log').innerHTML = logged.length ? logged.map(e => `<div class="event"><time>#${e.cycle}</time><span>${e.text}</span></div>`).join('') : '<p class="muted">Chưa có sự kiện phù hợp ở điểm đang quan sát.</p>';
  }

  options($('layer'), 6, 'Lớp ', 1, 1);
  $('route').addEventListener('click', e => { const el = e.target.closest('[data-point]'); if (el) setPoint(Number(el.dataset.point)); });
  $('input').addEventListener('click', e => { const el = e.target.closest('[data-pixel]'); if (el) pick(Number(el.dataset.pixel)); });
  $('layer').onchange = () => setPoint(Number($('layer').value));
  $('ci').onchange = () => { rowOffset = Math.floor(Number($('ci').value) / 4) * 4; render(); };
  $('co').onchange = () => { colOffset = Math.floor(Number($('co').value) / 8) * 8; render(); };
  $('play').onclick = () => { if (timer !== null) pause(); else run(); render(); };
  $('step').onclick = () => { pause(); advance(); render(); };
  $('next').onclick = () => { pause(); nextEvent(); render(); };
  $('back').onclick = rewind;
  $('reset').onclick = reset;
  ['shape', 'preset', 'packing'].forEach(id => { $(id).onchange = reset; });
  $('stall').onchange = () => { armed = 0; note = ''; render(); };
  $('stall-demo').onclick = () => {
    pause(); $('stall').checked = false; armed = 0;
    while (!model.stages[5].out && model.cycle < MAX_CYCLE) advance();
    setPoint(8);
    if (!model.stages[5].out) note = 'Không có beat ra để thử. Chọn chế độ mỗi beat một Y, rồi chạy lại.';
    else armed = 4;
    render();
  };
  reset();
})();
