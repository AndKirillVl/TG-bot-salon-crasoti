import asyncio
import sqlite3
from datetime import datetime
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup)

TOKEN = ""
MASTER_ID =   # Telegram ID мастера, его покажет команда /id

SERVICES = ["Маникюр", "Педикюр", "Маникюр и педикюр"]
FMT = "%Y-%m-%d %H:%M"

db = sqlite3.connect("salon.db")
db.execute("""CREATE TABLE IF NOT EXISTS slots(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dt TEXT UNIQUE,
    client_id INTEGER, name TEXT, phone TEXT, service TEXT)""")
db.commit()

dp = Dispatcher()


class Form(StatesGroup):
    phone = State()      # клиент вводит телефон
    new_times = State()  # мастер вводит свободное время


def now():
    return datetime.now().strftime(FMT)


def nice(dt):
    return datetime.strptime(dt, FMT).strftime("%d.%m %H:%M")


def day_name(day):
    d = datetime.strptime(day, "%Y-%m-%d")
    week = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
    return f"{d:%d.%m} ({week[d.weekday()]})"


def button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def inline(buttons, width=1, back=None):
    rows = [buttons[i:i + width] for i in range(0, len(buttons), width)]
    if back:  # кнопка "Вернуться" всегда отдельной строкой
        rows.append([button("« Вернуться", back)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu(user_id):
    if user_id == MASTER_ID:
        names = ["Добавить время", "Расписание"]
    else:
        names = ["Записаться", "Мои записи"]
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=n) for n in names]],
        resize_keyboard=True)


@dp.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Здравствуйте! Выберите действие в меню.",
                   reply_markup=menu(m.from_user.id))


@dp.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш ID: <code>{m.from_user.id}</code>")


# ---------- Клиент ----------

@dp.message(F.text == "Записаться")
async def book(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Выберите услугу.", reply_markup=services_kb())


def services_kb():
    return inline([button(s, f"svc:{i}") for i, s in enumerate(SERVICES)])


@dp.callback_query(F.data == "services")
async def back_to_services(c: CallbackQuery):
    await c.message.edit_text("Выберите услугу.", reply_markup=services_kb())
    await c.answer()


@dp.callback_query(F.data.startswith("svc:"))
async def choose_day(c: CallbackQuery):
    svc = c.data.split(":")[1]
    days = db.execute(
        "SELECT DISTINCT substr(dt,1,10) FROM slots "
        "WHERE client_id IS NULL AND dt>? ORDER BY 1 LIMIT 30",
        (now(),)).fetchall()
    text = "Выберите день." if days else "Свободного времени пока нет."
    await c.message.edit_text(text, reply_markup=inline(
        [button(day_name(d), f"day:{svc}:{d}") for (d,) in days],
        3, back="services"))
    await c.answer()


def times_view(svc, day):
    rows = db.execute(
        "SELECT id, dt FROM slots WHERE client_id IS NULL "
        "AND dt>? AND dt LIKE ? ORDER BY dt",
        (now(), day + "%")).fetchall()
    text = "Выберите время." if rows else "На этот день мест уже нет."
    return text, inline(
        [button(dt[11:], f"slot:{svc}:{i}") for i, dt in rows],
        3, back=f"svc:{svc}")


@dp.callback_query(F.data.startswith("day:"))
async def choose_time(c: CallbackQuery):
    _, svc, day = c.data.split(":")
    text, kb = times_view(svc, day)
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


@dp.callback_query(F.data.startswith("slot:"))
async def ask_phone(c: CallbackQuery, state: FSMContext):
    _, svc, slot_id = c.data.split(":")
    row = db.execute("SELECT dt FROM slots WHERE id=?",
                     (int(slot_id),)).fetchone()
    if not row:
        await c.answer("Это время уже недоступно.")
        return
    await state.set_state(Form.phone)
    await state.update_data(slot_id=int(slot_id), service=SERVICES[int(svc)],
                            svc=svc, day=row[0][:10])
    kb = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text="Отправить мой номер", request_contact=True)],
        [KeyboardButton(text="Вернуться")]])
    await c.message.edit_text(f"Вы выбрали {nice(row[0])}.")
    await c.message.answer("Отправьте номер телефона кнопкой или напишите его.",
                           reply_markup=kb)
    await c.answer()


@dp.message(Form.phone, F.text == "Вернуться")
async def back_from_phone(m: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    await m.answer("Возвращаемся к выбору времени.",
                   reply_markup=menu(m.from_user.id))
    text, kb = times_view(data["svc"], data["day"])
    await m.answer(text, reply_markup=kb)


@dp.message(F.text == "Мои записи")
async def my_bookings(m: Message, state: FSMContext):
    await state.clear()
    rows = db.execute(
        "SELECT id, dt, service FROM slots WHERE client_id=? AND dt>? "
        "ORDER BY dt", (m.from_user.id, now())).fetchall()
    if not rows:
        await m.answer("У вас нет предстоящих записей.")
        return
    text = "\n".join(f"{nice(dt)}, {s}" for _, dt, s in rows)
    await m.answer(text, reply_markup=inline(
        [button(f"Отменить {nice(dt)}", f"cancel:{i}") for i, dt, _ in rows]))


@dp.callback_query(F.data.startswith("cancel:"))
async def client_cancel(c: CallbackQuery, bot: Bot):
    slot_id = int(c.data.split(":")[1])
    row = db.execute(
        "SELECT dt, name, service FROM slots "
        "WHERE id=? AND client_id=? AND dt>?",
        (slot_id, c.from_user.id, now())).fetchone()
    if not row:
        await c.answer("Запись не найдена.")
        return
    free_slot(slot_id)
    await c.message.edit_text(f"Запись на {nice(row[0])} отменена.")
    await notify(bot, MASTER_ID,
                 f"Отмена: {nice(row[0])}, {escape(row[1])}, {row[2]}")
    await c.answer()


def free_slot(slot_id):
    db.execute("UPDATE slots SET client_id=NULL, name=NULL, phone=NULL, "
               "service=NULL WHERE id=?", (slot_id,))
    db.commit()


async def notify(bot, user_id, text):
    try:
        await bot.send_message(user_id, text)
    except Exception as e:
        print("Не удалось отправить сообщение:", e)


# ---------- Мастер ----------

@dp.message(F.text == "Добавить время", F.from_user.id == MASTER_ID)
async def add_time(m: Message, state: FSMContext):
    await state.set_state(Form.new_times)
    kb = ReplyKeyboardMarkup(resize_keyboard=True,
                             keyboard=[[KeyboardButton(text="Вернуться")]])
    await m.answer("Напишите дату и время через пробел, например\n"
                   "<code>25.12 10:00 12:30 15:00</code>", reply_markup=kb)


@dp.message(Form.new_times, F.text == "Вернуться")
async def back_from_adding(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Вы в главном меню.", reply_markup=menu(m.from_user.id))


def days_view():
    days = db.execute(
        "SELECT DISTINCT substr(dt,1,10) FROM slots WHERE dt>=? "
        "ORDER BY 1 LIMIT 60", (now()[:10],)).fetchall()
    text = "Выберите день." if days else "Расписание пустое."
    return text, inline(
        [button(day_name(d), f"view:{d}") for (d,) in days], 3)


@dp.message(F.text == "Расписание", F.from_user.id == MASTER_ID)
async def schedule(m: Message, state: FSMContext):
    await state.clear()
    text, kb = days_view()
    await m.answer(text, reply_markup=kb)


@dp.callback_query(F.data == "days", F.from_user.id == MASTER_ID)
async def back_to_days(c: CallbackQuery):
    text, kb = days_view()
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


def day_view(day):
    rows = db.execute(
        "SELECT id, dt, client_id, name, phone, service FROM slots "
        "WHERE dt LIKE ? ORDER BY dt", (day + "%",)).fetchall()
    lines, buttons = [f"<b>{day_name(day)}</b>"], []
    for slot_id, dt, client, name, phone, service in rows:
        time = dt[11:]
        if client:
            lines.append(f'{time} <a href="tg://user?id={client}">'
                         f"{escape(name)}</a>, {escape(phone)}, {service}")
            buttons.append(button(f"Отменить запись {time}", f"drop:{slot_id}"))
        else:
            lines.append(f"{time} свободно")
            buttons.append(button(f"Удалить {time}", f"drop:{slot_id}"))
    return "\n".join(lines), inline(buttons, back="days")


@dp.callback_query(F.data.startswith("view:"), F.from_user.id == MASTER_ID)
async def view_day(c: CallbackQuery):
    text, kb = day_view(c.data.split(":")[1])
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


@dp.callback_query(F.data.startswith("drop:"), F.from_user.id == MASTER_ID)
async def drop(c: CallbackQuery, bot: Bot):
    slot_id = int(c.data.split(":")[1])
    row = db.execute("SELECT dt, client_id FROM slots WHERE id=?",
                     (slot_id,)).fetchone()
    if not row:
        await c.answer("Это время уже удалено.")
        return
    dt, client = row
    if client:
        # сначала отменяем запись, время остаётся свободным
        free_slot(slot_id)
        await notify(bot, client, f"Мастер отменил вашу запись на {nice(dt)}. "
                                  "Выберите другое время.")
    else:
        db.execute("DELETE FROM slots WHERE id=?", (slot_id,))
        db.commit()
    text, kb = day_view(dt[:10])
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer("Готово.")


# ---------- Ввод текста (должен стоять после кнопок меню) ----------

@dp.message(Form.new_times, F.text, F.from_user.id == MASTER_ID)
async def save_times(m: Message, state: FSMContext):
    try:
        date, *times = m.text.replace(",", " ").split()
        if not times:
            raise ValueError
        day, month = map(int, date.split("."))
        today = datetime.now()
        year = today.year + ((month, day) < (today.month, today.day))
        slots = []
        for t in times:
            hour, minute = map(int, t.split(":"))
            slots.append(datetime(year, month, day, hour, minute).strftime(FMT))
    except ValueError:
        await m.answer("Не получилось разобрать. Пример: 25.12 10:00 12:30")
        return
    added = 0
    for dt in slots:
        if dt > now():
            added += db.execute("INSERT OR IGNORE INTO slots(dt) VALUES(?)",
                                (dt,)).rowcount
    db.commit()
    await state.clear()
    await m.answer(f"Добавлено окон: {added}",
                   reply_markup=menu(m.from_user.id))


@dp.message(Form.phone, F.contact | F.text)
async def save_booking(m: Message, state: FSMContext, bot: Bot):
    phone = m.contact.phone_number if m.contact else m.text.strip()
    digits = sum(ch.isdigit() for ch in phone)
    if not 7 <= digits <= 15 or len(phone) > 25:
        await m.answer("Проверьте номер и отправьте ещё раз.")
        return
    data = await state.get_data()
    await state.clear()
    name = m.from_user.full_name
    # условие client_id IS NULL не даёт двоим занять одно время
    cur = db.execute(
        "UPDATE slots SET client_id=?, name=?, phone=?, service=? "
        "WHERE id=? AND client_id IS NULL AND dt>?",
        (m.from_user.id, name, phone, data["service"],
         data["slot_id"], now()))
    db.commit()
    if cur.rowcount == 0:
        await m.answer("Это время уже занято, выберите другое.",
                       reply_markup=menu(m.from_user.id))
        return
    dt = db.execute("SELECT dt FROM slots WHERE id=?",
                    (data["slot_id"],)).fetchone()[0]
    await m.answer(f"Вы записаны на {nice(dt)}. Услуга: {data['service']}.",
                   reply_markup=menu(m.from_user.id))
    await notify(bot, MASTER_ID,
                 f"Новая запись: {nice(dt)}, {escape(name)}, "
                 f"{escape(phone)}, {data['service']}")


async def main():
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
