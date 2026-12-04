from contextlib import closing
import getpass
import sqlite3
import sys
import django

django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from . import otp


def main():
    otp.init(settings.OTP_FILE)
    username = input("Логин существующего сотрудника в SCADA: ").strip()
    User = get_user_model()
    try:
        user = User._default_manager.get_by_natural_key(username)
    except User.DoesNotExist:
        sys.exit("Пользователь не найден.")
    active = otp.version(settings.OTP_FILE, user.pk)
    if sys.argv[1:] == ["remove"]:
        with closing(sqlite3.connect(settings.OTP_FILE)) as db, db:
            db.execute("DELETE FROM device WHERE uid=?",(str(user.pk),))
        print("Внешний доступ отозван.")
        return
    if not user.is_active:
        sys.exit("Учётная запись отключена.")
    if active and input("Заменить привязку телефона и завершить прежние внешние сеансы? [y/N] ").lower() != "y":
        return
    secret=otp.new_secret()
    print("В аутентификаторе добавьте ключ вручную: JezSolar /", username,
          "\nТип: по времени, 6 цифр, 30 секунд. Ключ:",secret)
    step=otp.match(secret,getpass.getpass("Код с вашего телефона: ").strip())
    if step is None:
        sys.exit("Код не совпал. Привязка не сохранена.")
    otp.store(settings.OTP_FILE,user.pk,secret,step)
    print("Готово. Для первого входа дождитесь следующего кода.")


if __name__ == "__main__":
    main()
