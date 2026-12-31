import './style.css';

const app = document.querySelector('#app');
let page = 'Чат', currentClient, currentConversation;
const pages = ['Чат','Системный промпт','Каталог и знания','Клиенты и лиды','Календарь','Аналитика и отладка'];
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sameId = (a,b) => a != null && b != null && String(a) === String(b);
function el(html){app.innerHTML=html;}
async function api(path,method='GET',body){const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const data=await r.json();if(!r.ok)throw Error(data.error||'Ошибка запроса');return data;}
async function list(name,params=''){return api('list/'+name+params);}
async function save(name,body){return api('save/'+name,'POST',body);}
function shell(content){el(`<div class="layout"><aside><h1>🇪🇸 Hola Claro</h1>${pages.map(p=>`<button data-page="${esc(p)}" class="${p===page?'active':''}">${esc(p)}</button>`).join('')}</aside><main><header><h2>${esc(page)}</h2>${page==='Чат'?'<button class="danger" id="ask-admin">Задать вопрос администратору</button>':''}</header><div id="content">${content}</div></main></div>`);document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{page=b.dataset.page;render()});}
function error(e){const c=document.querySelector('#content');if(c)c.insertAdjacentHTML('afterbegin',`<p class="error">${esc(e.message)}</p>`);}
async function render(){shell('<p class="muted">Загрузка…</p>');try{if(page==='Чат')await chat();else if(page==='Системный промпт')await prompts();else if(page==='Каталог и знания')await catalog();else if(page==='Клиенты и лиды')await clients();else if(page==='Календарь')await calendar();else await diagnostics();}catch(e){error(e)}}
async function chat(){const [clients,conversations,config]=await Promise.all([list('clients'),list('conversations'),api('config')]);if(!currentClient)currentClient=clients[0]?.id;if(!currentConversation||!conversations.some(c=>sameId(c.id,currentConversation)&&sameId(c.client_id,currentClient)))currentConversation=conversations.find(c=>sameId(c.client_id,currentClient))?.id;const msgs=currentConversation?await list('messages','?conversation_id='+currentConversation):[];document.querySelector('#content').innerHTML=`<div class="card"><div class="row"><select id="client-select">${clients.map(c=>`<option value="${c.id}" ${sameId(c.id,currentClient)?'selected':''}>${esc(c.display_name||'Клиент '+c.id)}</option>`).join('')}</select><select id="conversation-select">${conversations.filter(c=>sameId(c.client_id,currentClient)).map(c=>`<option value="${c.id}" ${sameId(c.id,currentConversation)?'selected':''}>${esc(c.title||'Беседа '+c.id)}</option>`).join('')}</select></div><div class="messages">${msgs.map(m=>`<div class="message ${m.role==='user'?'user':''}">${esc(m.content)}</div>`).join('')}</div><form id="chat-form"><label>Сообщение</label><div class="row"><input name="message" placeholder="Напишите сообщение консультанту" style="flex:1" ${config.llmConfigured?'':'disabled'}><button ${config.llmConfigured?'':'disabled'}>Отправить</button></div></form>${config.llmConfigured?'':'<p class="muted">Для чата задайте LLM-переменные в Vercel.</p>'}</div>`;document.querySelector('#client-select').onchange=e=>{currentClient=e.target.value;currentConversation=null;chat()};document.querySelector('#conversation-select').onchange=e=>{currentConversation=e.target.value;chat()};document.querySelector('#chat-form').onsubmit=async e=>{e.preventDefault();const input=e.target.elements.message;const value=input.value.trim();if(!value||!currentConversation)return;input.disabled=true;try{await api('chat','POST',{conversation_id:currentConversation,message:value});await chat()}catch(err){error(err);input.disabled=false}};setupAdminQuestion();}
async function prompts(){const rows=await list('prompt_versions');const active=rows.find(r=>r.is_active);document.querySelector('#content').innerHTML=`<div class="card"><h3>Активная версия: ${esc(active?.version_no||'нет')}</h3><textarea id="prompt-content" style="min-height:340px">${esc(active?.content||'')}</textarea><p><button id="save-prompt">Сохранить новую версию</button></p></div><div class="card"><h3>История</h3>${rows.map(r=>`<div class="item">Версия ${r.version_no} · ${esc(r.title)} ${r.is_active?'(активная)':''}</div>`).join('')}</div>`;document.querySelector('#save-prompt').onclick=async()=>{try{const content=document.querySelector('#prompt-content').value;await save('prompt_versions',{version_no:Math.max(0,...rows.map(r=>Number(r.version_no)))+1,title:'Версия из веб-интерфейса',content,created_at:new Date().toISOString(),is_active:0});prompts()}catch(e){error(e)}};}
async function catalog(){const [courses,docs]=await Promise.all([list('courses'),list('knowledge_documents')]);document.querySelector('#content').innerHTML=`<div class="card"><h3>Курсы</h3>${courses.map(c=>`<div class="item"><strong>${esc(c.code)} · ${esc(c.title)}</strong><p>${esc(c.description||c.short_description)}</p><small>${esc(c.price_amount)} ${esc(c.price_currency)} · ${c.is_active?'Активен':'Отключён'}</small></div>`).join('')}</div><div class="card"><h3>Материалы</h3>${docs.length?docs.map(d=>`<div class="item">${esc(d.filename)} · ${d.is_approved?'Подтверждён':'Не подтверждён'}</div>`).join(''):'Материалов пока нет'}</div>`;}
async function clients(){const [clients,leads]=await Promise.all([list('clients'),list('leads')]);document.querySelector('#content').innerHTML=`<div class="card"><h3>Новый клиент</h3><form id="new-client" class="row"><input name="display_name" placeholder="Имя" required><input name="email" placeholder="Email" type="email"><input name="phone" placeholder="Телефон"><button>Добавить</button></form></div><div class="card"><h3>Клиенты</h3>${clients.map(c=>`<div class="item"><strong>${esc(c.display_name||'Клиент '+c.id)}</strong><p>${esc(c.email)} ${esc(c.phone)}</p><button class="secondary" data-client="${c.id}">Открыть чат</button></div>`).join('')}</div><div class="card"><h3>Лиды</h3>${leads.map(l=>`<div class="item">#${l.id} · клиент ${l.client_id} · ${esc(l.goal)} · ${esc(l.status)}</div>`).join('')||'Лидов пока нет'}</div>`;document.querySelector('#new-client').onsubmit=async e=>{e.preventDefault();try{const f=Object.fromEntries(new FormData(e.target));await save('clients',{...f,created_at:new Date().toISOString(),updated_at:new Date().toISOString(),contact_confirmed:0});clients()}catch(err){error(err)}};document.querySelectorAll('[data-client]').forEach(b=>b.onclick=()=>{currentClient=b.dataset.client;currentConversation=null;page='Чат';render()});}
async function calendar(){const [slots,bookings]=await Promise.all([list('calendar_slots'),list('bookings')]);document.querySelector('#content').innerHTML=`<div class="card"><h3>Подтверждённые записи</h3>${bookings.map(b=>`<div class="item">${esc(b.start_utc)} · ${esc(b.status)} · клиент ${b.client_id}</div>`).join('')||'Записей пока нет'}</div><div class="card"><h3>Ближайшие слоты</h3>${slots.filter(s=>new Date(s.start_utc)>new Date()).slice(0,30).map(s=>`<div class="item">${esc(s.start_utc)} — ${esc(s.end_utc)}</div>`).join('')||'Доступных слотов нет'}</div>`;}
async function diagnostics(){const [requests,events]=await Promise.all([list('llm_requests'),list('conversation_events')]);document.querySelector('#content').innerHTML=`<div class="grid"><div class="card"><h3>LLM-запросы</h3>${requests.slice(0,40).map(r=>`<div class="item">#${r.id} · ${esc(r.status)} · ${esc(r.model)} · ${esc(r.duration_ms)} мс</div>`).join('')}</div><div class="card"><h3>События</h3>${events.slice(0,40).map(e=>`<div class="item">${esc(e.created_at)} · ${esc(e.event_type)}</div>`).join('')}</div></div>`;}
function setupAdminQuestion() {
  const button = document.querySelector('#ask-admin');
  document.querySelector('.admin-question-dialog')?.remove();
  const dialog = document.createElement('dialog');
  dialog.className = 'admin-question-dialog';
  dialog.innerHTML = `<form id="admin-question-form"><h3>Вопрос администратору</h3><label for="admin-question-text">Ваш вопрос</label><textarea id="admin-question-text" name="question" maxlength="5000" required placeholder="Напишите вопрос, не связанный с курсами"></textarea><p id="admin-question-error" class="error" role="alert" hidden></p><div class="row"><button type="button" class="secondary" id="admin-question-cancel">Отмена</button><button type="submit">Отправить вопрос</button></div></form>`;
  document.querySelector('main').append(dialog);
  button.onclick = () => dialog.showModal();
  dialog.querySelector('#admin-question-cancel').onclick = () => dialog.close();
  dialog.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('[type="submit"]');
    const errorMessage = form.querySelector('#admin-question-error');
    errorMessage.hidden = true;
    submit.disabled = true;
    try {
      await api('admin-question', 'POST', { client_id: currentClient, question: form.elements.question.value });
      dialog.close();
      form.reset();
      const confirmation = document.createElement('p');
      confirmation.className = 'success';
      confirmation.textContent = 'Вопрос отправлен администратору.';
      document.querySelector('#content').prepend(confirmation);
    } catch (error) {
      errorMessage.textContent = error.message;
      errorMessage.hidden = false;
    } finally {
      submit.disabled = false;
    }
  };
}
render();
