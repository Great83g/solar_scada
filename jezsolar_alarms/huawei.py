"""Huawei Solar Inverter Modbus Interface Definitions V3.0, issue 01, tables 1 and 5-1."""
from contextlib import closing

# Each line corresponds to the next bit, starting at the least significant bit.
WORDS = (
    (
        (2001, "major", "Высокое входное напряжение строки"),
        (2002, "major", "Дуга в цепи постоянного тока"),
        (2011, "major", "Обратная полярность строки"),
        (2012, "warning", "Обратный ток строки"),
        (2013, "warning", "Отклонение мощности строки"),
        (2021, "major", "Ошибка самопроверки защиты от дуги"),
        (2031, "major", "Замыкание фазы на защитное заземление"),
        (2032, "major", "Потеря сети"),
        (2033, "major", "Низкое напряжение сети"),
        (2034, "major", "Высокое напряжение сети"),
        (2035, "major", "Перекос напряжений сети"),
        (2036, "major", "Повышенная частота сети"),
        (2037, "major", "Пониженная частота сети"),
        (2038, "major", "Нестабильная частота сети"),
        (2039, "major", "Сверхток на выходе"),
        (2040, "major", "Высокая постоянная составляющая выходного тока"),
    ),
    (
        (2051, "major", "Аномальный дифференциальный ток"),
        (2061, "major", "Ошибка заземления"),
        (2062, "major", "Низкое сопротивление изоляции"),
        (2063, "minor", "Перегрев"),
        (2064, "major", "Неисправность устройства"),
        (2065, "minor", "Ошибка обновления или несовместимые версии"),
        (2066, "warning", "Истёк срок лицензии"),
        (61440, "minor", "Неисправность блока мониторинга"),
        (2067, "major", "Неисправность измерителя мощности"),
        (2068, "minor", "Неисправность аккумулятора"),
        (2070, "major", "Активное обнаружение островного режима"),
        (2071, "major", "Пассивное обнаружение островного режима"),
        (2072, "major", "Кратковременное перенапряжение на стороне AC"),
        (2075, "warning", "Замыкание порта периферии"),
        (2077, "major", "Перегрузка автономного выхода"),
        (2080, "major", "Ошибка конфигурации фотомодулей"),
    ),
    (
        (2081, "warning", "Ошибка оптимизатора"),
        (2085, "minor", "Сбой встроенной функции PID"),
        (2014, "major", "Высокое напряжение строки относительно земли"),
        (2086, "major", "Неисправность наружного вентилятора"),
        (2069, "major", "Обратная полярность аккумулятора"),
        (2082, "major", "Ошибка контроллера сетевого и автономного режима"),
        (2015, "warning", "Потеря фотоэлектрической строки"),
        (2087, "major", "Неисправность внутреннего вентилятора"),
        (2088, "major", "Неисправность защиты постоянного тока"),
    ),
)


def active_bits(words):
    for index, value in enumerate(words):
        for bit in range(16):
            if value & (1 << bit):
                address = 32008 + index
                if bit < len(WORDS[index]):
                    code, level, label = WORDS[index][bit]
                    title = f"Huawei {code} · {label}"
                else:
                    level, title = "warning", f"Huawei · регистр {address}, бит {bit}"
                yield f"{address}.{bit}", level, title


def read(client, unit, address, count):
    result = client.read_holding_registers(address, count=count, device_id=unit)
    if result.isError() or len(result.registers) != count or any(
            not isinstance(word, int) or not 0 <= word < 65535 for word in result.registers):
        raise ValueError("нет достоверного значения")
    return result.registers


def sample(host, units, factory=None, errors=None):
    if factory is None:
        from pymodbus.client import ModbusTcpClient
        from pymodbus.exceptions import ModbusException
        factory = ModbusTcpClient
        errors = (OSError, ValueError, ModbusException)
    unavailable = {unit: (None, "нет ответа SmartLogger") for unit in units}
    if not host:
        return {unit: (None, "не указан адрес SmartLogger") for unit in units}
    try:
        with closing(factory(host, port=502, timeout=1.5, retries=0)) as client:
            if not client.connect():
                return unavailable
            for unit in units:
                try:
                    if read(client, unit, 30070, 1)[0] != 109:
                        unavailable[unit] = None, "модель SUN2000-215KTL-H0 не подтверждена"
                        continue
                    unavailable[unit] = read(client, unit, 32008, 3), ""
                except errors:
                    unavailable[unit] = None, "нет достоверного ответа по регистрам"
    except errors:
        pass
    return unavailable
