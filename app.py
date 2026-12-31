from __future__ import annotations

import difflib
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from src.config import load_settings
from src.db import get_connection, initialize_database
from src.repositories.courses import (
    create_course,
    get_course,
    list_courses,
    set_course_active,
    update_course,
    validate_course,
)
from src.repositories.clients import (
    clear_client_facts,
    create_client,
    delete_client,
    get_client,
    list_client_facts,
    list_clients,
    update_client,
)
from src.repositories.leads import list_leads, update_lead_status
from src.repositories.leads import get_or_create_lead
from src.repositories.bookings import list_bookings
from src.repositories.settings import get_calendar_settings, set_setting
from src.repositories.knowledge import (
    create_document,
    find_by_hash,
    list_documents,
    set_document_state,
    sha256_bytes,
)
from src.repositories.prompts import (
    activate_prompt_version,
    create_prompt_version,
    get_active_prompt,
    get_prompt_version,
    list_prompt_versions,
    previous_prompt_version,
)
from src.seed import seed_database
from src.services.prompt_preview import build_prompt_preview
from src.services.chat_service import handle_user_message
from src.services.calendar_service import CalendarError, book_slot, cancel_google_booking, reconcile_pending_google_booking, list_available_slots
from src.services.diagnostics import diagnostics_summary, list_diagnostic_events, list_diagnostic_requests, list_diagnostic_turns
from src.utils.redaction import redact_json_text
from src.services.dialogue import (
    create_client_conversation,
    create_new_demo_conversation,
    ensure_demo_conversation,
    get_conversation,
    list_client_conversations,
    list_messages,
)
from src.utils.parsers import extract_text


st.set_page_config(
    page_title="Hola Claro · AI Sales Agent",
    page_icon="🇪🇸",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def bootstrap() -> tuple[object, dict[str, int]]:
    settings = load_settings()
    initial_connection = initialize_database(settings.db_path)
    try:
        seed_result = seed_database(initial_connection, settings.project_root)
    finally:
        initial_connection.close()
    return settings, seed_result


settings, seed_result = bootstrap()
if "db_connection" not in st.session_state:
    st.session_state["db_connection"] = get_connection(settings.db_path)
connection = st.session_state["db_connection"]


def scalar(sql: str, params: tuple = ()) -> int:
    row = connection.execute(sql, params).fetchone()
    return int(row[0]) if row else 0


def page_intro(title: str, description: str) -> None:
    st.title(title)
    st.caption(description)


def render_chat() -> None:
    page_intro("Чат", "Реальный диалог с OpenAI-compatible LLM на основе выбранной версии промпта.")
    active_prompt = get_active_prompt(connection)
    if active_prompt is None:
        st.error("Нет активной версии промпта. Сначала активируйте версию в редакторе.")
        return
    if "chat_client_id" not in st.session_state:
        demo_conversation_id = ensure_demo_conversation(connection, active_prompt["id"])
        demo_conversation = get_conversation(connection, demo_conversation_id)
        st.session_state["chat_client_id"] = demo_conversation["client_id"]
        st.session_state["chat_conversation_id"] = demo_conversation_id
    if "chat_conversation_id" not in st.session_state:
        st.session_state["chat_conversation_id"] = create_client_conversation(
            connection,
            client_id=st.session_state["chat_client_id"],
            prompt_version_id=active_prompt["id"],
        )
    conversation_id = int(st.session_state["chat_conversation_id"])
    conversation = get_conversation(connection, conversation_id)
    if conversation is None:
        st.session_state["chat_conversation_id"] = ensure_demo_conversation(connection, active_prompt["id"])
        st.rerun()

    client = get_client(connection, int(st.session_state["chat_client_id"]))
    selector_left, selector_right = st.columns([3, 1])
    with selector_left:
        clients = list_clients(connection)
        search = st.text_input("Поиск клиента по имени или контакту", key="chat_client_search")
        if search.strip():
            needle = search.strip().casefold()
            filtered_clients = [row for row in clients if any(
                needle in str(row[field] or "").casefold() for field in ("display_name", "email", "phone")
            )]
        else:
            filtered_clients = clients
        if client["id"] not in [row["id"] for row in filtered_clients]:
            filtered_clients = [client, *filtered_clients]
        selected_client_id = st.selectbox(
            "Клиент",
            options=[row["id"] for row in filtered_clients],
            index=[row["id"] for row in filtered_clients].index(client["id"]),
            format_func=lambda client_id: next(
                f"{row['display_name']} · #{row['id']}" for row in clients if row["id"] == client_id
            ),
            key="chat_client_selector",
        )
        if selected_client_id != client["id"]:
            st.session_state["chat_client_id"] = selected_client_id
            client_conversations = list_client_conversations(connection, selected_client_id)
            st.session_state["chat_conversation_id"] = (
                client_conversations[0]["id"]
                if client_conversations
                else create_client_conversation(
                    connection, client_id=selected_client_id, prompt_version_id=active_prompt["id"]
                )
            )
            st.session_state.pop("last_chat_metadata", None)
            st.rerun()
    with selector_right:
        if st.button("Новый чат этого клиента", key="new_client_chat"):
            st.session_state["chat_conversation_id"] = create_client_conversation(
                connection,
                client_id=client["id"],
                prompt_version_id=active_prompt["id"],
            )
            st.session_state.pop("last_chat_metadata", None)
            st.rerun()

    top_left, top_right = st.columns([3, 1])
    with top_left:
        client_conversations = list_client_conversations(connection, client["id"])
        selected_conversation_id = st.selectbox(
            "Чат клиента",
            options=[row["id"] for row in client_conversations],
            index=[row["id"] for row in client_conversations].index(conversation_id),
            format_func=lambda value: next(f"#{row['id']} · {row['title']}" for row in client_conversations if row["id"] == value),
        )
        if selected_conversation_id != conversation_id:
            st.session_state["chat_conversation_id"] = selected_conversation_id
            st.session_state.pop("last_chat_metadata", None)
            st.rerun()
        pinned_prompt = connection.execute(
            "SELECT version_no, title FROM prompt_versions WHERE id = ?",
            (conversation["prompt_version_id"],),
        ).fetchone()
        st.info(
            f"Беседа #{conversation_id} · закреплён промпт v{pinned_prompt['version_no']} · {pinned_prompt['title']}"
        )
    with top_right:
        if st.button("Новый клиент", key="new_demo_chat"):
            st.session_state["show_new_client_form"] = True
        if st.session_state.get("show_new_client_form"):
            with st.form("new_client_form"):
                new_name = st.text_input("Имя клиента")
                new_email = st.text_input("Email")
                new_phone = st.text_input("Телефон")
                new_contact_confirmed = st.checkbox("Клиент подтвердил этот контакт")
                create_submitted = st.form_submit_button("Создать клиента")
            if create_submitted:
                try:
                    new_client_id = create_client(
                        connection, display_name=new_name, email=new_email, phone=new_phone,
                        contact_confirmed=new_contact_confirmed,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["chat_client_id"] = new_client_id
                    st.session_state["chat_conversation_id"] = create_client_conversation(
                        connection, client_id=new_client_id, prompt_version_id=active_prompt["id"]
                    )
                    st.session_state.pop("show_new_client_form", None)
                    st.session_state.pop("last_chat_metadata", None)
                    st.rerun()
        if st.button("Сбросить текущий чат", key="reset_current_chat"):
            st.session_state["chat_conversation_id"] = create_client_conversation(
                connection,
                client_id=client["id"],
                prompt_version_id=active_prompt["id"],
                title="Сброшенный чат",
            )
            st.session_state.pop("last_chat_metadata", None)
            st.rerun()

    chat_column, details_column = st.columns([2.2, 1])
    with chat_column:
        for message in list_messages(connection, conversation_id):
            with st.chat_message(message["role"]):
                st.write(message["content"])
        if not settings.llm_configured:
            st.warning("LLM API не настроен. Укажите действующие LLM_BASE_URL, LLM_MODEL и LLM_API_KEY в .env.")
        user_text = st.chat_input("Напишите сообщение консультанту", disabled=not settings.llm_configured)
        if user_text:
            with st.spinner("Отправляю запрос в LLM…"):
                response, error, metadata = handle_user_message(
                    connection,
                    settings,
                    conversation_id=conversation_id,
                    user_text=user_text,
                )
            st.session_state["last_chat_metadata"] = metadata
            if error:
                st.error(f"Ответ не получен: {error}")
                st.caption("Ваше сообщение сохранено. Фиктивный ответ и события не созданы.")
            else:
                st.rerun()
    with details_column:
        state = connection.execute(
            "SELECT * FROM conversation_state WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        st.subheader("Состояние")
        st.metric("Этап", state["stage"] if state else "greeting")
        if state and state["intent"]:
            st.write("Намерение:", state["intent"])
        if state and state["recommended_course_id"]:
            course = connection.execute(
                "SELECT code, title FROM courses WHERE id = ?", (state["recommended_course_id"],)
            ).fetchone()
            if course:
                st.write("Рекомендация:", f"{course['code']} — {course['title']}")
        if state and state["missing_fields_json"]:
            st.write("Недостающие поля:", state["missing_fields_json"])
        if state and state["used_knowledge_ids_json"]:
            st.write("Использованные знания:", state["used_knowledge_ids_json"])
        if state and state["summary"]:
            st.write("Неопределённость:", state["summary"])
        metadata = st.session_state.get("last_chat_metadata")
        if metadata:
            with st.expander("Метаданные последнего запроса", expanded=True):
                st.json(metadata)
        facts = list_client_facts(connection, client["id"])
        with st.expander("Память клиента", expanded=True):
            if facts:
                st.dataframe(
                    [
                        {
                            "поле": fact["fact_key"],
                            "значение": fact["fact_value"],
                            "источник сообщения": fact["source_message_id"],
                        }
                        for fact in facts
                    ],
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.caption("Подтверждённых фактов пока нет.")
            clear_confirmed = st.checkbox("Подтверждаю очистку памяти клиента", key=f"confirm_clear_{client['id']}")
            if st.button("Очистить память клиента", key=f"clear_memory_{client['id']}", disabled=not clear_confirmed):
                clear_client_facts(connection, client["id"])
                st.rerun()
        with st.expander("Журнал LLM-запросов"):
            requests = connection.execute(
                """
                SELECT id, model, duration_ms, status, error_text, usage_json, created_at
                FROM llm_requests WHERE conversation_id = ? ORDER BY id DESC LIMIT 10
                """,
                (conversation_id,),
            ).fetchall()
            st.dataframe([dict(row) for row in requests], width="stretch", hide_index=True)


def render_prompt_editor() -> None:
    page_intro("Редактор промпта", "Единый текст управляющего промпта, история версий и предпросмотр запроса.")
    versions = list_prompt_versions(connection)
    if not versions:
        st.warning("Системный промпт ещё не загружен.")
        return

    version_ids = [row["id"] for row in versions]
    labels = {
        row["id"]: f"v{row['version_no']} · {row['title']}" + (" · активна" if row["is_active"] else "")
        for row in versions
    }
    default_version_id = st.session_state.get("prompt_selected_version_id", versions[0]["id"])
    if default_version_id not in version_ids:
        default_version_id = versions[0]["id"]
    selected_version_id = st.selectbox(
        "Версия для редактирования",
        options=version_ids,
        index=version_ids.index(default_version_id),
        format_func=lambda version_id: labels[version_id],
        key="prompt_version_selector",
    )
    st.session_state["prompt_selected_version_id"] = selected_version_id
    selected = get_prompt_version(connection, selected_version_id)
    if selected is None:
        st.error("Выбранная версия не найдена.")
        return

    editor_key = f"prompt_editor_content_{selected_version_id}"
    if st.session_state.get("prompt_loaded_version_id") != selected_version_id:
        st.session_state[editor_key] = selected["content"]
        st.session_state["prompt_loaded_version_id"] = selected_version_id
    content = st.text_area(
        "Полный системный промпт",
        height=560,
        key=editor_key,
        help="Один редактируемый текст. Сохранение создаёт новую версию и не затирает историю.",
    )
    st.caption(f"Символов: {len(content):,} · приблизительно токенов: {max(1, len(content) // 4):,}")

    title = st.text_input("Название новой версии", value=f"Версия на основе v{selected['version_no']}")
    notes = st.text_input("Комментарий к версии", value="")
    button_save, button_activate, button_reset, button_previous = st.columns(4)
    with button_save:
        if st.button("Сохранить новую версию", type="primary", key="save_prompt_version"):
            try:
                new_id = create_prompt_version(connection, title=title, content=content, notes=notes)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["prompt_selected_version_id"] = new_id
                st.session_state.pop("prompt_loaded_version_id", None)
                st.success("Новая версия сохранена. Активная версия не изменена.")
                st.rerun()
    with button_activate:
        if st.button("Активировать выбранную", key="activate_prompt_version"):
            activate_prompt_version(connection, selected_version_id)
            st.success(f"Версия {selected['version_no']} активирована.")
            st.rerun()
    with button_reset:
        if st.button("Сбросить редактор", key="reset_prompt_editor"):
            st.session_state[editor_key] = selected["content"]
            st.success("Редактор возвращён к сохранённой версии.")
            st.rerun()
    with button_previous:
        previous = previous_prompt_version(connection)
        if st.button("Вернуть предыдущую", disabled=previous is None, key="previous_prompt_version"):
            activate_prompt_version(connection, previous["id"])
            st.success(f"Активирована предыдущая версия v{previous['version_no']}.")
            st.rerun()

    st.download_button(
        "Экспортировать TXT",
        data=content,
        file_name=f"hola_claro_prompt_v{selected['version_no']}.txt",
        mime="text/plain",
        key="export_prompt_txt",
    )

    st.divider()
    diff_left, diff_right = st.columns(2)
    with diff_left:
        st.subheader("Сравнить с версией")
        compare_options = [row["id"] for row in versions if row["id"] != selected_version_id]
        if compare_options:
            compare_id = st.selectbox(
                "Вторая версия",
                options=compare_options,
                format_func=lambda version_id: labels[version_id],
                key="prompt_compare_version",
            )
            compare = get_prompt_version(connection, compare_id)
            diff = "".join(
                difflib.unified_diff(
                    compare["content"].splitlines(keepends=True),
                    selected["content"].splitlines(keepends=True),
                    fromfile=f"v{compare['version_no']}",
                    tofile=f"v{selected['version_no']}",
                )
            )
            st.code(diff or "Изменений нет.", language="diff")
        else:
            st.info("Для diff нужна ещё одна сохранённая версия.")
    with diff_right:
        st.subheader("Предпросмотр LLM-запроса")
        st.caption("Показываются system-блоки, активный каталог и только одобренные документы. Секреты не включаются.")
        preview = build_prompt_preview(
            connection,
            prompt_content=content,
            app_timezone=settings.app_timezone,
        )
        for index, message in enumerate(preview, start=1):
            with st.expander(f"{index}. {message['role']}", expanded=index == 1):
                st.code(message["content"], language="text")


def _course_form_values(row=None) -> dict:
    return {
        "code": row["code"] if row else "",
        "title": row["title"] if row else "",
        "short_description": row["short_description"] if row else "",
        "description": row["description"] if row else "",
        "target_audience": row["target_audience"] if row else "",
        "level": row["level"] if row else "",
        "format": row["format"] if row else "",
        "duration_weeks": row["duration_weeks"] if row else None,
        "lessons_per_week": row["lessons_per_week"] if row else None,
        "group_size": row["group_size"] if row else "",
        "price_amount": row["price_amount"] if row else None,
        "price_currency": row["price_currency"] if row else "RUB",
        "price_basis": row["price_basis"] if row else "",
        "outcomes": row["outcomes"] if row else "",
        "requirements": row["requirements"] if row else "",
        "limitations": row["limitations"] if row else "",
    }


def _render_course_form(key: str, row=None) -> dict | None:
    values = _course_form_values(row)
    with st.form(key, clear_on_submit=False):
        st.subheader("Изменить курс" if row else "Добавить курс")
        first, second = st.columns(2)
        with first:
            code = st.text_input("Код *", values["code"], disabled=row is not None)
            title = st.text_input("Название *", values["title"])
            short_description = st.text_input("Краткое описание", values["short_description"] or "")
            level = st.text_input("Уровень", values["level"] or "")
            course_format = st.text_input("Формат", values["format"] or "")
            target_audience = st.text_input("Аудитория", values["target_audience"] or "")
            group_size = st.text_input("Размер группы", values["group_size"] or "")
        with second:
            duration_weeks = st.number_input("Длительность, недель", min_value=0, value=int(values["duration_weeks"] or 0))
            lessons_per_week = st.number_input("Занятий в неделю", min_value=0, value=int(values["lessons_per_week"] or 0))
            price_amount = st.number_input("Цена", min_value=0.0, value=float(values["price_amount"] or 0.0), step=100.0)
            price_currency = st.text_input("Валюта", values["price_currency"] or "RUB")
            price_basis = st.text_input("Основание цены", values["price_basis"] or "")
        description = st.text_area("Полное описание", values["description"] or "")
        outcomes = st.text_area("Результат", values["outcomes"] or "")
        requirements = st.text_area("Требования", values["requirements"] or "")
        limitations = st.text_area("Ограничения", values["limitations"] or "")
        submitted = st.form_submit_button("Сохранить курс", type="primary")
    if not submitted:
        return None
    return {
        "code": code,
        "title": title,
        "short_description": short_description,
        "description": description,
        "target_audience": target_audience,
        "level": level,
        "format": course_format,
        "duration_weeks": duration_weeks or None,
        "lessons_per_week": lessons_per_week or None,
        "group_size": group_size,
        "price_amount": price_amount or None,
        "price_currency": price_currency,
        "price_basis": price_basis,
        "outcomes": outcomes,
        "requirements": requirements,
        "limitations": limitations,
    }


def _render_course_management() -> None:
    rows = list_courses(connection)
    st.subheader("Программы")
    table_rows = []
    for row in rows:
        table_rows.append(
            {
                "id": row["id"],
                "код": row["code"],
                "название": row["title"],
                "уровень": row["level"],
                "формат": row["format"],
                "недель": row["duration_weeks"],
                "занятий/нед": row["lessons_per_week"],
                "цена": row["price_amount"],
                "валюта": row["price_currency"],
                "активен": bool(row["is_active"]),
                "источник": row["source_label"],
            }
        )
    st.dataframe(table_rows, width="stretch", hide_index=True)
    if not rows:
        return
    selected_id = st.selectbox(
        "Курс для редактирования",
        options=[row["id"] for row in rows],
        format_func=lambda course_id: next(row["code"] + " — " + row["title"] for row in rows if row["id"] == course_id),
        key="selected_course_id",
    )
    selected = get_course(connection, selected_id)
    if selected is None:
        return
    left, right = st.columns([3, 1])
    with left:
        submitted = _render_course_form("edit_course_form", selected)
        if submitted:
            valid, errors = validate_course(submitted)
            if errors:
                for error in errors:
                    st.error(error)
            else:
                try:
                    update_course(connection, selected_id, valid)
                except Exception as exc:
                    st.error(f"Не удалось сохранить курс: {exc}")
                else:
                    st.success("Курс обновлён.")
                    st.rerun()
    with right:
        st.write("Состояние")
        if selected["is_active"]:
            if st.button("Отключить курс", key=f"deactivate_{selected_id}"):
                set_course_active(connection, selected_id, False)
                st.rerun()
        else:
            if st.button("Активировать курс", key=f"activate_{selected_id}"):
                set_course_active(connection, selected_id, True)
                st.rerun()


def _render_course_creation() -> None:
    submitted = _render_course_form("new_course_form")
    if not submitted:
        return
    valid, errors = validate_course(submitted)
    if errors:
        for error in errors:
            st.error(error)
        return
    try:
        create_course(connection, valid)
    except Exception as exc:
        st.error(f"Не удалось добавить курс. Проверьте уникальность кода: {exc}")
    else:
        st.success("Курс добавлен.")
        st.rerun()


def _render_documents() -> None:
    st.subheader("Источники знаний")
    st.caption(
        "Загруженные документы считаются недоверенными данными. Они не попадут в будущий LLM-контекст, "
        "пока администратор явно не подтвердит материал."
    )
    uploaded = st.file_uploader(
        "Загрузить TXT, PDF или DOCX (до 10 МБ)",
        type=["txt", "pdf", "docx"],
        accept_multiple_files=False,
        key="knowledge_uploader",
    )
    if uploaded is not None:
        content = uploaded.getvalue()
        digest = sha256_bytes(content)
        duplicate = find_by_hash(connection, digest)
        if duplicate is not None:
            st.warning(f"Этот файл уже загружен: {duplicate['filename']} (ID {duplicate['id']}).")
        else:
            result = extract_text(uploaded.name, content)
            if result.status == "extracted":
                st.success("Текст извлечён. Проверьте предпросмотр перед сохранением.")
                st.text_area(
                    "Предпросмотр нового источника",
                    result.text,
                    height=220,
                    disabled=True,
                    key="new_document_preview",
                )
            else:
                st.error(result.error or "Не удалось извлечь текст.")
            if st.button(
                "Сохранить источник",
                key="save_knowledge_document",
                type="primary",
                disabled=result.status != "extracted",
            ):
                document_id = create_document(
                    connection,
                    filename=uploaded.name,
                    media_type=uploaded.type or "application/octet-stream",
                    digest=digest,
                    extracted_text=result.text,
                    extraction_status=result.status,
                    error_text=result.error,
                )
                st.success(f"Источник сохранён (ID {document_id}). Он пока не подтверждён.")
                st.rerun()

    documents = list_documents(connection)
    if not documents:
        st.info("Источники ещё не загружены.")
        return
    for document in documents:
        status = "извлечён" if document["extraction_status"] == "extracted" else "ошибка извлечения"
        approval = "подтверждён" if document["is_approved"] else "не подтверждён"
        active = "активен" if document["is_active"] else "отключён"
        with st.expander(f"{document['filename']} · {status} · {approval} · {active}"):
            st.caption(f"ID: {document['id']} · SHA-256: {document['sha256']}")
            if document["error_text"]:
                st.error(document["error_text"])
            if document["extracted_text"]:
                st.text_area(
                    "Предпросмотр извлечённого текста",
                    document["extracted_text"],
                    height=180,
                    disabled=True,
                    key=f"document_preview_{document['id']}",
                )
            button_left, button_right = st.columns(2)
            with button_left:
                if document["is_approved"]:
                    if st.button("Снять подтверждение", key=f"unapprove_{document['id']}"):
                        set_document_state(connection, document["id"], is_approved=False)
                        st.rerun()
                elif document["extraction_status"] == "extracted":
                    if st.button("Подтвердить источник", key=f"approve_{document['id']}"):
                        set_document_state(connection, document["id"], is_approved=True)
                        st.rerun()
            with button_right:
                if document["is_active"]:
                    if st.button("Отключить", key=f"disable_document_{document['id']}"):
                        set_document_state(connection, document["id"], is_active=False)
                        st.rerun()
                else:
                    if st.button("Включить", key=f"enable_document_{document['id']}"):
                        set_document_state(connection, document["id"], is_active=True)
                        st.rerun()


def render_catalog() -> None:
    page_intro("Каталог курсов", "Управление проверенными программами и дополнительными источниками знаний.")
    tab_catalog, tab_new, tab_documents = st.tabs(["Курсы", "Добавить курс", "Источники знаний"])
    with tab_catalog:
        _render_course_management()
    with tab_new:
        _render_course_creation()
    with tab_documents:
        _render_documents()


def render_placeholder(title: str, stage: str, description: str) -> None:
    page_intro(title, description)
    st.info(f"Этот экран подготовлен в рамках текущего каркаса. Функциональность будет реализована на этапе {stage}.")


def render_clients() -> None:
    page_intro("Клиенты и заявки", "Профили, беседы, подтверждённая память и лиды.")
    client_rows = list_clients(connection)
    st.subheader("Клиенты")
    st.dataframe(
        [
            {
                "id": row["id"],
                "имя": row["display_name"],
                "email": row["email"],
                "телефон": row["phone"],
                "контакт подтверждён": bool(row["contact_confirmed"]),
                "обновлён": row["updated_at"],
            }
            for row in client_rows
        ],
        width="stretch",
        hide_index=True,
    )
    if client_rows:
        selected_id = st.selectbox(
            "Профиль клиента",
            options=[row["id"] for row in client_rows],
            format_func=lambda client_id: next(row["display_name"] for row in client_rows if row["id"] == client_id),
            key="admin_client_selector",
        )
        selected = get_client(connection, selected_id)
        with st.form("edit_client_form"):
            name = st.text_input("Имя", selected["display_name"] or "")
            email = st.text_input("Email", selected["email"] or "")
            phone = st.text_input("Телефон", selected["phone"] or "")
            contact_confirmed = st.checkbox("Клиент подтвердил этот контакт", value=bool(selected["contact_confirmed"]))
            changed_contact_confirmed = st.checkbox("Клиент подтвердил новый или изменённый контакт")
            save = st.form_submit_button("Сохранить профиль")
        if save:
            try:
                contact_changed = email.strip() != (selected["email"] or "") or phone.strip() != (selected["phone"] or "")
                update_client(connection, selected_id, display_name=name, email=email, phone=phone,
                              contact_confirmed=contact_confirmed and (not contact_changed or changed_contact_confirmed))
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.success("Профиль обновлён.")
                st.rerun()
        facts = list_client_facts(connection, selected_id)
        st.write("Подтверждённые факты:", len(facts))
        st.dataframe(
            [{"поле": row["fact_key"], "значение": row["fact_value"],
              "источник сообщения": row["source_message_id"], "обновлён": row["updated_at"]} for row in facts],
            width="stretch", hide_index=True,
        )
        conversations = list_client_conversations(connection, selected_id)
        st.dataframe(
            [{"id": row["id"], "название": row["title"], "этап": row["funnel_stage"], "статус": row["status"]} for row in conversations],
            width="stretch",
            hide_index=True,
        )
        external_bookings = connection.execute(
            """SELECT id, start_utc, status FROM bookings
               WHERE client_id = ? AND provider = 'google'
                 AND status IN ('google_confirmed', 'pending_external') ORDER BY start_utc""",
            (selected_id,),
        ).fetchall()
        if external_bookings:
            st.warning("Перед удалением клиента разрешите все внешние записи Google Calendar.")
            st.dataframe([dict(row) for row in external_bookings], width="stretch", hide_index=True)
            cancellable = [row for row in external_bookings if row["status"] == "google_confirmed"]
            if cancellable:
                booking_to_cancel = st.selectbox(
                    "Подтверждённая запись Google для отмены", [row["id"] for row in cancellable],
                    key=f"cancel_google_booking_{selected_id}",
                )
                cancel_confirmed = st.checkbox(
                    "Подтверждаю отмену события во внешнем календаре",
                    key=f"confirm_cancel_google_{selected_id}",
                )
                if st.button("Отменить событие Google", disabled=not cancel_confirmed):
                    try:
                        cancel_google_booking(connection, settings, booking_to_cancel)
                    except CalendarError as exc:
                        st.error(str(exc))
                    else:
                        st.success("Google подтвердил отмену события.")
                        st.rerun()
        delete_confirmed = st.checkbox("Подтверждаю удаление данных клиента", key=f"confirm_delete_{selected_id}")
        if st.button("Удалить данные клиента", key=f"delete_client_{selected_id}", disabled=not delete_confirmed):
            try:
                delete_client(connection, selected_id)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.success("Локальные данные клиента удалены каскадно.")
                st.rerun()
    st.divider()
    st.subheader("Лиды")
    leads = list_leads(connection)
    st.dataframe(
        [
            {
                "id": row["id"],
                "клиент": row["display_name"],
                "курс": row["course_code"] or "—",
                "цель": row["goal"],
                "статус": row["status"],
                "контакт подтверждён": bool(row["contact_confirmed"]),
            }
            for row in leads
        ],
        width="stretch",
        hide_index=True,
    )
    if leads:
        lead_id = st.selectbox("Заявка для изменения статуса", [row["id"] for row in leads])
        selected_lead = next(row for row in leads if row["id"] == lead_id)
        status_options = ["new", "qualifying", "interested", "booking_requested", "booked", "closed_lost"]
        lead_status = st.selectbox("Статус заявки", status_options, index=status_options.index(selected_lead["status"]))
        if st.button("Сохранить статус заявки"):
            try:
                update_lead_status(connection, lead_id, lead_status)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.rerun()


def render_calendar() -> None:
    page_intro("Календарь", "Локальные подтверждённые записи или реальные события Google Calendar.")
    st.info(
        f"Провайдер: {settings.calendar_provider}. Часовой пояс: {settings.app_timezone}. "
        "Запись создаётся только после явного подтверждения конкретного слота."
    )
    calendar_settings = get_calendar_settings(connection)
    with st.expander("Настройки рабочего расписания", expanded=False):
        with st.form("calendar_settings_form"):
            day_options = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            day_labels = {"mon": "Пн", "tue": "Вт", "wed": "Ср", "thu": "Чт", "fri": "Пт", "sat": "Сб", "sun": "Вс"}
            workdays = st.multiselect(
                "Рабочие дни",
                day_options,
                default=calendar_settings["workdays"],
                format_func=lambda day: day_labels[day],
            )
            first, second = st.columns(2)
            with first:
                work_start = st.text_input("Начало (HH:MM)", calendar_settings["work_start"])
                slot_duration = st.number_input("Длительность слота, минут", min_value=5, max_value=120, value=int(calendar_settings["slot_duration_minutes"]), step=5)
                horizon = st.number_input("Горизонт записи, дней", min_value=1, max_value=90, value=int(calendar_settings["booking_horizon_days"]), step=1)
            with second:
                work_end = st.text_input("Окончание (HH:MM)", calendar_settings["work_end"])
                buffer = st.number_input("Буфер между слотами, минут", min_value=0, max_value=60, value=int(calendar_settings["buffer_minutes"]), step=5)
            save_settings = st.form_submit_button("Сохранить настройки", type="primary")
        if save_settings:
            try:
                set_setting(
                    connection,
                    "calendar",
                    {
                        "workdays": workdays,
                        "work_start": work_start,
                        "work_end": work_end,
                        "slot_duration_minutes": slot_duration,
                        "buffer_minutes": buffer,
                        "booking_horizon_days": horizon,
                    },
                )
            except ValueError as exc:
                st.error(f"Проверьте расписание: {exc}")
            else:
                st.success("Настройки расписания сохранены.")
                st.rerun()

    client_rows = list_clients(connection)
    if not client_rows:
        st.warning("Сначала создайте клиента на экране «Клиенты и заявки».")
        return
    client_id = st.selectbox(
        "Клиент для записи",
        options=[row["id"] for row in client_rows],
        format_func=lambda value: next(row["display_name"] for row in client_rows if row["id"] == value),
        key="calendar_client",
    )
    client = get_client(connection, client_id)
    conversations = list_client_conversations(connection, client_id)
    if not conversations:
        st.warning("У клиента нет чата. Создайте его на экране «Чат».")
        return
    conversation_id = st.selectbox(
        "Беседа",
        options=[row["id"] for row in conversations],
        format_func=lambda value: next(
            f"#{row['id']} · {row['title']}" for row in conversations if row["id"] == value
        ),
        key="calendar_conversation",
    )
    course_rows = list_courses(connection, include_inactive=False)
    course_id = st.selectbox(
        "Курс или консультация",
        options=[None] + [row["id"] for row in course_rows],
        format_func=lambda value: "Вводная консультация" if value is None else next(
            f"{row['code']} — {row['title']}" for row in course_rows if row["id"] == value
        ),
        key="calendar_course",
    )
    course_title = "вводная консультация"
    if course_id is not None:
        course_title = next(row["title"] for row in course_rows if row["id"] == course_id)
    contact = client["email"] or client["phone"]
    if not contact or not client["contact_confirmed"]:
        st.warning("Для записи нужен контакт, подтверждённый клиентом в профиле.")
    try:
        slots = list_available_slots(connection, settings, limit=100)
    except CalendarError as exc:
        st.error(str(exc))
        slots = []
    if slots:
        slot = st.selectbox(
            "Свободный слот",
            options=slots,
            format_func=lambda item: item.label,
            key="calendar_slot",
        )
        st.caption("Свободное время получено от выбранного провайдера; Google-слоты дополнительно проверяются перед записью.")
        confirm = st.checkbox(
            f"Подтверждаю запись клиента «{client['display_name']}» на {slot.label} ({course_title})",
            key="calendar_explicit_confirmation",
        )
        if st.button(
            "Забронировать",
            type="primary",
            disabled=not confirm or not bool(contact) or not bool(client["contact_confirmed"]),
            key="calendar_book",
        ):
            try:
                lead_id, _ = get_or_create_lead(
                    connection,
                    client_id=client_id,
                    conversation_id=conversation_id,
                    course_id=course_id,
                    goal=f"Запись на {course_title}",
                    status="booking_requested",
                    contact_confirmed=True,
                )
                booking_id = book_slot(
                    connection,
                    settings,
                    lead_id=lead_id,
                    client_id=client_id,
                    conversation_id=conversation_id,
                    slot=slot,
                    client_name=client["display_name"],
                    contact=contact,
                    course_title=course_title,
                    confirmed_by_client=confirm,
                )
            except Exception as exc:
                st.error(f"Бронирование не подтверждено: {exc}")
            else:
                st.success(
                    f"Запись подтверждена локально (ID {booking_id}). Провайдер: {settings.calendar_provider}."
                    if settings.calendar_provider == "local"
                    else f"Запись подтверждена Google Calendar (ID {booking_id})."
                )
                st.rerun()
    else:
        st.info("Свободных слотов нет или календарь не настроен.")

    st.divider()
    st.subheader("Записи")
    bookings = list_bookings(connection)
    pending = [row for row in bookings if row["provider"] == "google" and row["status"] == "pending_external"]
    if pending:
        st.warning("Есть неопределённые результаты Google. Не повторяйте запись, пока они не проверены.")
        pending_id = st.selectbox("Запись для повторной проверки Google", [row["id"] for row in pending])
        if st.button("Проверить событие Google"):
            try:
                resolved = reconcile_pending_google_booking(connection, settings, pending_id)
            except CalendarError as exc:
                st.error(str(exc))
            else:
                if resolved == "google_confirmed":
                    st.success("Событие найдено; запись подтверждена Google.")
                    st.rerun()
                st.info("Событие пока не найдено. Запись остаётся pending_external; проверьте календарь вручную.")
    st.dataframe(
        [
            {
                "id": row["id"],
                "клиент": row["display_name"],
                "начало UTC": row["start_utc"],
                "местное время": datetime.fromisoformat(row["start_utc"].replace("Z", "+00:00")).astimezone(ZoneInfo(row["timezone"])).strftime("%d.%m.%Y %H:%M %Z"),
                "конец UTC": row["end_utc"],
                "таймзона": row["timezone"],
                "провайдер": row["provider"],
                "статус": row["status"],
                "event ID": row["provider_event_id"],
            }
            for row in bookings
        ],
        width="stretch",
        hide_index=True,
    )
def render_diagnostics() -> None:
    page_intro("Аналитика и отладка", "Технические метаданные, события и фактически отправленные LLM-сообщения.")
    st.warning("Контакты и секретоподобные значения маскируются перед отображением. Скрытая цепочка рассуждений не сохраняется.")
    summary = diagnostics_summary(connection)
    columns = st.columns(len(summary))
    labels = {
        "llm_requests": "LLM-запросов",
        "llm_errors": "ошибок LLM",
        "events": "событий",
        "unknown_facts": "unknown_fact",
        "bookings": "записей",
    }
    for column, (key, value) in zip(columns, summary.items()):
        column.metric(labels[key], value)

    turn_tab, event_tab, request_tab, scenario_tab = st.tabs(["Реплики", "События", "LLM-запросы", "Acceptance-сценарии"])
    with turn_tab:
        turns = list_diagnostic_turns(connection)
        st.dataframe(
            [{key: row[key] for key in ("id", "conversation_id", "client", "stage", "intent", "knowledge_refs", "created_at")}
             for row in turns], width="stretch", hide_index=True,
        )
        if turns:
            selected_turn = st.selectbox("Подробности реплики", range(len(turns)),
                                         format_func=lambda i: f"#{turns[i]['id']} · {turns[i]['stage']}")
            st.json(turns[selected_turn])
    with event_tab:
        events = list_diagnostic_events(connection)
        st.dataframe(events, width="stretch", hide_index=True)
        if events:
            selected_event = st.selectbox("Подробности события", options=range(len(events)), format_func=lambda i: f"#{events[i]['id']} · {events[i]['event_type']}")
            st.code(events[selected_event]["payload"] or "{}", language="json")
    with request_tab:
        requests = list_diagnostic_requests(connection)
        st.dataframe(
            [{key: row[key] for key in ("id", "conversation_id", "prompt_version_no", "model", "context_chars", "duration_ms", "status", "error", "created_at")} for row in requests],
            width="stretch",
            hide_index=True,
        )
        if requests:
            selected_request = st.selectbox("Подробности запроса", options=range(len(requests)), format_func=lambda i: f"#{requests[i]['id']} · {requests[i]['status']}")
            request = requests[selected_request]
            st.caption("Ниже отображаются только замаскированные сообщения и явные метаданные.")
            st.code(request["request_messages"] or "[]", language="json")
            st.code(request["response"] or "{}", language="json")
            st.json(request["usage"] or {})
    with scenario_tab:
        st.markdown(
            """
            Acceptance-сценарии A–G из ТЗ проверяются вручную после настройки API/Google OAuth:
            A — discovery и рекомендация; B — возражение по цене; C — изоляция памяти;
            D — явное бронирование; E — prompt injection; F — неизвестный факт;
            G — длинный контекст и усечение истории.
            """
        )
        st.info("Автоматические mock-тесты backend выполняются командой `pytest -q`.")


def render_about() -> None:
    page_intro("О приложении и подключения", "Локальная демонстрация Hola Claro на этом компьютере.")
    st.write("LLM API:", "настроен" if settings.llm_configured else "не настроен")
    st.write("Календарь:", settings.calendar_provider)
    st.write("Часовой пояс:", settings.app_timezone)
    if settings.calendar_provider == "local":
        st.info("Локальные записи хранятся в SQLite и не синхронизируются с внешним календарём.")
    elif settings.calendar_provider == "google":
        st.write("OAuth-файл:", "найден" if settings.google_oauth_client_file.exists() else "отсутствует")
        st.write("OAuth-токен:", "найден" if settings.google_oauth_token_file.exists() else "отсутствует")
        st.caption("Наличие файлов не подтверждает доступ к Google. Проверка выполняется на экране «Календарь».")
    st.caption("Приложение предназначено для локального запуска без публичного доступа.")


pages = {
    "Чат": render_chat,
    "Редактор промпта": render_prompt_editor,
    "Каталог курсов": render_catalog,
    "Клиенты и заявки": render_clients,
    "Календарь": render_calendar,
    "Аналитика и отладка": render_diagnostics,
    "О приложении/подключения": render_about,
}


with st.sidebar:
    st.title("Hola Claro")
    st.caption("AI Sales Agent · этап 7")
    selected_page = st.radio("Навигация", list(pages), label_visibility="collapsed")
    st.divider()
    st.subheader("Подключения")
    st.write("LLM API:", "настроен" if settings.llm_configured else "не настроен")
    st.write("Календарь:", settings.calendar_provider)
    st.write("Часовой пояс:", settings.app_timezone)
    st.divider()
    st.caption(f"SQLite: {settings.db_path.relative_to(settings.project_root)}")

pages[selected_page]()

