import pg from 'pg';

const { Pool } = pg;
let pool;
const tables = new Set(['courses','clients','client_facts','conversations','messages','prompt_versions','knowledge_documents','leads','calendar_slots','bookings','app_settings','conversation_state','conversation_events','llm_requests']);
const writable = new Set(['courses','clients','prompt_versions','knowledge_documents','leads','calendar_slots','app_settings']);
const quote = value => '"' + value.replaceAll('"','""') + '"';
const json = (res, status, body) => { res.status(status).setHeader('Content-Type','application/json; charset=utf-8').end(JSON.stringify(body)); };
function db() {
  if (!process.env.DATABASE_URL) throw new Error('DATABASE_URL не настроен');
  if (!process.env.DATABASE_CA_CERT) throw new Error('DATABASE_CA_CERT не настроен');
  return pool ??= new Pool({ connectionString: process.env.DATABASE_URL, ssl: { ca: process.env.DATABASE_CA_CERT, rejectUnauthorized: true }, max: 2 });
}
async function list(table, params) {
  if (!tables.has(table)) throw new Error('Неизвестная таблица');
  let where = ''; const values = [];
  for (const [key, val] of Object.entries(params)) {
    if (!['client_id','conversation_id','id','is_active','is_approved'].includes(key)) continue;
    values.push(val); where += (where ? ' AND ' : ' WHERE ') + `${quote(key)} = $${values.length}`;
  }
  const order = table === 'messages' ? 'id ASC' : table === 'calendar_slots' ? 'start_utc ASC' : table === 'conversation_state' ? 'conversation_id DESC' : 'id DESC';
  const sort = table === 'app_settings' ? 'key ASC' : order;
  const result = await db().query(`SELECT * FROM ai_sales.${quote(table)}${where} ORDER BY ${sort} LIMIT 300`, values);
  return result.rows;
}
async function save(table, body) {
  if (!writable.has(table) || !body || typeof body !== 'object' || Array.isArray(body)) throw new Error('Недопустимые данные');
  const cols = await db().query('SELECT column_name FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2', ['ai_sales',table]);
  const allowed = new Set(cols.rows.map(r => r.column_name));
  const entries = Object.entries(body).filter(([key]) => allowed.has(key) && key !== 'id');
  if (!entries.length) throw new Error('Нет полей для сохранения');
  let result;
  if (body.id != null) {
    const values = entries.map(([,v]) => v); values.push(body.id);
    result = await db().query(`UPDATE ai_sales.${quote(table)} SET ${entries.map(([k],i)=>`${quote(k)}=$${i+1}`).join(',')} WHERE id=$${values.length} RETURNING *`,values);
  } else {
    const id = await db().query(`SELECT COALESCE(MAX(id),0)+1 AS id FROM ai_sales.${quote(table)}`);
    entries.unshift(['id',id.rows[0].id]);
    result = await db().query(`INSERT INTO ai_sales.${quote(table)} (${entries.map(([k])=>quote(k)).join(',')}) VALUES (${entries.map((_,i)=>`$${i+1}`).join(',')}) RETURNING *`,entries.map(([,v])=>v));
  }
  return result.rows[0] || null;
}
async function chat(body) {
  const conversationId = Number(body.conversation_id);
  const message = String(body.message || '').trim();
  if (!conversationId || !message || message.length > 10000) throw new Error('Введите сообщение');
  const conv = await db().query('SELECT * FROM ai_sales.conversations WHERE id=$1',[conversationId]);
  if (!conv.rows[0]) throw new Error('Беседа не найдена');
  if (!process.env.LLM_API_KEY || !process.env.LLM_BASE_URL || !process.env.LLM_MODEL) throw new Error('LLM не настроена');
  const [prompt,courses,history] = await Promise.all([
    db().query('SELECT content FROM ai_sales.prompt_versions WHERE id=$1',[conv.rows[0].prompt_version_id]),
    db().query('SELECT code,title,description,price_amount,price_currency FROM ai_sales.courses WHERE is_active=1'),
    db().query('SELECT role,content FROM ai_sales.messages WHERE conversation_id=$1 ORDER BY id DESC LIMIT 20',[conversationId]),
  ]);
  const system = `${prompt.rows[0]?.content || ''}\n\nКаталог курсов: ${JSON.stringify(courses.rows)}\nОтвечай строго JSON с полями reply,stage,intent,facts,missing_fields,recommended_course_codes,knowledge_refs,objection_type,events,action,uncertainty_note.`;
  const messages = [{role:'system',content:system},...history.rows.reverse(),{role:'user',content:message}];
  const controller = new AbortController(); const timeout = setTimeout(()=>controller.abort(),45000);
  let response;
  try { response = await fetch(process.env.LLM_BASE_URL.replace(/\/$/,'')+'/chat/completions',{method:'POST',headers:{Authorization:`Bearer ${process.env.LLM_API_KEY}`,'Content-Type':'application/json'},body:JSON.stringify({model:process.env.LLM_MODEL,messages,temperature:.4,response_format:{type:'json_object'}}),signal:controller.signal}); }
  finally { clearTimeout(timeout); }
  if (!response.ok) throw new Error(`LLM API: HTTP ${response.status}`);
  const payload = await response.json();
  let parsed; try { parsed = JSON.parse(payload.choices?.[0]?.message?.content || ''); } catch { throw new Error('Некорректный ответ LLM'); }
  if (typeof parsed.reply !== 'string' || !parsed.reply.trim()) throw new Error('Некорректный ответ LLM');
  const id = await db().query('SELECT COALESCE(MAX(id),0)+1 AS id FROM ai_sales.messages');
  await db().query('INSERT INTO ai_sales.messages(id,conversation_id,role,content,created_at) VALUES($1,$2,$3,$4,now()::text),($5,$2,$6,$7,now()::text)',[id.rows[0].id,conversationId,'user',message,Number(id.rows[0].id)+1,'assistant',parsed.reply]);
  return { reply: parsed.reply, stage: parsed.stage, intent: parsed.intent };
}
export async function submitAdminQuestion(body, query = (sql, values) => db().query(sql, values)) {
  const clientId = Number(body?.client_id);
  const question = typeof body?.question === 'string' ? body.question.trim() : '';
  if (!Number.isSafeInteger(clientId) || clientId <= 0) throw new Error('Выберите клиента');
  if (!question || question.length > 5000) throw new Error('Введите вопрос длиной до 5000 символов');
  const result = await query(
    'INSERT INTO ai_sales.admin_questions (client_id, question) VALUES ($1, $2) RETURNING id',
    [clientId, question],
  );
  return { id: result.rows[0].id };
}
export default async function handler(req,res) {
  try {
    const path = new URL(req.url,'https://local').pathname.replace(/^\/api\/?/,'');
    if (req.method === 'GET' && path === 'health') return json(res,200,{ok:true});
    if (req.method === 'GET' && path === 'config') return json(res,200,{llmConfigured:!!(process.env.LLM_API_KEY&&process.env.LLM_BASE_URL&&process.env.LLM_MODEL)});
    if (req.method === 'GET' && path.startsWith('list/')) return json(res,200,await list(path.slice(5),Object.fromEntries(new URL(req.url,'https://local').searchParams)));
    if (req.method === 'POST' && path.startsWith('save/')) return json(res,200,await save(path.slice(5),req.body));
    if (req.method === 'POST' && path === 'chat') return json(res,200,await chat(req.body));
    if (req.method === 'POST' && path === 'admin-question') return json(res,201,await submitAdminQuestion(req.body));
    return json(res,404,{error:'Маршрут не найден'});
  } catch(error) { return json(res,400,{error:error.message || 'Ошибка'}); }
}
