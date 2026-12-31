# Веб-версия для Vercel

Исходная локальная версия Streamlit остаётся в `app.py`. Веб-версия собирается Vite из `web/`, а API работает в Vercel Functions (`api/index.js`). Данные веб-версии читаются из существующей схемы `ai_sales` Supabase через серверное соединение Postgres. Веб-интерфейс проверяет Supabase Auth, а API дополнительно проверяет, что ID пользователя совпадает с `OWNER_USER_ID`.

## Настройка переменных в Vercel

Откройте Vercel → проект → Settings → Environment Variables. Для Production добавьте:

| Имя | Где получить | Доступ |
| --- | --- | --- |
| `VITE_SUPABASE_URL` | Supabase → Project Settings → API → Project URL | публичный |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Supabase → Project Settings → API Keys → publishable key | публичный |
| `SUPABASE_URL` | тот же Project URL | серверный |
| `SUPABASE_PUBLISHABLE_KEY` | тот же publishable key | серверный |
| `OWNER_USER_ID` | Supabase → Authentication → Users → UID владельца | серверный |
| `DATABASE_URL` | Supabase → Connect → URI / Session pooler, включая пароль базы | **секретный** |
| `LLM_BASE_URL` | URL OpenAI-compatible API | серверный |
| `LLM_API_KEY` | ключ LLM-провайдера | **секретный** |
| `LLM_MODEL` | идентификатор модели | серверный |

Создайте пользователя владельца в Supabase Authentication и используйте его UID для `OWNER_USER_ID`. Не добавляйте пароль БД или LLM-ключ в GitHub. После изменения переменных выполните Redeploy последнего деплоя. При использовании Vercel Git integration следующие коммиты в `main` развернутся автоматически.

## Ограничения текущей веб-версии

Веб-интерфейс содержит просмотр каталога, клиентов, лидов, слотов, диагностики, историю чата, создание клиента и новую версию промпта. Для чата требуется настройка LLM. Сложные локальные сценарии Streamlit (загрузка документов, Google OAuth и подтверждение записи) пока остаются только в локальной версии и требуют отдельной серверной реализации для Vercel. Не используйте веб-версию для этих операций до их переноса.
