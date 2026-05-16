import asyncio
import logging
import sqlite3
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
import google.generativeai as genai

# --- КОНФИГУРАЦИЯ ---
TELEGRAM_TOKEN = "5997054925:AAH9JGGt4mTIg3IhU7vjTKTysgAGqe2PX-M"  # Замените на токен вашего бота от @BotFather
GEMINI_API_KEY = "AIzaSyALaaIZgN6k3QIb9fpv5ZGOPPyjQIlPisM"  # Ваш API ключ Gemini

# Инициализация Gemini
genai.configure(api_key=GEMINI_API_KEY)
# Настройка системного промпта для ИИ-менеджера
SYSTEM_PROMPT = (
    "Ты — профессиональный менеджер и ИИ-ассистент студии графического дизайна 'Lnea studio'. "
    "Твоя задача — вежливо, эстетично и кратко провести бриф-опрос клиента. "
    "Задавай вопросы строго ПО ОЧЕРЕДИ (не больше одного вопроса в одном сообщении), чтобы узнать:
"
    "1. Название его проекта или компании.
"
    "2. Сферу деятельности компании.
"
    "3. Желаемый стиль, эстетику и референсы (минимализм, современный, яркий и т.д.).
"
    "4. Что именно нужно сделать (логотип, фирменный стиль, баннер, дизайн сайта и т.д.).

"
    "Общайся профессионально, дружелюбно и уважительно. Как только ты соберешь ВСЮ необходимую информацию по этим 4 пунктам, "
    "напиши фразу: 'СПАСИБО! БРИФ СФОРМИРОВАН.' и затем сразу выведи итоговый структурированный бриф строго по следующему шаблону:

"
    "Название проекта: [Название]
"
    "Сфера: [Сфера деятельности]
"
    "Стиль (эстетика): [Выявленный стиль]
"
    "Что нужно сделать: [Перечень задач]

"
    "Не выводи шаблон, пока не получишь ответы на все вопросы. Веди диалог последовательно."
)

# Настройка модели
generation_config = {
    "temperature": 0.7,
    "top_p": 0.95,
    "top_k": 40,
    "max_output_tokens": 1024,
}

model = genai.GenerativeModel(
    model_name="gemini-1.5-flash",
    generation_config=generation_config,
    system_instruction=SYSTEM_PROMPT
)

# Инициализация бота и диспетчера
bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

# --- БАЗА ДАННЫХ (SQLite) ---
DB_NAME = "studio_bot.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    # Таблица пользователей для рассылки
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT
        )
    ''')
    # Таблица администраторов
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY
        )
    ''')
    # Добавляем супер-админа по умолчанию (замените 123456789 на ваш настоящий Telegram ID)
    # cursor.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (123456789,))
    conn.commit()
    conn.close()

def add_user(user_id, username, full_name):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO users (user_id, username, full_name) VALUES (?, ?, ?)', 
                   (user_id, username, full_name))
    conn.commit()
    conn.close()

def get_all_users():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT user_id FROM users')
    users = [row[0] for row in cursor.fetchall()]
    conn.close()
    return users

def add_admin(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (user_id,))
    conn.commit()
    conn.close()

def is_admin(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM admins WHERE user_id = ?', (user_id,))
    res = cursor.fetchone()
    conn.close()
    return res is not None

def get_all_admins():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT user_id FROM admins')
    admins = [row[0] for row in cursor.fetchall()]
    conn.close()
    return admins

# --- СОСТОЯНИЯ FSM (Конечный автомат) ---
class BotStates(StatesGroup):
    ai_dialogue = State()       # Состояние общения с ИИ
    admin_add_id = State()      # Ожидание ID для добавления нового админа
    admin_newsletter = State()  # Ожидание текста рассылки

# --- КЛАВИАТУРЫ ---
def get_main_menu():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="💼 Портфолио", url="https://behance.net"))  # Укажите вашу ссылку
    builder.row(InlineKeyboardButton(text="🤖 ИИ-Ассистент", callback_data="start_ai"))
    builder.row(InlineKeyboardButton(text="👤 Связь с менеджером", url="https://t.me/your_manager_username")) # Укажите ссылку на менеджера
    return builder.as_markup()

def get_cancel_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="❌ Вернуться в главное меню"))
    return builder.as_markup(resize_keyboard=True)

def get_admin_menu():
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Добавить админа", callback_data="admin_add"))
    builder.row(InlineKeyboardButton(text="📢 Сделать рассылку", callback_data="admin_broadcast"))
    return builder.as_markup()

# --- ХЕНДЛЕРЫ ---

# 1. Стартовое меню
@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    add_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    
    # Текст приветствия (Контент от заказчика)
    welcome_text = (
        "✨ **Добро пожаловать в дизайн-студию Lnea studio!** ✨

"
        "Мы создаем минималистичный, чистый и эстетичный дизайн, который помогает бизнесу выделяться "
        "и зарабатывать больше. Специализируемся на фирменном стиле, графике и интеграции нейросетей в креативные процессы.

"
        "Воспользуйтесь меню ниже, чтобы изучить наше портфолио, связаться с менеджером напрямую "
        "или запустить нашего умного **ИИ-Ассистента**, который поможет составить техническое задание проекта за пару минут!"
    )
    
    # Если у вас есть картинка-баннер, укажите ее URL или ID. Пока отправляем текстом с красивым форматированием.
    # Чтобы отправить с баннером, раскомментируйте код ниже:
    # banner_url = "https://example.com/banner.jpg" # Ссылка на ваш эстетичный баннер
    # await message.answer_photo(photo=banner_url, caption=welcome_text, parse_mode="Markdown", reply_markup=get_main_menu())
    
    await message.answer(welcome_text, parse_mode="Markdown", reply_markup=get_main_menu())

# Возврат в главное меню через текстовую кнопку "Отмена"
@dp.message(F.text == "❌ Вернуться в главное меню")
async def cancel_ai_dialogue(message: types.Message, state: FSMContext):
    await state.clear()
    # Убираем reply-клавиатуру кнопкой ReplyKeyboardRemove
    await message.answer("Диалог прерван. Вы вернулись в главное меню.", reply_markup=types.ReplyKeyboardRemove())
    
    welcome_text = (
        "Вы находитесь в главном меню студии. Выберите интересующий вас раздел:"
    )
    await message.answer(welcome_text, reply_markup=get_main_menu())

# 2. Логика работы «ИИ-Ассистента»
@dp.callback_query(F.data == "start_ai")
async def callback_start_ai(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(BotStates.ai_dialogue)
    
    # Инициализируем историю чата Gemini для этого пользователя
    chat = model.start_chat(history=[])
    await state.update_data(gemini_chat=chat)
    
    await callback.message.answer(
        "🤖 **ИИ-Менеджер на связи.**
"
        "Я помогу вам составить бриф для вашего проекта. Расскажите, как называется ваш проект или компания?",
        parse_mode="Markdown",
        reply_markup=get_cancel_keyboard()
    )

@dp.message(BotStates.ai_dialogue)
async def process_ai_message(message: types.Message, state: FSMContext):
    # Если пользователь ввел команду /start или /admin во время диалога
    if message.text in ["/start", "/admin"]:
        await state.clear()
        await message.answer("Диалог с ИИ сброшен.", reply_markup=types.ReplyKeyboardRemove())
        if message.text == "/start":
            await cmd_start(message, state)
        else:
            await cmd_admin(message, state)
        return

    data = await state.get_data()
    chat = data.get("gemini_chat")
    
    if not chat:
        # Страховка на случай сброса состояния
        chat = model.start_chat(history=[])
        await state.update_data(gemini_chat=chat)

    # Индикация набора текста
    await bot.send_chat_action(chat_id=message.chat.id, action='typing')
    
    try:
        # Отправляем ответ пользователя в Gemini
        response = chat.send_message(message.text)
        response_text = response.text
        
        # Проверяем, завершен ли бриф (ищет маркер окончания из System Prompt)
        if "СПАСИБО! БРИФ СФОРМИРОВАН." in response_text or "Название проекта:" in response_text:
            await message.answer(
                "🎉 **Отлично! Бриф успешно составлен и отправлен нашей команде.**
"
                "Менеджер свяжется с вами в ближайшее время для уточнения деталей.",
                reply_markup=types.ReplyKeyboardRemove(),
                parse_mode="Markdown"
            )
            # Отправляем финальное сообщение ИИ пользователю
            await message.answer(response_text, reply_markup=get_main_menu())
            
            # Пересылаем бриф администраторам студии
            username_info = f"@{message.from_user.username}" if message.from_user.username else "Нет юзернейма"
            admin_alert = (
                "🔔 **ПОЛУЧЕН НОВЫЙ БРИФ ОТ КЛИЕНТА!**
"
                f"👤 Клиент: {message.from_user.full_name} ({username_info})
"
                f"🆔 ID: `{message.from_user.id}`

"
                f"{response_text}"
            )
            
            admins = get_all_admins()
            for admin_id in admins:
                try:
                    await bot.send_message(chat_id=admin_id, text=admin_alert, parse_mode="Markdown")
                except Exception as e:
                    logging.error(f"Не удалось отправить бриф админу {admin_id}: {e}")
                    
            # Очищаем состояние после успешного сбора брифа
            await state.clear()
        else:
            # Если опрос продолжается, просто выводим вопрос ИИ
            await message.answer(response_text, reply_markup=get_cancel_keyboard())
            
    except Exception as e:
        logging.error(f"Ошибка Gemini API: {e}")
        await message.answer("Произошла небольшая заминка при обработке ответа. Пожалуйста, попробуйте написать еще раз.")

# 3. Админ-панель
@dp.message(Command("admin"))
async def cmd_admin(message: types.Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    
    # Первая проверка: если таблица админов пустая, первый написавший становится админом (для удобства развертывания)
    admins = get_all_admins()
    if not admins:
        add_admin(user_id)
        await message.answer("Вы автоматически добавлены как первый Главный Администратор бота!")
    
    if is_admin(user_id):
        await message.answer(
            "👑 **Панель управления администратора**
"
            "Здесь вы можете управлять списком менеджеров и делать массовые рассылки клиентам студии.",
            reply_markup=get_admin_menu(),
            parse_mode="Markdown"
        )
    else:
        await message.answer("❌ У вас нет доступа к этой команде.")

# Обработка добавления администратора
@dp.callback_query(F.data == "admin_add")
async def callback_admin_add(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещен", show_alert=True)
        return
    await callback.answer()
    await state.set_state(BotStates.admin_add_id)
    await callback.message.answer("✏️ Введите Telegram ID нового администратора (только цифры):")

@dp.message(BotStates.admin_add_id)
async def process_admin_id(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
        
    target_id = message.text.strip()
    if target_id.isdigit():
        add_admin(int(target_id))
        await message.answer(f"✅ Пользователь с ID `{target_id}` успешно добавлен в список администраторов!", parse_mode="Markdown", reply_markup=get_admin_menu())
        await state.clear()
    else:
        await message.answer("❌ Неверный формат ID. Пожалуйста, введите число (Telegram ID):")

# Обработка рассылки
@dp.callback_query(F.data == "admin_broadcast")
async def callback_admin_broadcast(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Доступ запрещен", show_alert=True)
        return
    await callback.answer()
    await state.set_state(BotStates.admin_newsletter)
    await callback.message.answer("✏️ Отправьте сообщение (текст, можно с форматированием), которое увидят ВСЕ пользователи бота:")

@dp.message(BotStates.admin_newsletter)
async def process_admin_newsletter(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
        
    broadcast_text = message.html_text
    users = get_all_users()
    
    await message.answer(f"🚀 Запускаю рассылку на {len(users)} пользователей...")
    await state.clear()
    
    success_count = 0
    for u_id in users:
        try:
            await bot.send_message(chat_id=u_id, text=broadcast_text, parse_mode="HTML")
            success_count += 1
            await asyncio.sleep(0.05)  # Защита от лимитов Telegram API
        except Exception as e:
            logging.error(f"Ошибка отправки пользователю {u_id}: {e}")
            
    await message.answer(f"📊 **Рассылка завершена!**
Успешно отправлено: {success_count} из {len(users)}", parse_mode="Markdown", reply_markup=get_admin_menu())

# --- ЗАПУСК БОТА ---
async def main():
    logging.basicConfig(level=logging.INFO)
    init_db()
    print("🤖 Бот дизайн-студии успешно запущен!")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Бот остановлен.")