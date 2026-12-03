(() => {
  'use strict';
  const library = document.getElementById('rpHome');
  if (library) {
    const search = library.querySelector('#rpLibrarySearch');
    search.addEventListener('input', () => {
      let count = 0;
      for (const group of library.querySelectorAll('[data-group]')) {
        let visible = 0;
        for (const item of group.querySelectorAll('[data-report]')) {
          const match = item.dataset.report.includes(search.value.trim().toLowerCase());
          item.hidden = !match; if (match) visible++;
        }
        group.hidden = visible === 0; count += visible;
      }
      library.querySelector('#rpNoReports').hidden = count !== 0;
    });
  }
  const root = document.getElementById('rpDetail');
  if (!root || !document.getElementById('rpSchema') || root.dataset.initialized) return;
  root.dataset.initialized = 'true';
  const $ = id => root.querySelector('#' + id);
  const fields = JSON.parse($('rpSchema').textContent), columns = JSON.parse($('rpColumns').textContent);
  const form = $('rpFilters'), body = $('rpBody'), table = $('rpTable'), state = $('rpState');
  table.dataset.wide = String(columns.length >= 8);
  let controller = null, generation = 0, cursor = '', hasMore = true, loading = false, failed = false, seen = new Set(), applied = new URLSearchParams(), observer = null, toastTimer;
  const el = (tag, props = {}, text = '') => { const x = document.createElement(tag); Object.assign(x,props); if (text) x.textContent = text; return x; };
  const toast = (text, error = false) => { const node = $('rpToast'); node.textContent = text; node.dataset.error = String(error); node.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => node.hidden = true, 5000); };
  const initial = new URLSearchParams(location.search);
  const lookupControls = [];
  async function json(url, signal) {
    const res = await fetch(url, {signal, credentials:'same-origin', headers:{Accept:'application/json'}});
    if (!res.ok) { let data; try { data = await res.json(); } catch (_) {} throw new Error(data?.error || `Request failed (${res.status}).`); }
    return res.json();
  }
  function buildLookup(field, wrapper, inputId) {
    const hidden = el('input',{type:'hidden',name:field.name});
    const line = el('div',{className:'rp-lookup'});
    const input = el('input',{id:inputId,type:'search',placeholder:'Search or select…',autocomplete:'off'});
    input.setAttribute('aria-autocomplete','list'); input.setAttribute('aria-expanded','false');
    const list = el('div',{className:'rp-suggestions',hidden:true}); list.id = inputId+'-options'; input.setAttribute('aria-controls',list.id);
    const clear = el('button',{className:'rp-btn',type:'button'},'×'); clear.setAttribute('aria-label','Clear '+field.label);
    let timer, activeRequest, version = 0;
    function hide() { list.hidden = true; input.setAttribute('aria-expanded','false'); }
    function reset() { clearTimeout(timer); activeRequest?.abort(); version++; hidden.value=''; input.value=''; hide(); }
    lookupControls.push(reset);
    async function find() {
      activeRequest?.abort(); activeRequest = new AbortController(); const current = ++version;
      list.replaceChildren(el('p',{},'Searching…')); list.hidden = false; input.setAttribute('aria-expanded','true');
      try {
        const u = new URL(root.dataset.lookup.replace('/FIELD/','/'+field.name+'/'),location.origin); u.searchParams.set('q',input.value);
        const data = await json(u,activeRequest.signal); if (current !== version) return;
        list.replaceChildren();
        if (!data.items.length) list.append(el('p',{},'No matches.'));
        for (const item of data.items) {
          const option = el('button',{type:'button'},item.label); option.addEventListener('click',() => { hidden.value=String(item.id); input.value=item.label; hide(); input.focus({preventScroll:true}); hide(); }); list.append(option);
        }
      } catch (err) { if(err.name!=='AbortError' && current===version) list.replaceChildren(el('p',{},err.message)); }
    }
    input.addEventListener('input',()=>{hidden.value=''; clearTimeout(timer); activeRequest?.abort(); version++; timer=setTimeout(find,240);});
    input.addEventListener('focus',()=>{if (!hidden.value) find();});
    input.addEventListener('keydown',e=>{if(e.key==='Escape') hide(); if(e.key==='ArrowDown'){e.preventDefault();list.querySelector('button')?.focus();}});
    wrapper.addEventListener('focusout',e=>{if(!wrapper.contains(e.relatedTarget)) hide();});
    clear.addEventListener('click',reset);
    // Keep a selected URL filter usable when reopening a report; the server validates it.
    if (initial.get(field.name)) { hidden.value = initial.get(field.name); input.value = 'Selected ID: '+hidden.value; }
    input.dataset.lookup = field.name;
    line.append(input,clear); wrapper.append(hidden,line,list);
  }
  for (const field of fields) {
    const wrapper = el('div',{className:'rp-field'}), id='rp-field-'+field.name;
    const label = el('label',{htmlFor:id},field.label); wrapper.append(label);
    if(field.kind==='lookup') buildLookup(field,wrapper,id);
    else if(field.kind==='select') {
      const node=el('select',{name:field.name,id}); for(const [value,label] of field.choices) node.append(el('option',{value},label)); node.value=initial.get(field.name)||''; wrapper.append(node);
    } else { const node=el('input',{type:field.kind==='date'?'date':'search',name:field.name,id,autocomplete:'off',value:initial.get(field.name)||''}); if(field.kind!=='date')node.placeholder=field.name==='q'?'Search records…':'All'; wrapper.append(node); }
    $('rpFields').append(wrapper);
  }
  function setBusy(busy) { loading=busy; $('rpResults').setAttribute('aria-busy',String(busy)); $('rpLoad').hidden=busy||!hasMore||failed; $('rpRetry').hidden=!failed||busy; }
  function skeleton() {
    body.replaceChildren(); const frag=document.createDocumentFragment();
    for(let i=0;i<4;i++){const row=el('tr');for(const c of columns){const td=el('td');td.dataset.label=c;td.append(el('span',{className:'rp-skeleton'}));row.append(td);}frag.append(row);} body.append(frag);
  }
  function rowElement(record){const tr=el('tr'); record.cells.forEach((value,i)=>{const td=el('td',{},value===''?'—':String(value));td.dataset.label=columns[i]||'';tr.append(td);});return tr;}
  function filterParams() { const params=new URLSearchParams(); params.set('variant',root.dataset.variant); for(const [k,v] of new FormData(form)){if(String(v).trim())params.set(k,String(v).trim());} return params; }
  function validInputs() {
    for(const input of form.querySelectorAll('[data-lookup]')){const hidden=form.elements.namedItem(input.dataset.lookup);if(input.value.trim()&&!hidden.value){toast('Select a matching '+input.dataset.lookup+' from the list.',true);input.focus();return false;}}
    const start=form.elements.namedItem('from_date')?.value,end=form.elements.namedItem('to_date')?.value;
    if(start&&end&&start>end){toast('To date must be on or after from date.',true);return false;}return true;
  }
  function restart(){
    if(!validInputs())return; controller?.abort(); generation++; cursor=''; hasMore=true; failed=false; loading=false; seen=new Set(); applied=filterParams(); skeleton(); state.textContent=''; $('rpSummary').textContent='Loading records…'; load();
  }
  async function load(){
    if(loading||!hasMore||failed)return; const current=generation; const first=!cursor&&seen.size===0; setBusy(true); state.textContent=first?'':'Loading more records…'; controller=new AbortController();
    try{
      const url=new URL(root.dataset.endpoint,location.origin);url.search=applied.toString();if(cursor)url.searchParams.set('cursor',cursor);
      const data=await json(url,controller.signal);if(current!==generation)return;
      if(first)body.replaceChildren();const fragment=document.createDocumentFragment();
      for(const row of data.rows){if(seen.has(row.id))continue;seen.add(row.id);fragment.append(rowElement(row));}body.append(fragment);
      cursor=data.next_cursor||'';hasMore=Boolean(data.has_more&&cursor);$('rpSummary').textContent=`${seen.size.toLocaleString()} records loaded`;
      state.textContent=seen.size===0?'No matching records. Try different filters.':hasMore?'Scroll for more records.':'All matching records loaded.';
      $('rpTableWrap').hidden=seen.size===0;
    }catch(err){if(err.name==='AbortError'||current!==generation)return;failed=true;if(first){body.replaceChildren();$('rpTableWrap').hidden=true;}$('rpSummary').textContent=seen.size?`${seen.size} records loaded`:'Unable to load report';state.textContent=err.message;}
    finally{if(current===generation){setBusy(false);if(hasMore&&!failed){const rect=$('rpSentinel').getBoundingClientRect();if(rect.top<window.innerHeight+120)requestAnimationFrame(load);}}}
  }
  form.addEventListener('submit',e=>{e.preventDefault();if(validInputs()){$('rpTableWrap').hidden=false;restart();}});
  $('rpReset').addEventListener('click',()=>{form.reset();for(const control of lookupControls)control();for(const node of form.querySelectorAll('input:not([type=hidden]),select'))node.value='';$('rpTableWrap').hidden=false;restart();});
  $('rpRetry').addEventListener('click',()=>{failed=false;if(!seen.size){$('rpTableWrap').hidden=false;skeleton();}load();});
  $('rpLoad').addEventListener('click',load);
  if('IntersectionObserver' in window){observer=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting))load();},{rootMargin:'160px'});observer.observe($('rpSentinel'));}
  async function download(format,button){
    if(button.disabled)return;button.disabled=true;const old=button.textContent;button.textContent='Preparing…';
    try{const url=new URL(format==='xlsx'?root.dataset.xlsx:root.dataset.pdf,location.origin);url.search=applied.toString();const response=await fetch(url,{credentials:'same-origin'});if(!response.ok){let data;try{data=await response.json();}catch(_){}throw new Error(data?.error||`Export failed (${response.status}).`);}const blob=await response.blob();const expected=format==='xlsx'?'spreadsheetml':'application/pdf';if(!blob.type.includes(expected))throw new Error('Unexpected export response. Sign in again if needed.');const link=el('a',{href:URL.createObjectURL(blob),download:(response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||`report.${format}`)});document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);toast('Report downloaded.');}catch(err){toast(err.message,true);}finally{button.disabled=false;button.textContent=old;}
  }
  $('rpExcel').addEventListener('click',()=>download('xlsx',$('rpExcel')));$('rpPdf').addEventListener('click',()=>download('pdf',$('rpPdf')));
  $('rpPrint').addEventListener('click',()=>{if(hasMore){toast('Print includes loaded records only. Use PDF export for all matching records.');return;}if(seen.size)window.print();else toast('No records to print.');});
  window.addEventListener('pagehide',()=>{controller?.abort();observer?.disconnect();});
  restart();
})();
