"""
xauusd_numeric_bot.py
======================
Полностью автономный бот: тянет ТОЛЬКО реальные цифры из настоящих
бесплатных API (без ИИ в контуре, без риска выдумать данные) и шлёт
сводку в Telegram. Рассчитан на запуск по расписанию через GitHub Actions
(cron), но можно запускать и вручную для проверки.

ЧТО ЭТОТ БОТ УМЕЕТ САМ, БЕЗ ЧЕЛОВЕКА И БЕЗ ИИ:
  - Живая цена золота (gold-api.com)
  - Реальная (TIPS) доходность 10-летних облигаций (FRED)
  - Широкий индекс доллара (FRED, DTWEXBGS — честный аналог DXY, не сам DXY)
  - Последние факт/прогноз по CPI, NFP (BLS), PCE (FRED PCEPI)
  - Последний отчёт COT по золоту (CFTC, Socrata API)
  - Автоматическая классификация каждого фактора на Бычий/Медвежий/
    Нейтральный на основе реального сравнения с предыдущей точкой
    (не выдуманных чисел — см. функции classify_*)

ЧЕГО ЭТОТ БОТ НЕ ДЕЛАЕТ (осознанно, чтобы не выдумывать):
  - Не считает "вероятность решения ФРС" (нет бесплатного API у CME FedWatch)
  - Не даёт сигналов BUY/SELL и не прогнозирует цену — только счёт факторов
    ("уклон") как контекст, явно помечено что это не рекомендация

НУЖНЫЕ СЕКРЕТЫ (задаются в GitHub Secrets репозитория, см. ниже список):
  TELEGRAM_BOT_TOKEN   - токен бота от @BotFather
  TELEGRAM_CHAT_ID     - куда слать (личный чат или канал)
  FRED_API_KEY         - бесплатный ключ https://fred.stlouisfed.org/docs/api/api_key.html
  BLS_API_KEY          - бесплатный ключ https://www.bls.gov/developers/home.htm (не обязателен,
                          но без ключа лимит намного ниже и без него часто падает)

ИСТОРИЯ ИЗМЕНЕНИЙ:
  14.07.2026 — убран BEA_API_KEY (PCE теперь через FRED, надёжнее и без
  риска перепутать номер строки в таблице), добавлен DXY-прокси, добавлена
  классификация факторов на бычьи/медвежьи/нейтральные с реальными
  сравнениями вместо единого текстового сообщения по каждому показателю.

ВАЖНО ПРО ЭТОТ ФАЙЛ:
  Я (Claude) не могу протестировать этот скрипт "живьём" в этом чате — у
  меня нет ваших API-ключей и нет доступа к Telegram. Структура и
  эндпоинты проверены по документации и актуальному веб-поиску на момент
  написания, но перед боевым использованием обязательно прогоните хотя бы
  один раз вручную (`python xauusd_numeric_bot.py`) и проверьте, что
  сообщение реально пришло и цифры выглядят разумно.
"""

import os
import sys
import json
import time
import requests
from datetime import datetime, timezone, timedelta

# ============================================================
# КОНФИГ / СЕКРЕТЫ (берутся из переменных окружения — GitHub Secrets)
# ============================================================
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
FRED_API_KEY = os.environ.get("FRED_API_KEY")
BLS_API_KEY = os.environ.get("BLS_API_KEY", "")  # опционален, но лучше иметь

TASHKENT_TZ = timezone(timedelta(hours=5))

# ============================================================
# КАЛЕНДАРЬ ДЛЯ БОЛЬШИХ НАПОМИНАНИЙ (заглавными буквами в Telegram)
# Обновлять вручную по мере появления новых подтверждённых дат.
# ============================================================
REMINDER_EVENTS = [
    {"date": "2026-11-06", "label": "NFP за октябрь (BLS)"},
    {"date": "2026-11-10", "label": "CPI за октябрь (BLS)"},
    {"date": "2026-11-18", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2026-11-25", "label": "PCE за октябрь (BEA)"},
    {"date": "2026-12-04", "label": "NFP за ноябрь (BLS)"},
    {"date": "2026-12-08", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2026-12-09", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2026-12-10", "label": "CPI за ноябрь (BLS)"},
    {"date": "2026-12-30", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-01-08", "label": "NFP за декабрь (BLS)"},
    {"date": "2027-01-13", "label": "CPI за декабрь (BLS)"},
    {"date": "2027-01-26", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-01-27", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-02-05", "label": "NFP за январь (BLS)"},
    {"date": "2027-02-11", "label": "CPI за январь (BLS)"},
    {"date": "2027-02-17", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-03-05", "label": "NFP за февраль (BLS)"},
    {"date": "2027-03-10", "label": "CPI за февраль (BLS)"},
    {"date": "2027-03-16", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-03-17", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-04-02", "label": "NFP за март (BLS)"},
    {"date": "2027-04-07", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-04-13", "label": "CPI за март (BLS)"},
    {"date": "2027-04-27", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-04-28", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-05-07", "label": "NFP за апрель (BLS)"},
    {"date": "2027-05-12", "label": "CPI за апрель (BLS)"},
    {"date": "2027-05-19", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-06-04", "label": "NFP за май (BLS)"},
    {"date": "2027-06-08", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-06-09", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-06-10", "label": "CPI за май (BLS)"},
    {"date": "2027-06-30", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-07-02", "label": "NFP за июнь (BLS)"},
    {"date": "2027-07-14", "label": "CPI за июнь (BLS)"},
    {"date": "2027-07-27", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-07-28", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-08-06", "label": "NFP за июль (BLS)"},
    {"date": "2027-08-11", "label": "CPI за июль (BLS)"},
    {"date": "2027-08-18", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-09-03", "label": "NFP за август (BLS)"},
    {"date": "2027-09-14", "label": "CPI за август (BLS)"},
    {"date": "2027-09-14", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-09-15", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-10-06", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-10-08", "label": "NFP за сентябрь (BLS)"},
    {"date": "2027-10-14", "label": "CPI за сентябрь (BLS)"},
    {"date": "2027-10-26", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-10-27", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-11-05", "label": "NFP за октябрь (BLS)"},
    {"date": "2027-11-10", "label": "CPI за октябрь (BLS)"},
    {"date": "2027-11-17", "label": "Минутки FOMC — протокол предыдущего заседания"},
    {"date": "2027-12-03", "label": "NFP за ноябрь (BLS)"},
    {"date": "2027-12-07", "label": "FOMC — решение по ставке, день 1"},
    {"date": "2027-12-08", "label": "FOMC — решение + пресс-конференция"},
    {"date": "2027-12-10", "label": "CPI за ноябрь (BLS)"},
    {"date": "2027-12-29", "label": "Минутки FOMC — протокол предыдущего заседания"},
]


def _is_market_closed_at(dt) -> bool:
    """Чистая функция без побочных эффектов — принимает конкретный момент
    времени, а не всегда 'сейчас'. Нужна, чтобы переиспользовать логику
    выходных для расчёта 'первый открытый день месяца' (см.
    build_token_hygiene_reminder), а не только для гейта в main()."""
    wd, hr = dt.weekday(), dt.hour  # 0=Пн ... 5=Сб, 6=Вс
    if wd == 5 and hr >= 2:
        return True
    if wd == 6:
        return True
    if wd == 0 and hr < 3:
        return True
    return False


def is_market_closed() -> bool:
    """Рынок золота закрыт с субботы 02:00 до понедельника 03:00 по Ташкенту
    (тот же паттерн, что и в старых ботах проекта — см. project_context.md)."""
    now = datetime.now(TASHKENT_TZ)
    return _is_market_closed_at(now)


# ============================================================
# 1. ЦЕНА ЗОЛОТА (gold-api.com — уже проверенный источник в проекте)
# ============================================================
def fetch_gold_price(max_retries=3, delay_seconds=5):
    """С повторными попытками — единичный сетевой сбой (например, разовый
    DNS-глюк у раннера GitHub Actions, как было 12.07.2026) не должен
    оставлять сводку без цены."""
    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            r = requests.get("https://api.gold-api.com/price/XAU", timeout=15)
            r.raise_for_status()
            data = r.json()
            price = data.get("price") or data.get("price_usd")
            if price is not None:
                return float(price)
            last_error = "в ответе API нет поля price"
        except Exception as e:
            last_error = e
        print(f"[WARN] Попытка {attempt}/{max_retries} получить цену золота не удалась: {last_error}")
        if attempt < max_retries:
            time.sleep(delay_seconds)
    print(f"[WARN] Все {max_retries} попытки получить цену золота не удались. Последняя ошибка: {last_error}")
    return None


# ============================================================
# 2. ДОХОДНОСТИ ОБЛИГАЦИЙ И ДОЛЛАР (FRED — официальный API ФРБ Сент-Луиса)
#    DGS10     = номинальная доходность 10-летних Treasury
#    DFII10    = реальная доходность 10-летних TIPS
#    DTWEXBGS  = широкий индекс доллара ФРС (не то же самое, что ICE DXY,
#                который смотрят трейдеры, но честный бесплатный аналог —
#                называем его прямо так, без вранья про "это DXY")
# ============================================================
def fetch_fred_series(series_id: str, lookback_points: int = 22):
    """Возвращает (текущее_значение, дата, значение_около_месяца_назад).
    lookback_points=22 — примерно месяц торговых дней назад для дневных
    рядов (DGS10, DFII10); для месячных рядов (DTWEXBGS) это может
    захватить больше одного периода, но нам достаточно "предыдущая
    доступная точка" для сравнения направления."""
    if not FRED_API_KEY:
        print(f"[WARN] FRED_API_KEY не задан, пропускаю {series_id}")
        return None, None, None
    url = "https://api.stlouisfed.org/fred/series/observations"
    params = {
        "series_id": series_id,
        "api_key": FRED_API_KEY,
        "file_type": "json",
        "sort_order": "desc",
        "limit": lookback_points,
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()
        obs = [o for o in r.json().get("observations", []) if o.get("value") != "."]
        if not obs:
            return None, None, None
        latest_val = float(obs[0]["value"])
        latest_date = obs[0]["date"]
        prev_val = float(obs[-1]["value"]) if len(obs) > 1 else None
        return latest_val, latest_date, prev_val
    except Exception as e:
        print(f"[WARN] Не удалось получить {series_id} из FRED: {e}")
        return None, None, None


def fetch_fred_yoy(series_id: str, n_points: int = 13):
    """Год к году — берём точку сейчас и точку 12 периодов назад (для
    месячных рядов вроде PCEPI это ровно 12 месяцев) и считаем % сами."""
    if not FRED_API_KEY:
        print(f"[WARN] FRED_API_KEY не задан, пропускаю {series_id}")
        return None
    url = "https://api.stlouisfed.org/fred/series/observations"
    params = {
        "series_id": series_id,
        "api_key": FRED_API_KEY,
        "file_type": "json",
        "sort_order": "desc",
        "limit": n_points,
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()
        obs = [o for o in r.json().get("observations", []) if o.get("value") != "."]
        if len(obs) < n_points:
            print(f"[WARN] Недостаточно точек для YoY по {series_id}: получено {len(obs)}, нужно {n_points}")
            return None
        latest = float(obs[0]["value"])
        year_ago = float(obs[n_points - 1]["value"])
        yoy = (latest - year_ago) / year_ago * 100
        return round(yoy, 2), obs[0]["date"]
    except Exception as e:
        print(f"[WARN] Не удалось получить YoY для {series_id} из FRED: {e}")
        return None


# ============================================================
# 3. CPI / NFP (BLS — Bureau of Labor Statistics, официальный API)
#    Series IDs: CUUR0000SA0 = CPI-U (headline), CES0000000001 = Total Nonfarm Employment
#    NFP тут отдаёт УРОВЕНЬ занятости, не месячное изменение напрямую —
#    для изменения нужно брать разницу двух последних точек (сделано ниже).
# ============================================================
def fetch_bls_series(series_id: str, n_points: int = 2, years_back: int = 1):
    url = f"https://api.bls.gov/publicAPI/v2/timeseries/data/{series_id}"
    payload = {"seriesid": [series_id], "latest": "true" if n_points == 1 else "false"}
    if not n_points == 1:
        payload["startyear"] = str(datetime.now().year - years_back)
        payload["endyear"] = str(datetime.now().year)
    if BLS_API_KEY:
        payload["registrationkey"] = BLS_API_KEY
    try:
        r = requests.post(url, json=payload, timeout=20)
        r.raise_for_status()
        result = r.json()
        if result.get("status") != "REQUEST_SUCCEEDED":
            print(f"[WARN] BLS API вернул ошибку для {series_id}: {result.get('message')}")
            return []
        series = result["Results"]["series"][0]["data"]
        return series[:n_points]
    except Exception as e:
        print(f"[WARN] Не удалось получить {series_id} из BLS: {e}")
        return []


_RU_MONTHS_EN = {"January": "январь", "February": "февраль", "March": "март", "April": "апрель",
                 "May": "май", "June": "июнь", "July": "июль", "August": "август",
                 "September": "сентябрь", "October": "октябрь", "November": "ноябрь", "December": "декабрь"}
_RU_MONTHS_NUM = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
                  "сентябрь", "октябрь", "ноябрь", "декабрь"]


def ru_cpi_period(label: str) -> str:
    """'September 2026 (примечание…)' -> 'сентябрь 2026 (примечание…)'."""
    for en, ru in _RU_MONTHS_EN.items():
        if label.startswith(en):
            return ru + label[len(en):]
    return label


def ru_date_period(date_str) -> str:
    """'2026-10-01' -> 'октябрь 2026' (пусто, если формат неожиданный)."""
    try:
        y, m = int(str(date_str)[:4]), int(str(date_str)[5:7])
        return f"{_RU_MONTHS_NUM[m]} {y}"
    except Exception:
        return ""



def fetch_cpi_yoy():
    """CPI год к году: (yoy, «Месяц Год», yoy_месяц_назад) или None.

    ИСПРАВЛЕНО 20.11.2026: BLS не публиковал CPI за октябрь 2025 (пауза в работе правительства),
    в API это месяц со значением "-". Раньше бот брал точку «12 позиций назад» по индексу и падал
    с ValueError на этом "-" (после выхода октябрьского CPI 10.11.2026). Теперь точки с пустыми
    значениями пропускаются, а базу ищем строго по тому же месяцу прошлого года. Если базы нет
    (октябрь 2026 к октябрю 2025) — берём последний месяц, для которого год к году посчитать можно.
    """
    points = fetch_bls_series("CUUR0000SA0", n_points=48, years_back=3)
    values, names = {}, {}
    for pt in points:
        try:
            period = pt["period"]
            if not period.startswith("M") or period == "M13":
                continue
            key = (int(pt["year"]), int(period[1:]))
            values[key] = float(pt["value"])
            names[key] = pt["periodName"]
        except (KeyError, ValueError, TypeError):
            continue   # пустое значение ("-") или неожиданный формат — пропускаем
    if not values:
        return None

    def yoy_for(key):
        base = values.get((key[0] - 1, key[1]))
        if base is None or key not in values:
            return None
        return (values[key] - base) / base * 100

    def prev_month(key):
        y, m = key
        return (y - 1, 12) if m == 1 else (y, m - 1)

    first_try = key = max(values)
    for _ in range(3):
        if yoy_for(key) is not None:
            break
        key = prev_month(key)
    else:
        return None
    note = ""
    if key != first_try:
        ru = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
              "сентябрь", "октябрь", "ноябрь", "декабрь"]
        note = f" (год к году за {ru[first_try[1]]} {first_try[0]} посчитать нельзя: нет базы)"
    yoy = yoy_for(key)
    prev_yoy = yoy_for(prev_month(key))
    if prev_yoy is None:
        prev_yoy = yoy
    return round(yoy, 2), f"{names[key]} {key[0]}{note}", round(prev_yoy, 2)


def fetch_nfp_change():
    """NFP — изменение занятости за последний месяц, в формате "+57K".

    ОКОНЧАТЕЛЬНО ПОДТВЕРЖДЕНО живым тестом 09.07.2026 (см. debug-лог):
    latest=158984.0, prev=158927.0, diff=57.0 — ровно совпадает с реальным
    известным значением "+57K". BLS-серия CES0000000001 действительно
    в тысячах человек, как и предполагалось изначально. Разница берётся
    как есть, без умножения и без деления."""
    points = fetch_bls_series("CES0000000001", n_points=2)
    if len(points) < 2:
        return None
    latest = float(points[0]["value"])
    prev = float(points[1]["value"])
    change_thousands = round(latest - prev)
    period_label = f"{points[0]['periodName']} {points[0]['year']}"
    return change_thousands, period_label


# ============================================================
# 4. PCE (BEA — Bureau of Economic Analysis, официальный API)
# ============================================================
def fetch_pce_yoy():
    """PCE год к году — headline (общий).

    ИСПРАВЛЕНО: раньше брал таблицу BEA T20804 с LineNumber=1, предполагая,
    что это headline-агрегат — но реальный тестовый прогон 13.07.2026 дал
    -4.02%, что явно неправдоподобно (настоящий headline PCE положительный,
    около +4%). Судя по всему, LineNumber=1 в этой таблице — не общий
    показатель, а конкретная подкатегория (например, товары длительного
    пользования, где дефляция — обычное дело, отсюда и минус). Вместо того
    чтобы гадать правильный номер строки, переключился на FRED — у них есть
    прямой, однозначный ряд PCEPI (тот же показатель ФРС, что публикует
    BEA, просто уже без риска перепутать категорию), и FRED уже проверенно
    работает в этом боте для доходностей."""
    return fetch_fred_yoy("PCEPI")


def fetch_dxy_proxy():
    """Индекс доллара — через FRED (DTWEXBGS, Nominal Broad U.S. Dollar
    Index). ВАЖНО: это НЕ тот же самый ICE DXY, который обычно смотрят
    трейдеры (у него нет бесплатного API) — это отдельный, тоже официальный
    и реальный индекс от ФРС, но с другой корзиной валют. Называем его
    честно "широкий индекс доллара (ФРС)", а не "DXY", чтобы не повторить
    ошибку с "выдачей за то, чем это не является". Обновляется раз в
    рабочий день."""
    latest, date, prev = fetch_fred_series("DTWEXBGS", lookback_points=10)
    return latest, date, prev


# ============================================================
# 5. COT ПО ЗОЛОТУ (CFTC Socrata API — бесплатно, без ключа)
#    Disaggregated Futures Only report, отфильтрован по золоту (COMEX)
# ============================================================
def fetch_cot_gold():
    url = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
    params = {
        "$where": "market_and_exchange_names like 'GOLD%COMMODITY EXCHANGE%'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": 1,
    }
    try:
        r = requests.get(url, params=params, timeout=20)
        r.raise_for_status()
        rows = r.json()
        return rows[0] if rows else None
    except Exception as e:
        print(f"[WARN] Не удалось получить COT из CFTC: {e}")
        return None


def _fred_last_two(series_id: str):
    """Два последних значения ряда FRED: (последнее, предыдущее, дата) или None."""
    if not FRED_API_KEY:
        return None
    try:
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", params={
            "series_id": series_id, "api_key": FRED_API_KEY, "file_type": "json",
            "sort_order": "desc", "limit": 10}, timeout=15)
        r.raise_for_status()
        obs = [o for o in r.json().get("observations", []) if o.get("value") not in (".", None)]
        if len(obs) < 2:
            return None
        return float(obs[0]["value"]), float(obs[1]["value"]), obs[0]["date"]
    except Exception as e:
        print(f"[WARN] FRED {series_id}: {e}")
        return None


def _vix_zone(v: float) -> str:
    if v < 15: return "🟢 спокойно"
    if v < 20: return "🟢 норма"
    if v < 25: return "🟡 тревожно"
    if v < 30: return "🟠 высокий страх"
    if v < 40: return "🔴 паника"
    return "🔴 экстремальная паника"


def _sp_zone(pct: float) -> str:
    if pct > -0.5: return "🟢 обычные колебания"
    if pct > -1.2: return "🟡 небольшое снижение"
    if pct > -2.0: return "🟠 заметное падение"
    if pct > -3.0: return "🔴 сильное падение"
    return "🔴 обвал"


def build_market_stress_line() -> str:
    """Строка про S&P 500 и VIX для сводки (закрытие предыдущего дня, FRED)."""
    sp = _fred_last_two("SP500")
    vx = _fred_last_two("VIXCLS")
    parts = []
    if sp:
        chg = (sp[0] - sp[1]) / sp[1] * 100
        parts.append(f"S&P 500 {sp[0]:,.0f} ({chg:+.2f}% за день — {_sp_zone(chg)})".replace(",", " "))
    if vx:
        parts.append(f"VIX {vx[0]:.1f} (было {vx[1]:.1f}) — {_vix_zone(vx[0])}")
    if not parts:
        return ""
    return ("\n📈 <b>Рынок акций (закрытие):</b>\n• " + "\n• ".join(parts) +
            "\n(VIX: до 20 — норма, 20–25 — тревожно, 25–30 — высокий страх, выше 30 — паника. "
            "S&P 500: падение от −1.2% за день — повод быть бдительным.)")


# ============================================================
# СБОРКА СООБЩЕНИЯ
# ============================================================

# ============================================================
# БОЛЬШИЕ НАПОМИНАНИЯ (заглавными буквами) — про важные даты и про
# гигиену GitHub-токена. Не требуют state-файла: просто математика дат.
# ============================================================
def build_event_reminders():
    today = datetime.now(TASHKENT_TZ).date()
    window = 7 if is_weekend_prep_day() else 3   # в выходные показываем события всей предстоящей недели
    reminders = []
    for event in REMINDER_EVENTS:
        event_date = datetime.strptime(event["date"], "%Y-%m-%d").date()
        days_until = (event_date - today).days
        label_upper = event["label"].upper()
        if 0 < days_until <= window:
            reminders.append(
                f"⚠️ <b>ЧЕРЕЗ {days_until} ДН. ВЫХОДИТ: {label_upper}</b>\n"
                f"Дата: {event_date.strftime('%d.%m.%Y')}\n\n"
                f"ПОСЛЕ ВЫХОДА ЭТИХ ДАННЫХ СТОИТ ПОПРОСИТЬ «ОБНОВИ ДАШБОРД»."
            )
        elif -2 <= days_until <= 0:
            reminders.append(
                f"🔔 <b>{label_upper} УЖЕ ВЫШЕЛ</b> ({event_date.strftime('%d.%m.%Y')})\n\n"
                f"ЕСЛИ ЕЩЁ НЕ ПРОСИЛИ ОБНОВИТЬ ДАШБОРД — СЕЙЧАС САМОЕ ВРЕМЯ."
            )
    return reminders


def build_token_hygiene_reminder():
    """Раз в месяц — напоминание проверить GitHub-токен.

    ИСПРАВЛЕНО: раньше проверяло строго 'today.day == 1' — если 1-е число
    попадало на закрытый рынком день (суббота/воскресенье), бот в этот
    день вообще не запускал отправку (см. is_market_closed в main()), и
    напоминание молча пропадало на весь месяц. Теперь ищем ПЕРВЫЙ
    открытый день месяца (проверяем 1, 2, 3 числа по очереди) и шлём
    именно в этот день — 1-го, 2-го или 3-го, смотря по обстоятельствам."""
    now = datetime.now(TASHKENT_TZ)
    first_open_day = None
    for day_num in range(1, 4):  # у длинных выходных на стыке месяцев больше 2 дней подряд не бывает
        candidate = now.replace(day=day_num, hour=12, minute=0, second=0, microsecond=0)
        if not _is_market_closed_at(candidate):
            first_open_day = day_num
            break
    if first_open_day is not None and now.day == first_open_day:
        return (
            f"🔐 <b>ЕЖЕМЕСЯЧНОЕ НАПОМИНАНИЕ: ПРОВЕРЬТЕ GITHUB-ТОКЕН</b>\n\n"
            f"Зайдите в Settings → Developer settings → Personal access tokens "
            f"и убедитесь, что токен ещё нужен, не истёк и не выдан с более "
            f"широкими правами, чем требуется (для этого проекта достаточно "
            f"Contents: Read/write)."
        )
    return None


def is_weekend_prep_day():
    """Суббота или воскресенье по Ташкенту — «подготовка к неделе»."""
    return datetime.now(TASHKENT_TZ).weekday() in (5, 6)


def is_full_report_day():
    """Полную сводку шлём в субботу и воскресенье (чтобы подготовиться к понедельнику,
    пока рынок закрыт). В будни бот только проверяет напоминания о событиях (см. main()),
    чтобы не спамить одними и теми же цифрами каждый день.

    ИСПРАВЛЕНО 18.12.2026: GitHub запускает бота с большим опозданием (запуск «воскресенья» мог
    случиться в 03:31 понедельника по Ташкенту и сводка пропадала). Поэтому окно сводки:
    суббота, воскресенье и утро понедельника до 12:00 по Ташкенту."""
    now = datetime.now(TASHKENT_TZ)
    return now.weekday() in (5, 6) or (now.weekday() == 0 and now.hour < 12)


# ============================================================
# СБОРКА СООБЩЕНИЯ — С ГРУППИРОВКОЙ ПО БЫЧЬИ/МЕДВЕЖЬИ/НЕЙТРАЛЬНЫЕ
# Каждый фактор классифицируется на основе РЕАЛЬНОГО сравнения с
# предыдущей точкой (не выдуманных чисел) — см. классификаторы ниже.
# Пороги для NFP/COT — простые, объяснённые прямо в тексте сообщения,
# не выдаются за точную науку.
# ============================================================

def classify_yield(latest, prev):
    """Реальная доходность облигаций: растёт -> медвежий (конкурент золота
    сильнее), падает -> бычий. Порог 0.02 п.п., чтобы шум не считался
    движением."""
    if latest is None or prev is None:
        return None
    diff = latest - prev
    if diff > 0.02:
        return "bearish", f"выросла до {latest:.2f}% (с {prev:.2f}%) — деньги уходят в облигации"
    elif diff < -0.02:
        return "bullish", f"упала до {latest:.2f}% (с {prev:.2f}%) — облигации менее выгодны"
    return "neutral", f"почти без изменений ({latest:.2f}%)"


def classify_dxy(latest, prev):
    """Индекс доллара: растёт -> медвежий для золота (доллар крепче,
    золото дороже для остального мира), падает -> бычий."""
    if latest is None or prev is None:
        return None
    diff_pct = (latest - prev) / prev * 100
    if diff_pct > 0.15:
        return "bearish", f"вырос на {diff_pct:.2f}% ({latest:.1f}) — золото дороже для мира"
    elif diff_pct < -0.15:
        return "bullish", f"упал на {abs(diff_pct):.2f}% ({latest:.1f}) — золото дешевле для мира"
    return "neutral", f"почти без изменений ({latest:.1f})"


def classify_nfp(value):
    """NFP: мало новых рабочих мест -> бычий (слабая экономика, ФРС мягче),
    много -> медвежий. Пороги условные, обычная норма ~100-150K.

    ИСПРАВЛЕНО: было захардкожено "+", из-за чего отрицательные значения
    (потеря рабочих мест) отображались как "+-23К" — теперь используется
    формат {value:+}, который сам ставит правильный знак (+ для
    положительных, − для отрицательных)."""
    if value is None:
        return None
    if value < 100:
        return "bullish", f"{value:+}К, мало — слабая экономика, ФРС смягчится"
    elif value > 150:
        return "bearish", f"{value:+}К, много — сильная экономика, ФРС жёстче"
    return "neutral", f"{value:+}К, в пределах нормы"


def classify_cot(long_pos, short_pos):
    """COT: сильный перевес в лонг -> бычий (но с оговоркой про риск
    перегрева, см. текст ниже)."""
    if long_pos is None or short_pos is None:
        return None
    total = long_pos + short_pos
    if total == 0:
        return None
    long_share = long_pos / total * 100
    if long_share > 70:
        return "bullish", f"{long_share:.0f}% в лонге — крупные игроки скупают золото"
    elif long_share < 30:
        return "bearish", f"{long_share:.0f}% в лонге — крупные игроки распродают"
    return "neutral", f"{long_share:.0f}% в лонге — позиции сбалансированы"


VERDICT_EMOJI = {"bullish": "🟢", "bearish": "🔴", "neutral": "🟡"}
VERDICT_LABEL = {"bullish": "Бычий", "bearish": "Медвежий", "neutral": "Нейтральный"}
REACTION_TAG = {"bullish": "золото растёт", "bearish": "золото падает", "neutral": "эффект смешанный"}


def build_messages():
    now_str = datetime.now(TASHKENT_TZ).strftime("%d.%m.%Y %H:%M")

    price = fetch_gold_price()
    price_str = f"${price:,.2f}" if price else "н/д"

    real_yield, real_date, real_prev = fetch_fred_series("DFII10")
    dxy, dxy_date, dxy_prev = fetch_dxy_proxy()
    cpi = fetch_cpi_yoy()
    nfp = fetch_nfp_change()
    pce = fetch_pce_yoy()
    cot = fetch_cot_gold()

    mm_long = mm_short = None
    if cot:
        try:
            mm_long = int(cot.get("m_money_positions_long_all", 0))
            mm_short = int(cot.get("m_money_positions_short_all", 0))
        except (ValueError, TypeError):
            pass

    # Классификация каждого фактора
    factors = []  # список (ключ, вердикт, причина, строка_с_описанием)

    yield_verdict = classify_yield(real_yield, real_prev)
    if yield_verdict:
        v, reason = yield_verdict
        factors.append(("Реальная доходность 10-летних облигаций", v, reason))

    dxy_verdict = classify_dxy(dxy, dxy_prev)
    if dxy_verdict:
        v, reason = dxy_verdict
        factors.append(("Доллар", v, reason))

    nfp_verdict = classify_nfp(nfp[0]) if nfp else None
    if nfp_verdict:
        v, reason = nfp_verdict
        factors.append(("Рабочие места", v, reason))

    cot_verdict = classify_cot(mm_long, mm_short)
    if cot_verdict:
        v, reason = cot_verdict
        factors.append(("Хедж-фонды", v, reason))

    # CPI и PCE — намеренно всегда нейтральные: инфляция двулика для золота
    # (давит на ставку, но золото же и защита от инфляции), не форсируем
    # ложную однозначность
    if cpi:
        cpi_val, cpi_label, cpi_prev = cpi
        cpi_period = ru_cpi_period(cpi_label.split(" (")[0])
        cpi_note = ""
        if " (" in cpi_label:   # у последнего месяца нет базы прошлого года (пауза 2025)
            cpi_note = "; " + cpi_label.split(" (", 1)[1].rstrip(")")
        factors.append(("CPI", "neutral",
                         f"{cpi_val}% год к году за {cpi_period} (месяцем ранее {cpi_prev}%){cpi_note} — "
                         f"двойной эффект: давит на ставку ФРС, но золото и защита от инфляции"))
    if pce:
        pce_val, pce_date = pce
        pce_when = ru_date_period(pce_date)
        factors.append(("PCE", "neutral", f"{pce_val}%" + (f" за {pce_when}" if pce_when else "") + " — тот же двойной эффект"))

    bullish = [f for f in factors if f[1] == "bullish"]
    bearish = [f for f in factors if f[1] == "bearish"]
    neutral = [f for f in factors if f[1] == "neutral"]

    if len(bullish) > len(bearish):
        tilt_label, tilt_emoji = "БЫЧИЙ", "🟢"
    elif len(bearish) > len(bullish):
        tilt_label, tilt_emoji = "МЕДВЕЖИЙ", "🔴"
    else:
        tilt_label, tilt_emoji = "БАЛАНС", "🟡"
    strength = "СЛАБО " if abs(len(bullish) - len(bearish)) <= 1 else ""

    lines = [
        f"🥇 <b>XAUUSD — сводка</b> ({now_str}, Ташкент)",
        ("🗓 <b>Подготовка к неделе:</b> рынок закрыт, цена — на закрытие пятницы." if is_weekend_prep_day() else None),
        "",
        f"{tilt_emoji} <b>УКЛОН СЕЙЧАС: {strength}{tilt_label} ({len(bullish)} против {len(bearish)})</b>",
    ]
    lines = [x for x in lines if x is not None]

    if bullish:
        lines.append(f"\n🟢 <b>Бычьи ({len(bullish)}):</b>")
        for name, v, reason in bullish:
            lines.append(f"• {name} {reason} → <b>{REACTION_TAG[v]}</b>")
    if bearish:
        lines.append(f"\n🔴 <b>Медвежьи ({len(bearish)}):</b>")
        for name, v, reason in bearish:
            lines.append(f"• {name} {reason} → <b>{REACTION_TAG[v]}</b>")
    if neutral:
        lines.append(f"\n🟡 <b>Нейтральные ({len(neutral)}):</b>")
        for name, v, reason in neutral:
            lines.append(f"• {name} {reason} → {REACTION_TAG[v]}")

    stress_line = build_market_stress_line()
    if stress_line:
        lines.append(stress_line)
    lines.append(f"\n📌 Дашборд: https://topshoh.github.io/xauusd-telegram-bot/dashboard.html")
    lines.append(f"💰 Цена: <b>{price_str}</b>")
    lines.append("\nℹ️ Не финансовый совет. Подробнее — в дашборде или спросите здесь.")

    return ["\n".join(lines)]



# ============================================================
# ОТДЕЛЬНОЕ СООБЩЕНИЕ: еженедельный отчёт COT (как блок в дашборде)
# ============================================================
COT_GROUPS = [
    ("Managed Money (хедж-фонды, «умные деньги»)",
     ("m_money_positions_long_all",), ("m_money_positions_short_all",)),
    ("Swap Dealers (банки)",
     ("swap_positions_long_all", "swap__positions_long_all"),
     ("swap__positions_short_all", "swap_positions_short_all")),
    ("Producer/Merchant (производители золота)",
     ("prod_merc_positions_long", "prod_merc_positions_long_all"),
     ("prod_merc_positions_short", "prod_merc_positions_short_all")),
]


def _fmt(n, signed=False):
    """Число с пробелами между тысячами (148 634), при signed — со знаком."""
    return (f"{n:+,}" if signed else f"{n:,}").replace(",", " ")


def _cot_val(row, keys):
    for k in keys:
        if row is not None and k in row and row[k] not in (None, ""):
            try:
                return int(float(row[k]))
            except ValueError:
                pass
    return None


def fetch_cot_two_reports():
    """Два последних отчёта COT, чтобы посчитать изменение за неделю."""
    url = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
    params = {
        "$where": "market_and_exchange_names like 'GOLD%COMMODITY EXCHANGE%'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": 2,
    }
    try:
        r = requests.get(url, params=params, timeout=20)
        r.raise_for_status()
        rows = r.json()
        return rows if rows else []
    except Exception as e:
        print(f"[WARN] COT-отчёт: не удалось получить данные CFTC: {e}")
        return []


def build_cot_report():
    """Возвращает текст сообщения с COT или None, если данные не получены."""
    rows = fetch_cot_two_reports()
    if not rows:
        return None
    cur = rows[0]
    prev = rows[1] if len(rows) > 1 else None
    try:
        report_date = datetime.strptime(cur["report_date_as_yyyy_mm_dd"][:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        report_date = "дата неизвестна"

    lines = [
        "📊 <b>COT — позиции крупных игроков по золоту</b>",
        f"Данные CFTC на {report_date} (отчёт выходит по пятницам, данные — на предыдущий вторник)",
        "",
    ]
    nets = {}
    found = 0
    for title, long_keys, short_keys in COT_GROUPS:
        lg, sh = _cot_val(cur, long_keys), _cot_val(cur, short_keys)
        if lg is None or sh is None:
            lines.append(f"<b>{title}</b>\n  нет данных в отчёте")
            continue
        found += 1
        net = lg - sh
        nets[title] = (lg, sh, net)
        plg, psh = _cot_val(prev, long_keys), _cot_val(prev, short_keys)
        if plg is not None and psh is not None:
            d = net - (plg - psh)
            delta = f" (за неделю {_fmt(d, True)})"
        else:
            delta = ""
        lines.append(
            f"<b>{title}</b>\n  Long {_fmt(lg)} · Short {_fmt(sh)} · Net {_fmt(net, True)}{delta}"
        )
    if found == 0:
        print("[WARN] COT-отчёт: ни одна группа не распознана, поля:", list(cur.keys())[:40])
        return None

    lines.append("")
    mm = nets.get(COT_GROUPS[0][0])
    sw = nets.get(COT_GROUPS[1][0])
    if mm and (mm[0] + mm[1]) > 0:
        pct = mm[0] / (mm[0] + mm[1]) * 100
        lines.append(f"• Хедж-фонды: {pct:.0f}% позиций — в лонге. Чем ближе к 100%, тем больше "
                     f"риск, что покупать уже некому, а при падении начнётся массовая фиксация.")
    if sw:
        lines.append("• Банки (Swap Dealers) почти всегда в шорте — это в основном хеджирование "
                     "клиентов. Резкий рост этого шорта называют топливом для short squeeze, "
                     "если цена пойдёт вверх.")
    lines.append("")
    lines.append("ℹ️ Это отчёт Futures Only (CFTC Socrata). В дашборде может быть Futures+Options — "
                 "цифры немного отличаются.")
    lines.append("📌 Дашборд: https://topshoh.github.io/xauusd-telegram-bot/dashboard.html")
    return "\n".join(lines)



# ============================================================
# СНИМОК ДАННЫХ И ОТЧЁТ «ЧТО ИЗМЕНИЛОСЬ ПОСЛЕ ВЫХОДА ДАННЫХ»
# (используется алерт-ботом: снимок до выхода NFP/CPI/PCE и после)
# ============================================================
def compute_snapshot():
    """Компактный JSON-совместимый снимок: цена, вердикты факторов, ключевые числа."""
    price = fetch_gold_price()
    real_yield, _, real_prev = fetch_fred_series("DFII10")
    dxy, _, dxy_prev = fetch_dxy_proxy()
    cpi = fetch_cpi_yoy()
    nfp = fetch_nfp_change()
    pce = fetch_pce_yoy()
    cot = fetch_cot_gold()
    mm_long = mm_short = None
    if cot:
        try:
            mm_long = int(cot.get("m_money_positions_long_all", 0))
            mm_short = int(cot.get("m_money_positions_short_all", 0))
        except (ValueError, TypeError):
            pass

    factors = {}
    for name, res in (("Реальная доходность 10-летних облигаций", classify_yield(real_yield, real_prev)),
                      ("Доллар", classify_dxy(dxy, dxy_prev)),
                      ("Рабочие места", classify_nfp(nfp[0]) if nfp else None),
                      ("Хедж-фонды", classify_cot(mm_long, mm_short))):
        if res:
            factors[name] = {"verdict": res[0], "text": res[1]}
    if cpi:
        factors["CPI"] = {"verdict": "neutral", "text": f"{cpi[0]}% за {ru_cpi_period(cpi[1].split(chr(32)+chr(40))[0])} (месяцем ранее {cpi[2]}%)"}
    if pce:
        factors["PCE"] = {"verdict": "neutral", "text": f"{pce[0]}%"}

    bull = sum(1 for f in factors.values() if f["verdict"] == "bullish")
    bear = sum(1 for f in factors.values() if f["verdict"] == "bearish")
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "price": price,
        "bullish": bull, "bearish": bear,
        "factors": factors,
        "raw": {
            "nfp": [nfp[0], nfp[1]] if nfp else None,
            "cpi": [cpi[0], cpi[1], cpi[2]] if cpi else None,
            "pce": pce[0] if pce else None,
            "real_yield": real_yield, "dxy": dxy,
            "cot_date": (cot or {}).get("report_date_as_yyyy_mm_dd", "")[:10] if cot else None,
        },
    }


def _tilt_text(bull, bear):
    if bull > bear:
        return f"🟢 бычий ({bull} против {bear})"
    if bear > bull:
        return f"🔴 медвежий ({bull} против {bear})"
    return f"🟡 баланс ({bull} против {bear})"


def release_detected(kind, before, after):
    """Появились ли в источниках новые данные по событию (kind: nfp / cpi / pce)."""
    b, a = (before or {}).get("raw", {}), (after or {}).get("raw", {})
    if kind == "nfp":
        return bool(a.get("nfp")) and a.get("nfp") != b.get("nfp")
    if kind == "cpi":
        return bool(a.get("cpi")) and a.get("cpi") != b.get("cpi")
    if kind == "pce":
        return a.get("pce") is not None and a.get("pce") != b.get("pce")
    return True


def build_change_report(event_name, before, after, title=None, names=None):
    """Сообщение «После выхода <событие> изменилось: …». before может быть None.
    title — свой заголовок (для еженедельных изменений); names — показывать только эти факторы."""
    head = title or f"🔄 <b>После выхода {html_escape(event_name)} изменилось:</b>"
    lines = [head, ""]
    if not before:
        lines.append("(Снимок «до выхода» не успел сохраниться — показываю текущие данные.)")
        lines.append(f"Уклон сейчас: {_tilt_text(after['bullish'], after['bearish'])}")
        for name, f in after["factors"].items():
            lines.append(f"• {name}: {f['text']} — {VERDICT_EMOJI[f['verdict']]} {VERDICT_LABEL[f['verdict']].lower()}")
    else:
        bt, at = _tilt_text(before["bullish"], before["bearish"]), _tilt_text(after["bullish"], after["bearish"])
        if (before["bullish"], before["bearish"]) != (after["bullish"], after["bearish"]):
            lines.append(f"<b>Общий уклон:</b> {bt} → {at}")
        else:
            lines.append(f"<b>Общий уклон не изменился:</b> {at}")
        lines.append("")
        changed = 0
        for name, f in after["factors"].items():
            if names is not None and name not in names:
                continue
            old = before["factors"].get(name)
            if old is None:
                lines.append(f"• <b>{name}:</b> новый показатель — {f['text']} ({VERDICT_EMOJI[f['verdict']]} {VERDICT_LABEL[f['verdict']].lower()})")
                changed += 1
            elif old["text"] != f["text"] or old["verdict"] != f["verdict"]:
                lines.append(
                    f"• <b>{name}:</b> было {old['text']} ({VERDICT_EMOJI[old['verdict']]} {VERDICT_LABEL[old['verdict']].lower()})\n"
                    f"   стало <b>{f['text']}</b> ({VERDICT_EMOJI[f['verdict']]} {VERDICT_LABEL[f['verdict']].lower()})")
                changed += 1
        if changed == 0:
            lines.append("Показатели из сводки остались прежними.")
    if before and before.get("price") and after.get("price"):
        pct = (after["price"] - before["price"]) / before["price"] * 100
        lines.append(f"\n💰 <b>Цена золота:</b> ${before['price']:,.2f} → ${after['price']:,.2f} ({pct:+.2f}%)")
    elif after.get("price"):
        lines.append(f"\n💰 <b>Цена золота:</b> ${after['price']:,.2f}")
    lines.append("\n📌 Дашборд: https://topshoh.github.io/xauusd-telegram-bot/dashboard.html")
    lines.append("ℹ️ Не финансовый совет. Чтобы обновить дашборд, напишите мне «обнови дашборд».")
    return "\n".join(lines)


def html_escape(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")



# ============================================================
# ОТПРАВКА В TELEGRAM
# ============================================================
def send_telegram_message(text: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[ERROR] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID не заданы — не могу отправить.")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
    try:
        r = requests.post(url, json=payload, timeout=15)
        r.raise_for_status()
        return True
    except Exception as e:
        print(f"[ERROR] Не удалось отправить сообщение в Telegram: {e}")
        print(f"[ERROR] Ответ сервера: {getattr(e, 'response', None) and e.response.text}")
        return False


# ============================================================
# САМОДИАГНОСТИКА: итог запуска и предупреждения попадают в аннотации запуска GitHub Actions
# (видны через API, не требуют чтения логов)
# ============================================================
_DIAG = {"sent": 0, "total": 0, "warns": []}


class _Tee:
    def __init__(self, orig):
        self._orig = orig

    def write(self, text):
        self._orig.write(text)
        for line in str(text).splitlines():
            if ("[WARN]" in line or "[ERROR]" in line) and len(_DIAG["warns"]) < 8:
                _DIAG["warns"].append(line.strip()[:200])
        return len(text)

    def flush(self):
        self._orig.flush()

    def __getattr__(self, name):
        return getattr(self._orig, name)


def _annotate(level, text):
    one = str(text).replace("%", "%25").replace("\r", "").replace("\n", " ")[:400]
    print(f"::{level} title=XAUUSD numeric::{one}")


def main():
    force_test = os.environ.get("FORCE_TEST_RUN", "").lower() == "true"
    if is_market_closed() and not force_test and not is_weekend_prep_day():
        print("Рынок закрыт — сообщение не отправляется. "
              "(Чтобы протестировать, запустите workflow с FORCE_TEST_RUN=true.)")
        return
    if force_test:
        print("⚠️ FORCE_TEST_RUN включён — игнорирую проверку на закрытый рынок (тестовый прогон).")

    # Собираем все сообщения-кандидаты: сначала напоминания (важные, идут первыми),
    # затем полную сводку — но только по понедельникам либо когда есть хотя бы
    # одно напоминание (иначе бот молчит, чтобы не спамить).
    messages = []

    errors = []

    def safe(label, fn, default=None):
        try:
            return fn()
        except Exception as exc:   # не роняем весь запуск из-за одной части
            import traceback
            traceback.print_exc()
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
            return default

    event_reminders = safe("напоминания о событиях", build_event_reminders, [])
    messages.extend(event_reminders)

    token_reminder = safe("напоминание про токен", build_token_hygiene_reminder)
    if token_reminder:
        messages.append(token_reminder)

    # Полная сводка только в субботу/воскресенье (или по ручному запуску). В будни перед событием
    # приходит короткое напоминание, а изменения данных ловит алерт-бот («🔔 изменения»).
    full_report_triggered = is_full_report_day() or force_test
    if full_report_triggered:
        messages.extend(safe("основная сводка", build_messages, []))
        cot_msg = safe("отчёт COT", build_cot_report)
        if cot_msg:
            messages.append(cot_msg)
    else:
        print("Сегодня будний день: полная сводка не нужна (только напоминания, если они есть).")

    if errors:
        messages.append("⚠️ <b>Бот не смог собрать часть сообщений</b> (остальное отправлено):\n"
                        + "\n".join("• " + html_escape(e)[:300] for e in errors)
                        + "\n\nНапишите мне «бот выдаёт ошибку», я исправлю.")

    if not messages:
        print("Сообщений к отправке нет.")
        return

    print(f"---- Сформировано {len(messages)} сообщений ----")
    sent_count = 0
    for i, msg in enumerate(messages, start=1):
        print(f"--- Сообщение {i}/{len(messages)} ({len(msg)} символов) ---")
        print(msg)
        ok = send_telegram_message(msg)
        if ok:
            sent_count += 1
        else:
            print(f"[ERROR] Сообщение {i} не отправилось, останавливаюсь, чтобы не слать в неправильном порядке.")
            break
        time.sleep(1.5)  # пауза между сообщениями, чтобы Telegram не посчитал это спамом
    print(f"Отправлено {sent_count} из {len(messages)} сообщений.")
    _DIAG["sent"], _DIAG["total"] = sent_count, len(messages)


if __name__ == "__main__":
    sys.stdout = _Tee(sys.stdout)
    try:
        main()
    except Exception as _exc:
        _annotate("error", f"Падение: {type(_exc).__name__}: {_exc}")
        raise
    else:
        _annotate("notice", f"Запуск завершён: отправлено {_DIAG['sent']} из {_DIAG['total']} сообщений, предупреждений {len(_DIAG['warns'])}")
        for _w in _DIAG["warns"][:5]:
            _annotate("warning", _w)
