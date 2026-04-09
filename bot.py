import telebot
import sqlite3
import random
import threading
import re
from datetime import datetime, timedelta
from telebot import types

# --- НАСТРОЙКИ ---
TOKEN = '8772900264:AAGvd0hwvzO7oLykPBJ87xHd5AlKYqBvTDw'
bot = telebot.TeleBot(TOKEN)

CAT_PHOTOS = [f"https://cataas.com/cat?v={i}&type=medium&extension=.jpg" for i in range(50)]
# Гифки с котиками (окончание .jpg для корректного отображения в Telegram как анимации)
HUNT_GIFS = [
    "https://media.giphy.com/media/v1.Y2lkPTc5MGI3NjExNHJpbmZic3B6bmh6NXp6NXp6NXp6NXp6NXp6NXp6NXp6NXp6NXp6JmVwPXYxX2ludGVybmFsX2dpZl9ieV9pZCZjdD1n/3o72FfM5HJydzaMpfW/giphy.jpg",
    "https://media.giphy.com/media/v1.Y2lkPTc5MGI3NjExNHJpbmZic3B6bmh6NXp6NXp6NXp6NXp6NXp6NXp6NXp6NXp6NXp6JmVwPXYxX2ludGVybmFsX2dpZl9ieV9pZCZjdD1n/13CoXDiaCcC2EA/giphy.jpg"
]

# --- БАЗА ДАННЫХ ---
def init_db():
    conn = sqlite3.connect('pets_bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pets (
            user_id INTEGER, chat_id INTEGER, pet_id INTEGER, name TEXT,
            birth_date TEXT, hunger INTEGER, mood INTEGER, last_fed TEXT,
            last_hunt TEXT, photo_url TEXT, food INTEGER DEFAULT 0, level INTEGER DEFAULT 1,
            free_hunt_used INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, chat_id)
        )
    ''')
    # Добавляем колонку для бесплатной охоты, если её нет (для совместимости)
    try:
        cursor.execute('ALTER TABLE pets ADD COLUMN free_hunt_used INTEGER DEFAULT 0')
    except:
        pass
    conn.commit()
    conn.close()

def get_pet(user_id, chat_id):
    conn = sqlite3.connect('pets_bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM pets WHERE user_id = ? AND chat_id = ?', (user_id, chat_id))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            'user_id': row[0], 'chat_id': row[1], 'pet_id': row[2], 'name': row[3],
            'birth_date': datetime.fromisoformat(row[4]), 'hunger': row[5], 'mood': row[6],
            'last_fed': datetime.fromisoformat(row[7]), 'last_hunt': datetime.fromisoformat(row[8]),
            'photo_url': row[9], 'food': row[10], 'level': row[11], 'free_hunt_used': row[12]
        }
    return None

def save_pet(user_id, chat_id, pet_id, name, birth_date, hunger, mood, last_fed, last_hunt, photo_url, food, level, free_hunt_used=0):
    conn = sqlite3.connect('pets_bot.db')
    cursor = conn.cursor()

    # Логика автоматического повышения уровня и НАГРАД
    current_level = level
    next_level_cost = get_level_cost(current_level)

    while hunger >= next_level_cost and current_level < 10:
        current_level += 1
        # Награды при достижении уровня
        if current_level >= 6:
            mood = min(10, mood + 8)
            hunger += 22
            food += 14
        else:
            mood = min(10, mood + 4)
            hunger += 12
            food += 10
        next_level_cost = get_level_cost(current_level)

    cursor.execute('INSERT OR REPLACE INTO pets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                  (user_id, chat_id, pet_id, name,
                   birth_date.isoformat() if isinstance(birth_date, datetime) else birth_date,
                   hunger, mood,
                   last_fed.isoformat() if isinstance(last_fed, datetime) else last_fed,
                   last_hunt.isoformat() if isinstance(last_hunt, datetime) else last_hunt,
                   photo_url, food, current_level, free_hunt_used))
    conn.commit()
    conn.close()

def get_level_cost(level):
    costs = {1: 20, 2: 50, 3: 150, 4: 500, 5: 1500, 6: 5000, 7: 15000, 8: 40000, 9: 85000}
    return costs.get(level, 999999)

# --- НОВЫЕ ОБРАБОТЧИКИ (ИНФО И ПРИЮТ) ---

@bot.message_handler(func=lambda m: m.text.lower() == "дать котенка в приют")
def shelter_request(message):
    pet = get_pet(message.from_user.id, message.chat.id)
    if not pet:
        bot.reply_to(message, "У вас пока нет котика в этом чате. Чтобы его завести, напишите «взять котика»!")
        return

    markup = types.InlineKeyboardMarkup()
    btn_yes = types.InlineKeyboardButton("✅ Да, я уверен", callback_data=f"confirm_shelter_{pet['pet_id']}")
    btn_no = types.InlineKeyboardButton("❌ Нет, оставить", callback_data="cancel_shelter")
    markup.add(btn_yes, btn_no)

    bot.reply_to(message, f"😿 Вы уверены, что хотите отдать котика {pet['name']} в приют? Это действие нельзя отменить!", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_shelter_") or call.data == "cancel_shelter")
def shelter_confirm(call):
    if call.data == "cancel_shelter":
        bot.edit_message_text("Фух! Котик остается с вами. ❤️", call.message.chat.id, call.message.message_id)
        return

    user_id, chat_id = call.from_user.id, call.message.chat.id
    conn = sqlite3.connect('pets_bot.db')
    cursor = conn.cursor()
    cursor.execute('DELETE FROM pets WHERE user_id = ? AND chat_id = ?', (user_id, chat_id))
    conn.commit()
    conn.close()
    bot.edit_message_text("💔 Котик был успешно передан в приют. Мы найдем ему новый дом.", call.message.chat.id, call.message.message_id)

# --- ПЕРЕНОС КОТА ПО ID ---

@bot.message_handler(func=lambda m: m.text.lower().startswith("перенести кота"))
def transfer_by_id(message):
    user_id = message.from_user.id
    new_chat_id = message.chat.id

    try:
        # Извлекаем ID кошки из текста
        target_id = int(re.search(r'\d+', message.text).group())
    except:
        bot.reply_to(message, "Пожалуйста, укажите ID кота! Например: `перенести кота 123`", parse_mode="Markdown")
        return

    conn = sqlite3.connect('pets_bot.db')
    cursor = conn.cursor()
    # Ищем кота с таким ID у этого пользователя в любом чате
    cursor.execute('SELECT chat_id, name, food FROM pets WHERE user_id = ? AND pet_id = ?', (user_id, target_id))
    old_pet = cursor.fetchone()

    if not old_pet:
        bot.reply_to(message, f"❌ Котик с ID {target_id} не найден в вашем распоряжении.")
        conn.close()
        return

    old_chat_id, pet_name, current_food = old_pet

    if old_chat_id == new_chat_id:
        bot.reply_to(message, "Этот котик уже находится в этом чате!")
        conn.close()
        return

    if current_food < 1000:
        bot.reply_to(message, f"❌ Для переноса нужно 1000 кошачьего корма. У котика сейчас {current_food} 🥓.")
        conn.close()
        return

    # Проверяем, нет ли уже кота в ЭТОМ чате (в чате А)
    cursor.execute('SELECT name FROM pets WHERE user_id = ? AND chat_id = ?', (user_id, new_chat_id))
    if cursor.fetchone():
        bot.reply_to(message, "🐱 В этом чате у вас уже есть котик! Нельзя иметь двух котов в одном чате.")
        conn.close()
        return

    # Выполняем перенос и списываем корм
    new_food = current_food - 1000
    cursor.execute('UPDATE pets SET chat_id = ?, food = ? WHERE user_id = ? AND pet_id = ?', (new_chat_id, new_food, user_id, target_id))
    conn.commit()
    conn.close()

    bot.reply_to(message, f"🚛 Успешно! Котик **{pet_name}** переехал в этот чат за 1000 🥓!", parse_mode="Markdown")

# --- ОБНОВЛЕННЫЕ КОМАНДЫ ИГРЫ ---

@bot.message_handler(commands=['info', 'help'])
def info_cmd(message):
    info_text = (
        "🐱 **МурБот — Полный справочник команд**\n\n"
        "🐾 **Первые шаги:**\n"
        "— `взять котика`: Найти котенка на улице.\n"
        "— `дать имя котенку [имя]`: Назвать вашего друга.\n\n"
        "⚙️ **Управление и статус:**\n"
        "— `статус` / `котик`: Проверить состояние, уровень и узнать **ID кота**.\n"
        "— `покормить` / `дать лакомство`: Накормить кота (раз в 5 часов).\n"
        "— `перенести кота [ID]`: Забрать кота из другого чата (Цена: 1000 🥓).\n"
        "— `дать котенка в приют`: Удалить котика навсегда (требует подтверждения).\n\n"
        "🏹 **Активности:**\n"
        "— `охота за мышами`: Охота за кормом (первый раз **бесплатно**! Далее с 3 уровня за 2 🥓).\n\n"
        "🏆 **Рейтинги:**\n"
        "— `топ котиков`: Самые опытные коты чата.\n"
        "— `топ кормов`: Самые богатые хозяева.\n\n"
        "🎁 **Награды:** При каждом уровне котик получает бонусы к настроению, еде и голоду!"
    )
    bot.reply_to(message, info_text, parse_mode="Markdown")

@bot.message_handler(func=lambda m: m.text.lower() in ["посмотреть на котенка", "мой котик", "статус", "мой кот", "состояние", "котик", "кот"])
def show_pet(message):
    pet = get_pet(message.from_user.id, message.chat.id)
    if not pet:
        bot.reply_to(message, "У вас нет котика! Напишите «взять котика», чтобы завести друга.")
        return

    now = datetime.now()
    total_days = (now - pet['birth_date']).days
    years = total_days // 90
    cost = get_level_cost(pet['level'])

    status = (f"😼 Ваш котёнок {pet['name']}:\n"
              f"🆔 **ID кота: {pet['pet_id']}**\n\n"
              f"🌟 Уровень: {pet['level']} (Прогресс: {pet['hunger']}/{cost}🥩)\n"
              f"🎂 Возраст: {years} лет\n\n"
              f"🥩 Шкала голода: {pet['hunger']}\n"
              f"🙂 Настроение: {pet['mood']}/10\n"
              f"🥓 Корм в запасе: {pet['food']}\n")

    if pet['free_hunt_used'] == 0:
        status += "\n🎁 **Доступен 1 бесплатный поход на охоту!**"

    if pet['last_hunt'] > now:
        diff = pet['last_hunt'] - now
        status += f"\n\n🏹 Котик на охоте! Вернется через {int(diff.total_seconds() // 60)} мин."
    elif pet['name'] != "Без имени" and (now > pet['last_fed'] + timedelta(hours=5)):
        status += "\n\nПокормите котенка! ⚠️"

    bot.send_photo(message.chat.id, pet['photo_url'], caption=status, parse_mode="Markdown")

@bot.message_handler(func=lambda m: m.text.lower() in ["охота за мышами", "охота"])
def hunt_cmd(message):
    user_id, chat_id = message.from_user.id, message.chat.id
    pet = get_pet(user_id, chat_id)
    if not pet:
        bot.reply_to(message, "У вас нет котика! Напишите «взять котика», чтобы охотиться.")
        return

    # Проверка условий охоты
    if pet['free_hunt_used'] == 0:
        is_free = True
    elif pet['level'] < 3:
        bot.reply_to(message, "🔒 Охота доступна только с 3 уровня! (Ваша бесплатная попытка уже использована).")
        return
    else:
        if pet['food'] < 2:
            bot.reply_to(message, "❌ Для охоты нужно 2 кошачьих корма 🥓.")
            return
        is_free = False

    now = datetime.now()
    if pet['last_hunt'] > now:
        bot.reply_to(message, "Котик еще восстанавливается или уже на охоте!")
        return

    # Списываем стоимость, если не бесплатно
    current_food = pet['food'] if is_free else pet['food'] - 2
    new_free_status = 1 if is_free else pet['free_hunt_used']

    event = random.choices(['small', 'mid', 'big', 'huge', 'dog'], weights=[40, 30, 15, 5, 10])[0]

    if event == 'dog':
        lost_m_val = int(pet['mood'] * 0.6)
        lost_h_val = int(pet['hunger'] * 0.6)
        unlock_time = now + timedelta(days=1)
        save_pet(user_id, chat_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger']-lost_h_val, pet['mood']-lost_m_val, pet['last_fed'], unlock_time, pet['photo_url'], current_food, pet['level'], new_free_status)
        bot.send_photo(chat_id, random.choice(HUNT_GIFS), caption=f"❗ ТРАГЕДИЯ! Котик попал в ловушку собаки и потерял настроение. Охота недоступна 1 день.")
        return

    hunt_settings = {
        'small': ("Маленькую мышь", 1, 2, 30),
        'mid': ("Среднюю мышь", 2, 4, 60),
        'big': ("Большую мышь", 4, 5, 90),
        'huge': ("Огромную мышь", 6, 6, 120)
    }
    res_name, m_p, f_p, time_m = hunt_settings[event]

    unlock_time = now + timedelta(minutes=time_m)
    save_pet(user_id, chat_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger'], pet['mood'], pet['last_fed'], unlock_time, pet['photo_url'], current_food, pet['level'], new_free_status)

    bot.send_photo(chat_id, random.choice(HUNT_GIFS), caption=f"🐈 {pet['name']} вышел на охоту за мышами!\nЧерез {time_m} мин. он вернется с добычей.")

    def finish():
        p = get_pet(user_id, chat_id)
        if p:
            save_pet(user_id, chat_id, p['pet_id'], p['name'], p['birth_date'], p['hunger'], min(10, p['mood']+m_p), p['last_fed'], datetime.now(), p['photo_url'], p['food']+f_p, p['level'], p['free_hunt_used'])
            bot.send_message(chat_id, f"🎉 ПОЗДРАВЛЯЕМ! Котик поймал {res_name}.\nНастроение: +{m_p}, Корм: +{f_p}🥓")

    threading.Timer(time_m * 60, finish).start()

# --- ВСЕ ОСТАЛЬНЫЕ ОБРАБОТЧИКИ ОСТАЮТСЯ БЕЗ ИЗМЕНЕНИЙ ---

@bot.message_handler(func=lambda m: m.text.lower() in ["взять кота", "найти кота", "найти котенка", "взять котенка", "завести кота", "завести котенка", "подобрать кота"])
def take_kitten(message):
    user_id, chat_id = message.from_user.id, message.chat.id
    if get_pet(user_id, chat_id):
        bot.reply_to(message, "У вас уже есть котик!")
        return
    place = random.choice(["на остановке", "у магазина", "у своего дома"])
    photo = random.choice(CAT_PHOTOS)
    now = datetime.now()
    save_pet(user_id, chat_id, random.randint(100000, 999999), "Без имени", now, 10, 5, now - timedelta(hours=6), now, photo, 0, 1, 0)
    bot.send_photo(chat_id, photo, caption=f"Ух ты!.. Вы подобрали котёнка {place}. 🥹\n\nНе забудьте дать имя! Команда «дать имя котенку имя»")

@bot.message_handler(func=lambda m: m.text.lower().startswith("дать имя котенку"))
def rename(message):
    user_id, chat_id = message.from_user.id, message.chat.id
    pet = get_pet(user_id, chat_id)
    if not pet:
        bot.reply_to(message, "У вас нет котика!")
        return
    new_name = message.text[16:].strip()
    if not new_name: return
    if pet['name'] == "Без имени":
        save_pet(user_id, chat_id, pet['pet_id'], new_name, pet['birth_date'], pet['hunger'], pet['mood'], pet['last_fed'], pet['last_hunt'], pet['photo_url'], pet['food'], pet['level'], pet['free_hunt_used'])
        bot.reply_to(message, f"😍 Теперь {new_name} будет жить с вами!")
    else:
        bot.reply_to(message, "Имя уже дано! Поменять его можно за 25 корма (в разработке).")

@bot.message_handler(func=lambda m: m.text.lower() in ["дать лакомство", "покормить"])
def feed_pet(message):
    user_id, chat_id = message.from_user.id, message.chat.id
    pet = get_pet(user_id, chat_id)
    if not pet:
        bot.reply_to(message, "У вас нет котика!")
        return
    now = datetime.now()
    if now < pet['last_fed'] + timedelta(hours=5):
        bot.reply_to(message, f"Котик {pet['name']} еще сыт!")
        return
    h_add, m_add = random.choice([(5, 2), (20, 3), (15, -2)])
    save_pet(user_id, chat_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger']+h_add, max(0, min(10, pet['mood']+m_add)), now, pet['last_hunt'], pet['photo_url'], pet['food'], pet['level'], pet['free_hunt_used'])
    bot.reply_to(message, f"Ням-ням! Голод: {pet['hunger']+h_add}, Настроение: {max(0, min(10, pet['mood']+m_add))}")

@bot.message_handler(func=lambda m: m.text.lower() == "топ котиков")
def top_cats(message):
    conn = sqlite3.connect('pets_bot.db')
    c = conn.cursor()
    c.execute('SELECT user_id, name, level FROM pets WHERE chat_id = ? ORDER BY level DESC LIMIT 10', (message.chat.id,))
    rows = c.fetchall()
    conn.close()
    res = "🏆 Топ котиков:\n"
    for i, r in enumerate(rows):
        res += f"{i+1}. {r[1]} — Ур. {r[2]}\n"
    bot.send_message(message.chat.id, res)

@bot.message_handler(func=lambda m: m.text.lower() == "топ кормов")
def top_food_cmd(message):
    conn = sqlite3.connect('pets_bot.db')
    c = conn.cursor()
    c.execute('SELECT user_id, name, food FROM pets WHERE chat_id = ? ORDER BY food DESC LIMIT 10', (message.chat.id,))
    rows = c.fetchall()
    conn.close()
    res = "🏆 Топ кормов:\n"
    for i, r in enumerate(rows):
        res += f"{i+1}. {r[1]} — {r[2]} 🥓\n"
    bot.send_message(message.chat.id, res)

@bot.message_handler(func=lambda m: m.chat.type == 'private', content_types=['text'])
def private_chat_handler(message):
    if message.text.lower() in ['/info', '/help', 'инфо', 'помощь']:
        info_cmd(message)
    else:
        bot.reply_to(message, "Привет! Я работаю в чатах. Добавь меня туда и напиши «взять котика»! ☺️")

if __name__ == '__main__':
    init_db()
    print("Бот запущен...")
    # --- ДОБАВЛЕННЫЙ БЛОК ДЛЯ АДМИНА ---
ADMIN_ID = 6012392398  # <--- ЗАМЕНИТЕ НА ВАШ ТЕЛЕГРАМ ID

@bot.message_handler(commands=['admin'])
def admin_panel(message):
    if message.from_user.id != ADMIN_ID:
        return

    admin_text = (
        "⚡ **Админ-панель владельца**\n\n"
        "Вы можете изменять параметры любого кота через ID кота.\n"
        "Команда использования:\n"
        "`выдать [тип] [количество] [ID_кота]`\n\n"
        "**Типы:**\n"
        "— `корм` (добавить корм)\n"
        "— `ур` (установить уровень)\n"
        "— `опыт` (добавить в шкалу голода)\n\n"
        "Пример: `выдать корм 5000 123456`"
    )
    bot.reply_to(message, admin_text, parse_mode="Markdown")

@bot.message_handler(func=lambda m: m.from_user.id == ADMIN_ID and m.text.lower().startswith("выдать"))
def admin_give_resource(message):
    try:
        # Парсим команду: выдать корм 100 123456
        parts = message.text.split()
        if len(parts) < 4:
            bot.reply_to(message, "Ошибка! Формат: `выдать [тип] [кол-во] [ID_кота]`")
            return

        res_type = parts[1].lower()
        amount = int(parts[2])
        target_pet_id = int(parts[3])

        conn = sqlite3.connect('pets_bot.db')
        cursor = conn.cursor()

        # Сначала найдем владельца и данные кота по pet_id
        cursor.execute('SELECT user_id, chat_id FROM pets WHERE pet_id = ?', (target_pet_id,))
        row = cursor.fetchone()

        if not row:
            bot.reply_to(message, f"Кот с ID {target_pet_id} не найден.")
            conn.close()
            return

        u_id, c_id = row
        pet = get_pet(u_id, c_id)

        if res_type == "корм":
            save_pet(u_id, c_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger'], pet['mood'], pet['last_fed'], pet['last_hunt'], pet['photo_url'], pet['food'] + amount, pet['level'], pet['free_hunt_used'])
            msg = f"✅ Выдано {amount} корма коту {pet['name']} (ID: {target_pet_id})"

        elif res_type == "ур":
            save_pet(u_id, c_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger'], pet['mood'], pet['last_fed'], pet['last_hunt'], pet['photo_url'], pet['food'], amount, pet['free_hunt_used'])
            msg = f"✅ Установлен уровень {amount} коту {pet['name']} (ID: {target_pet_id})"

        elif res_type == "опыт":
            save_pet(u_id, c_id, pet['pet_id'], pet['name'], pet['birth_date'], pet['hunger'] + amount, pet['mood'], pet['last_fed'], pet['last_hunt'], pet['photo_url'], pet['food'], pet['level'], pet['free_hunt_used'])
            msg = f"✅ Добавлено {amount} опыта коту {pet['name']} (ID: {target_pet_id})"

        else:
            msg = "Неверный тип! Используйте: корм, ур, опыт."

        bot.reply_to(message, msg)
        conn.close()

    except Exception as e:
        bot.reply_to(message, f"Произошла ошибка: {e}")
# --- КОНЕЦ АДМИНСКОГО БЛОКА ---
    bot.infinity_polling()
