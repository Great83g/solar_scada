"""Run as the dashboard's service user with its existing settings, streaming the verified CSV on stdin."""
import hashlib
import sys
MONTHS = [22648,23804,24398,15766,29122,31790,36602,37092]
STAGE = """
CREATE TEMP TABLE f_input (
 stamp timestamptz NOT NULL CHECK(stamp>='2025-11-01 00:00:00+05' AND stamp<'2026-07-01 00:00:00+05'),
 device text NOT NULL, sn text NOT NULL, logger_sn text NOT NULL,
 p numeric NOT NULL, d numeric NOT NULL CHECK(d>=0), e numeric NOT NULL CHECK(e>=0),
 CHECK(mod(extract(epoch FROM stamp),300)=0),
 PRIMARY KEY(stamp,sn)
) ON COMMIT DROP
"""
def load(cur, stream, sql, expected_digest):
    cur.execute("SELECT current_database()")
    if cur.fetchone()[0] != 'solar_scada':
        raise ValueError('Ожидалась база solar_scada')
    cur.execute(STAGE)
    checksum = hashlib.sha256()
    with cur.copy("COPY f_input (stamp,device,sn,logger_sn,p,d,e) FROM STDIN WITH (FORMAT csv, HEADER true)") as writer:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            checksum.update(chunk)
            writer.write(chunk)
    if checksum.hexdigest() != expected_digest:
        raise ValueError('Контрольная сумма CSV изменилась')
    cur.execute("ANALYZE f_input")
    cur.execute("""SELECT to_char(stamp AT TIME ZONE 'Asia/Almaty','YYYY-MM'),count(*),count(DISTINCT sn)
                   FROM f_input GROUP BY 1 ORDER BY 1""")
    months=cur.fetchall()
    if [n for _,n,_ in months] != MONTHS or any(units!=6 for _,_,units in months):
        raise ValueError(f'Количество строк по месяцам отличается от проверенного архива: {months}')
    cur.execute(sql)
    cur.execute("SELECT metric,n FROM f_result ORDER BY metric")
    result=dict(cur.fetchall())
    for label, n in result.items():
        print(f'{label}: {n}', flush=True)
    cur.execute("SELECT to_char(stamp AT TIME ZONE 'Asia/Almaty','YYYY-MM-DD HH24:MI'),sn,source FROM f_conflicts ORDER BY stamp,sn LIMIT 12")
    for stamp,sn,source in cur.fetchall():
        print(f'Пропущено расхождение: {stamp} UTC+5, {sn}, {source}',flush=True)
    return result

def main():
    from django.db import connection,transaction
    from dashboard import live
    mode,sql,expected_digest=sys.argv[1:]
    if mode not in ('--check','--apply'):
        raise SystemExit('Используйте --check или --apply')
    if dict(live.UNITS)!={2:'COM1-12',1:'COM1-13',3:'COM1-14',5:'COM2-12',4:'COM2-13',6:'COM2-14'}:
        raise SystemExit('Проверьте номера шести устройств в текущем релизе')
    with transaction.atomic(),connection.cursor() as wrapped:
        load(wrapped.cursor,sys.stdin.buffer,sql,expected_digest)
        if mode=='--check':
            transaction.set_rollback(True)
    print('ГОТОВО. История загружена.' if mode=='--apply' else 'Проверка завершена. Пробные изменения отменены.',flush=True)

if __name__=='__main__':
    import django
    django.setup()
    main()
