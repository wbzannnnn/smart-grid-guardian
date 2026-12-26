// Progressive enhancement. The existing sidebar is the only source of destinations.
(() => {
  const root = document.querySelector('.stApp');
  if (!root || root.dataset.gridShortcuts) return;
  root.dataset.gridShortcuts = 'true';
  const sidebar = '[data-testid="stSidebar"]';
  const nav = sidebar + ' [class*="st-key-nav_"] button';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');

  function openPicker() {
    const buttons = Array.from(root.querySelectorAll(nav)).filter(btn => !btn.disabled);
    if (!buttons.length || document.querySelector('dialog[open]')) return;
    const popup = document.createElement('dialog');
    popup.className = 'grid-picker';
    popup.setAttribute('aria-label', '快速跳转');
    const head = document.createElement('div');
    head.className = 'picker-head';
    const input = document.createElement('input');
    input.type = 'search';
    input.autocomplete = 'off';
    input.placeholder = '搜索工作台页面…';
    input.setAttribute('role','combobox');
    input.setAttribute('aria-label','搜索页面');
    input.setAttribute('aria-autocomplete','list');
    input.setAttribute('aria-controls','grid-options');
    input.setAttribute('aria-expanded','true');
    const close = document.createElement('button');
    close.type = 'button';
    close.setAttribute('aria-label','关闭');
    close.textContent = 'Esc';
    head.append(input, close);
    const list = document.createElement('div');
    list.id = 'grid-options';
    list.setAttribute('role','listbox');
    list.setAttribute('aria-label','可用页面');
    const hint = document.createElement('div');
    hint.className = 'picker-hint';
    hint.textContent = '↑ ↓ 选择　 Enter 跳转';
    popup.append(head, list, hint);
    let selected = 0;
    let choices = [];
    const pages = buttons.map(btn => ({
      label: btn.querySelector('p')?.textContent.trim() || btn.textContent.trim(),
      go: () => { popup.close(); if (btn.isConnected) btn.click(); },
    }));

    function select(i) {
      if (!choices.length) return;
      selected = (i + choices.length) % choices.length;
      Array.from(list.children).forEach((option, index) =>
        option.setAttribute('aria-selected', String(index === selected)));
      const item = list.children[selected];
      input.setAttribute('aria-activedescendant', item.id);
      item.scrollIntoView({block: 'nearest'});
    }
    function filter() {
      const query = input.value.trim().toLowerCase();
      choices = pages.filter(page => page.label.toLowerCase().includes(query));
      list.replaceChildren();
      input.removeAttribute('aria-activedescendant');
      choices.forEach((entry, index) => {
        const option = document.createElement('button');
        option.type = 'button';
        option.setAttribute('role', 'option');
        option.tabIndex = -1;
        option.id = 'grid-option-' + index;
        option.textContent = entry.label;
        option.addEventListener('click', entry.go);
        list.append(option);
      });
      if (choices.length) select(0);
      else list.textContent = '没有匹配的页面';
    }
    close.onclick = () => popup.close();
    popup.addEventListener('close', () => popup.remove(), {once:true});
    popup.addEventListener('click', e => { if (e.target === popup) popup.close(); });
    input.addEventListener('input', filter);
    input.addEventListener('keydown', e => {
      if (e.isComposing) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        select(selected + (e.key === 'ArrowDown' ? 1 : -1));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        choices[selected]?.go();
      }
    });
    document.body.append(popup);
    popup.showModal();
    filter();
    input.focus();
  }

  root.addEventListener('click', e => {
    // A large click target for a record, while its native action stays keyboard accessible.
    const record = e.target.closest('.recent-line');
    if (record && !window.getSelection()?.toString()) {
      record.closest('[data-testid="stHorizontalBlock"]')?.querySelector('button:not(:disabled)')?.click();
    }
    if (e.target.closest('.jump-button')) openPicker();
    if (e.target.closest(nav) && root.querySelector(sidebar + '[aria-expanded=true]') && matchMedia('(max-width: 768px)').matches) {
      const close = root.querySelector('[data-testid="stSidebarCollapseButton"] button');
      if (close) requestAnimationFrame(() => close.click());
    }
  });
  document.addEventListener('keydown', e => {
    if (e.isComposing || !(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== 'k') return;
    if (!root.isConnected || !root.querySelector('.workspace-topbar') || !root.querySelector(nav)) return;
    e.preventDefault();
    const active = document.querySelector('dialog.grid-picker[open]');
    if (active) active.close();
    else openPicker();
  });

  // Change scroll position only on actual navigation or a newly produced report.
  const main = root.querySelector('[data-testid="stMain"]');
  if (!main) return;
  let previous = '';
  let frame = 0;
  function sync() {
    frame = 0;
    const view = main.querySelector('[class*="st-key-view-"]');
    if (!view) {
      previous = '';
      document.querySelector('dialog.grid-picker[open]')?.close();
      return;
    }
    const key = Array.from(view.classList).find(name => name.startsWith('st-key-view-'));
    const result = view.querySelector('.review-outcome');
    if (view.classList.contains('st-key-view-fact_check') && view.querySelector('.checking')) {
      main.scrollTop = 0;
      return;
    }
    const destination = key + '/' + (result?.dataset.result || '');
    if (destination === previous) return;
    previous = destination;
    root.toggleAttribute('data-changing-view', root.dataset.testScriptState === 'running');
    main.scrollTop = 0;
    if (!reduced.matches && view.animate) {
      view.animate([{opacity:.55,transform:'translateY(7px)'},{opacity:1,transform:'translateY(0)'}],
        {duration:215,easing:'cubic-bezier(.18,.75,.28,1)'});
    }
  }
  // During a route change, Streamlit can temporarily lay out stale controls in the new columns.
  const finish = new MutationObserver(() => {
    if (root.dataset.testScriptState !== 'running') root.removeAttribute('data-changing-view');
  });
  finish.observe(root, {attributes:true, attributeFilter:['data-test-script-state']});

  const observer = new MutationObserver(() => {
    if (!frame) frame = requestAnimationFrame(sync);
  });
  observer.observe(main, {childList:true,subtree:true,attributes:true,attributeFilter:['data-result','class']});
  sync();
})();
