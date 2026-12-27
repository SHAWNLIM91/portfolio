import {renderSupplies} from './supplies.js';

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(title, action, className) {
  const node = element('button', title, className);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function field(parent, title, name, type = 'text', value = '') {
  const label = element('label', title);
  const input = element(type === 'select' ? 'select' : 'input');
  if (type === 'select') {
    for (const [key, text] of value) input.add(new Option(text, key));
  } else {
    input.type = type;
    input.value = value ?? '';
    if (type === 'text') input.maxLength = name === 'note' ? 600 : 120;
    if (type === 'number') {
      input.min = '0';
      input.step = 'any';
      input.inputMode = 'decimal';
    }
  }
  input.name = name;
  label.append(input);
  parent.append(label);
  return input;
}

function todayInKorea() {
  return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
}

function hoursFields(parent, data) {
  const current = data.usage_hours?.total_hours ?? data.baseline?.hours;
  field(parent, '누적 사용시간 (시간)', 'hours', 'number', current).required = true;
  field(parent, '기준일', 'as_of', 'date', todayInKorea()).required = true;
  field(parent, '시간 출처', 'source', 'text', '사용자 입력').required = true;
  parent.append(element('p', '새 기준을 저장한 뒤 관측한 출력 시간을 합산합니다.', 'muted'));
}

function recordFields(parent, record) {
  field(parent, '부품명', 'part', 'text', record?.part).required = true;
  const kinds = ['점검', '청소', '교체', '조정', '고장 대응'];
  if (record && !kinds.includes(record.kind)) kinds.push(record.kind);
  field(parent, '작업 유형', 'kind', 'select', kinds.map(k => [k, k])).value = record?.kind ?? '점검';
  const includeDay = element('input');
  includeDay.type = 'checkbox';
  includeDay.checked = !record || Boolean(record.performed_on);
  const toggle = element('label', '', 'switch');
  toggle.append(includeDay, '작업일 입력');
  parent.append(toggle);
  const day = field(parent, '작업일 (한국 시간)', 'performed_on', 'date', record?.performed_on || todayInKorea());
  const time = field(parent, '작업 시각 (선택)', 'performed_time', 'time', record?.performed_time);
  function updateDateFields() {
    day.disabled = !includeDay.checked;
    time.disabled = day.disabled || !day.value;
    day.parentElement.hidden = time.parentElement.hidden = day.disabled;
  }
  includeDay.onchange = day.onchange = updateDateFields;
  updateDateFields();
  const hours = field(parent, '당시 누적 사용시간 (시간)', 'hours_at', 'number', record?.hours_at);
  const source = field(parent, '시간 출처', 'hours_source', 'text', record?.hours_source);
  hours.oninput = () => { source.disabled = !hours.value; };
  hours.oninput();
  parent.append(element('p', '작업일을 모르면 작업일 입력을 끄고 당시 누적 사용시간을 입력하세요.', 'muted'));
  field(parent, '관련 사건', 'related_incident_id', 'text', record?.related_incident_id);
  field(parent, '메모', 'note', 'text', record?.note);
}

function spoolFields(parent) {
  field(parent, '제조사', 'maker');
  field(parent, '제품', 'product');
  field(parent, '재질', 'material');
  field(parent, '색상', 'color');
  field(parent, '개봉일', 'opened_on', 'date');
  field(parent, '마지막 건조일', 'last_dried_on', 'date');
  field(parent, '보관 방식', 'storage');
  field(parent, '잔량 (g)', 'remaining_g', 'number');
  field(parent, '메모', 'note');
}

function valuesOf(form) {
  const values = {};
  for (const input of form.elements) {
    if (!input.name) continue;
    const text = input.disabled ? '' : input.value.trim();
    values[input.name] = input.type === 'number' && text ? input.valueAsNumber : text || null;
  }
  return values;
}

function editor(title, populate, save, ctx, refresh, root) {
  const dialog = element('dialog', null, 'record-editor');
  dialog.setAttribute('aria-label', title);
  const form = element('form');
  const fields = element('fieldset', null, 'stack');
  populate(fields);
  const problem = element('p', '', 'record-error');
  problem.setAttribute('role', 'alert');
  const actions = element('div', null, 'record-actions');
  const submit = element('button', '저장', 'primary');
  const cancel = button('취소', () => dialog.close());
  actions.append(cancel, submit);
  const footer = element('div', null, 'record-footer');
  footer.append(problem, actions);
  form.append(element('h2', title), fields, footer);
  dialog.append(form);
  root.append(dialog);
  dialog.onclose = () => dialog.remove();
  dialog.oncancel = event => { if (fields.disabled) event.preventDefault(); };
  dialog.showModal();

  // Keep the same registration ID when the response to a successful POST was lost.
  let previous;
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled || ctx.signal.aborted) return;
    const values = valuesOf(form);
    const signature = JSON.stringify(values);
    if (signature !== previous?.signature) previous = {signature, id: crypto.randomUUID()};
    fields.disabled = cancel.disabled = submit.disabled = true;
    problem.textContent = '';
    submit.textContent = '저장 중…';
    try {
      await save(values, previous.id);
      if (ctx.signal.aborted) return;
      dialog.close();
      ctx.toast('저장했습니다.');
      refresh();
    } catch (error) {
      if (ctx.signal.aborted) return;
      if (error.status === 409) {
        problem.textContent = '다른 화면에서 기록이 변경됐습니다. 최신 값을 확인한 뒤 다시 수정하세요.';
        cancel.textContent = '최신 기록 불러오기';
        cancel.addEventListener('click', () => refresh());
      } else {
        problem.textContent = error.message;
        submit.disabled = false;
      }
    } finally {
      fields.disabled = cancel.disabled = false;
      submit.textContent = '저장';
    }
  };
}

function monthLabel(token) {
  if (token === 'undated') return '날짜 미확인';
  const [year, month] = token.split('-');
  return `${year}년 ${Number(month)}월`;
}

function monthPicker(data, selectPage) {
  const bar = element('div', null, 'record-actions');
  const month = field(bar, '작업 월', 'month', 'select', data.months.map(m => [m, monthLabel(m)]));
  month.value = data.selected_month;
  month.onchange = () => selectPage(month.value, 1);
  if (data.page_count > 1) {
    const previous = button('이전', () => selectPage(month.value, data.page - 1));
    const next = button('다음', () => selectPage(month.value, data.page + 1));
    previous.disabled = data.page <= 1;
    next.disabled = data.page >= data.page_count;
    bar.append(previous, element('span', `${data.page} / ${data.page_count}`), next);
  }
  return bar;
}

function viewCard(card, records, editRecord) {
  const panel = element('section', null, 'record-card');
  const heading = element('div', null, 'record-heading');
  heading.append(element('h2', card.title));
  if (card.tone) panel.dataset.tone = card.tone;
  if (card.status) heading.append(element('span', card.status));
  panel.append(heading);
  const list = element('dl');
  for (const row of card.rows) {
    const value = element('dd', row.value);
    const record = records.get(row.record_id);
    if (record) {
      const edit = button('수정', () => editRecord(record));
      edit.setAttribute('aria-label', `${record.part} ${row.label} 기록 수정`);
      value.append(edit);
    }
    list.append(element('dt', row.label), value);
  }
  if (list.children.length) panel.append(list);
  for (const note of card.notes) panel.append(element('p', note, 'muted'));
  return panel;
}

export function mountRecords(root, section, ctx) {
  const status = element('p', '불러오는 중…', 'record-error');
  status.setAttribute('role', 'status');
  const body = element('div', null, 'stack');
  root.replaceChildren(status, body);
  let month, lastRead, previousData;
  let page = 1;
  let serial = 0;
  let timer;
  ctx.signal.addEventListener('abort', () => {
    clearTimeout(timer);
    root.querySelector('dialog')?.close();
  }, {once: true});

  function edit(title, populate, save) {
    editor(title, populate, save, ctx, load, root);
  }

  function registerSpool() {
    edit('스풀 등록', spoolFields, async (fields, request_id) => {
      if (!Object.values(fields).some(value => value !== null)) throw Error('스풀 정보를 입력하세요.');
      if (fields.remaining_g !== null) fields.remaining_source = '사용자 입력';
      const result = await ctx.post('/api/v1/spools', {fields, request_id});
      if (!result.spool_id) throw Error('스풀 등록 결과를 확인할 수 없습니다.');
    });
  }

  function editHours(data) {
    edit('장비 사용시간', parent => hoursFields(parent, data), async fields => {
      if (!fields.source) throw Error('시간 출처를 입력하세요.');
      const result = await ctx.post('/api/v1/maintenance/hours', {...fields, expected_id: data.baseline?.id ?? null});
      if (!result.baseline?.id) throw Error('사용시간 저장 결과를 확인할 수 없습니다.');
    });
  }

  function editRecord(record) {
    const title = record ? '정비 기록 수정' : '정비 기록 추가';
    edit(title, parent => recordFields(parent, record), async (fields, request_id) => {
      if (!fields.part) throw Error('부품명을 입력하세요.');
      if (!fields.performed_on && fields.hours_at === null) throw Error('작업일 또는 당시 누적 사용시간을 입력하세요.');
      let result;
      if (record) {
        const changes = Object.entries(fields).filter(([key, value]) => value !== (record[key] ?? null));
        if (!changes.length) throw Error('변경한 내용이 없습니다.');
        result = await ctx.post('/api/v1/maintenance/records/edit', {
          maintenance_id: record.id, expected_revision: record.revision, fields: Object.fromEntries(changes),
        });
      } else {
        result = await ctx.post('/api/v1/maintenance/records', {fields, request_id});
      }
      if (!result.maintenance_id) throw Error('정비 기록 저장 결과를 확인할 수 없습니다.');
    });
  }

  async function saveSupply(values) {
    if (ctx.signal.aborted) return;
    const result = await ctx.post('/api/v1/supplies', values);
    if (ctx.signal.aborted) return;
    if (!result.saved) throw Error('저장 결과를 확인할 수 없습니다.');
    ctx.toast('저장했습니다.');
    load();
  }

  function render(data, supplies) {
    const records = new Map((data.maintenance_records ?? []).map(record => [record.id, record]));
    const cards = data.cards.map(card => viewCard(card, records, editRecord));
    const content = document.createDocumentFragment();
    if (section === 'jobs' && data.months?.length) {
      content.append(monthPicker(data, (selected, index) => {
        month = selected;
        page = index;
        body.replaceChildren();
        previousData = lastRead = null;
        status.textContent = '작업 기록을 불러오는 중…';
        load();
      }));
    }
    if (section === 'materials') content.append(button('스풀 등록', registerSpool, 'primary'));
    if (section === 'maintenance') {
      if (cards.length) content.append(cards.shift());
      const bar = element('div', null, 'record-actions');
      if (Object.hasOwn(data, 'baseline')) {
        bar.append(button(data.baseline ? '사용시간 수정' : '사용시간 입력', () => editHours(data)));
      }
      if (data.maintenance_records) bar.append(button('정비 기록 추가', () => editRecord(null), 'primary'));
      content.append(bar);
      if (bar.children.length < 2) content.append(element('p', '정비 편집을 위해 서버를 업데이트하세요.', 'muted'));
    }
    if (supplies) {
      const panel = element('div');
      panel.id = 'supply-panel';
      renderSupplies(panel, supplies, section, saveSupply);
      content.append(panel);
    }
    if (cards.length) {
      const list = element('div', null, 'grid');
      list.append(...cards);
      content.append(list);
    }
    if (!content.children.length) content.append(element('p', '표시할 데이터가 없습니다.', 'muted'));
    body.replaceChildren(content);
  }

  function editing() {
    return root.querySelector('dialog[open], details[open]') || body.contains(document.activeElement);
  }

  async function load(background = false) {
    clearTimeout(timer);
    const current = ++serial;
    try {
      if (ctx.signal.aborted || (background && (document.hidden || editing()))) return;
      const query = month ? `?month=${encodeURIComponent(month)}&page=${page}` : '';
      const requests = [ctx.get(`/api/v1/views/${section}${query}`)];
      if (section === 'materials' || section === 'maintenance') {
        requests.push(ctx.get('/api/v1/supplies/' + section));
      }
      const [view, supplies] = await Promise.allSettled(requests);
      if (ctx.signal.aborted || serial !== current) return;
      if (view.status === 'rejected') throw view.reason;
      if ([401, 403].includes(supplies?.reason?.status)) throw supplies.reason;
      if (background && editing()) return;
      const data = view.value;
      if (data.section !== section || data.version !== 1 || !Array.isArray(data.cards)) {
        throw Error('서버에서 받은 화면 데이터를 확인할 수 없습니다.');
      }
      const fingerprint = JSON.stringify([data, supplies?.value]);
      if (!background || fingerprint !== previousData) render(data, supplies?.value);
      previousData = fingerprint;
      lastRead = new Date().toLocaleTimeString('ko-KR');
      status.textContent = supplies?.status === 'rejected'
        ? '추가 정보를 불러오지 못했습니다. ' + supplies.reason.message : '';
    } catch (error) {
      if (ctx.signal.aborted || serial !== current) return;
      if ([401, 403].includes(error.status)) {
        root.querySelector('dialog')?.close();
        body.replaceChildren();
        previousData = lastRead = null;
      }
      status.textContent = error.message + (lastRead ? ' · 마지막 조회 ' + lastRead : '');
    } finally {
      if (!ctx.signal.aborted && serial === current) timer = setTimeout(() => load(true), 10000);
    }
  }

  return load();
}
