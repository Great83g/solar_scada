"""Authenticated TLS transport, shared by setup and the report worker."""
import smtplib
import ssl


def connect(config):
    context = ssl.create_default_context()
    if config["mode"] == "ssl":
        smtp = smtplib.SMTP_SSL(config["host"], config["port"], timeout=20, context=context)
    elif config["mode"] == "starttls":
        smtp = smtplib.SMTP(config["host"], config["port"], timeout=20)
    else:
        raise ValueError("Неизвестный режим TLS")
    try:
        if config["mode"] == "starttls":
            smtp.starttls(context=context)
        code, response = smtp.ehlo()
        if not 200 <= code < 300:
            raise smtplib.SMTPHeloError(code, response)
        if config["user"]:
            smtp.login(config["user"], config["password"])
    except BaseException:
        smtp.close()
        raise
    return smtp
