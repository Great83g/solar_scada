"""Nightly SCADA dump with local InTech corrections and internet meter history."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

DB = 'solar_scada'
ZONE = ZoneInfo('Asia/Qyzylorda')
CALENDAR = '*-*-* 02:35:00 Asia/Qyzylorda'
APP = Path('/opt/solar_scada/jezsolar/current')
HISTORY = 'intech_delivery.json'
DUMP = 'solar_scada.dump'
LEDGER = 'ledger.sqlite3'
TRAFFIC = Path('/var/lib/jezsolar-traffic') / LEDGER
TRAFFIC_APP_ID = 0x4A535431
BASE = Path('/usr/local/lib/jezsolar-db-backup')
CONF = BASE / 'config.json'
SCRIPT = BASE / 'backup.py'
UNITS = Path('/etc/systemd/system')
UNIT = 'jezsolar-db-backup'
SERVICE, TIMER = UNIT+'.service', UNIT+'.timer'
FOLDER = 'JezSolar-PostgreSQL'
RESERVE = 1024**3
CHANNELS = {
    'SmartLogger': ('telemetry_jezsolar_pilot', 'slot_start'),
    'Meteo': ('telemetry_jezsolar_meteo', 'slot_start'),
    'InTech plan': ('operator_plan_planhour', 'hour'),
    'InTech issue': ('operator_plan_morningissue', 'issued_at'),
    'ASKUE': ('jezsolar_askue_receipt', 'day'),
    'ASKUE hours': ('jezsolar_askue_meterhour', 'start'),
}
PG_ENV = dict(PATH='/usr/bin:/bin', LANG='C.UTF-8', HOME='/var/lib/postgresql',
              PGHOST='/var/run/postgresql', PGPORT='5432', PGUSER='postgres',
              PGCONNECT_TIMEOUT='10', PGAPPNAME=UNIT)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, **opts):
    return subprocess.run(args, check=True, **opts)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def pg(*args, **kwargs):
    # Pass file descriptors, never grant postgres access to the backup directory.
    return run(*args, user='postgres', group='postgres', extra_groups=[], cwd='/',
               env=PG_ENV, **kwargs)


def query(sql):
    return pg('psql', '-XAtw', '-d', DB, '-v', 'ON_ERROR_STOP=1', '-c',
              "SET default_transaction_read_only=on; SET TIME ZONE 'Asia/Almaty'; "
              "SET statement_timeout='45s'; " + sql, '-q',
              stdout=subprocess.PIPE, text=True).stdout.strip()


def database():
    row = json.loads(query("""SELECT json_build_object('db',current_database(),
        'version',current_setting('server_version'), 'bytes',pg_database_size(current_database()),
        'data',current_setting('data_directory'),
        'spaces',(SELECT json_agg(pg_tablespace_location(oid)) FROM pg_tablespace
            WHERE pg_tablespace_location(oid) <> ''))"""))
    require(row['db'] == DB, 'Unexpected PostgreSQL database')
    return row


def latest():
    tables = set(query("SELECT tablename FROM pg_tables WHERE schemaname='public'").splitlines())
    result = {}
    for key,(table, col) in CHANNELS.items():
        if table not in tables:
            result[key] = 'MISSING TABLE'
            continue
        where = " WHERE status='active'" if key == 'ASKUE' else ''
        if key == 'ASKUE hours':
            where = " JOIN public.jezsolar_askue_receipt r ON report_id=r.digest WHERE r.status='active'"
        result[key] = query(f'SELECT max("{col}") FROM public.{table}'+where) or 'EMPTY'
    return result


def devnum(path):
    dev = os.stat(path).st_dev
    return f'{os.major(dev)}:{os.minor(dev)}'


def hardware():
    # Keep the ancestry of every device. LVM on two physical drives has two parents.
    raw = json.loads(output('lsblk','-Jbp','-o','NAME,TYPE,MAJ:MIN,RO,SIZE,FSTYPE,UUID,MOUNTPOINTS,MODEL'))
    nodes, parents = {}, {}

    def visit(node, ancestors):
        number = node['maj:min']
        if node['type'] == 'disk':
            ancestors = {number}
        nodes[number] = node
        parents.setdefault(number, set()).update(ancestors)
        for child in node.get('children', []):
            visit(child, ancestors)

    for node in raw['blockdevices']:
        visit(node, set())
    return nodes, parents


def disks(db):
    nodes, parents = hardware()
    protected = set()
    for p in ('/', APP, db['data'], Path(db['data'])/'pg_wal', *(db['spaces'] or [])):
        roots = parents.get(devnum(p))
        require(roots, f'Cannot identify physical disks for {p}')
        protected.update(roots)
    result = []
    for num,node in nodes.items():
        uuid = node['uuid']
        if (not uuid or node['ro'] not in (False,0,'0') or node['fstype'] not in ('ext4','xfs')
                or not parents[num] or parents[num] & protected
                or sum(n['uuid']==uuid for n in nodes.values()) != 1):
            continue
        for mount in set(node.get('mountpoints') or []):
            if not mount or not re.fullmatch('/[A-Za-z0-9_./-]+',mount):
                continue
            p = Path(mount)
            if p.parts[1:2]==('tmp',) or p.parts[1:3]==('var','tmp'):
                continue
            if (p.resolve()!=p or not p.is_mount() or devnum(p)!=num
                    or os.statvfs(p).f_flag & os.ST_RDONLY
                    or output('findmnt','-nr','-M',p,'-o','FSROOT')!='/'):
                continue
            result.append(dict(path=mount,uuid=uuid,device=node['name'],num=num,
                               free=shutil.disk_usage(mount).free))
    return sorted(result,key=lambda r:r['path'])


def identify(config, db):
    choices = [v for v in disks(db) if all(v[k]==config[k] for k in ('uuid','path'))]
    require(len(choices)==1,'Backup disk missing, changed or shared with system/DB. No backup written.')
    return choices[0]


def private_dir(p, create=False):
    if create:
        p.mkdir(mode=0o700, exist_ok=True)
    info = p.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.geteuid() and
            info.st_mode & 0o077 == 0, f'Unsafe private folder: {p}')


@contextmanager
def target(config, db, create=False):
    dest = identify(config, db)
    # Anchor all writes to this mount even if it is later detached.
    saved = os.open('.', os.O_DIRECTORY)
    try:
        os.chdir(dest['path'])
        require(devnum('.')==dest['num'], 'Mount changed')
        root = Path(FOLDER)
        if create:
            root.mkdir(mode=0o700)
        private_dir(root)
        require(devnum(root)==dest['num'] and not root.is_mount(),'Unexpected submount')
        os.chdir(root)
        marker = Path('.jezsolar-id')
        if create:
            with marker.open('x') as file:
                file.write(config['id'])
            flush(marker)
            flush('.')
            flush('..')
        require(not marker.is_symlink() and marker.read_text()==config['id'],'Disk marker mismatch')
        yield
    finally:
        os.fchdir(saved)
        os.close(saved)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def validate_dump(path):
    with path.open('rb') as src:
        toc = pg('pg_restore','--list', stdin=src,stdout=subprocess.PIPE,text=True).stdout
    require('TABLE DATA public ' in toc, 'Dump contains no public table data')
    # Read every data stream, not just the archive directory.
    with path.open('rb') as src:
        pg('pg_restore','--exit-on-error','--file=/dev/null',stdin=src)
    return [key for key,(table,_) in CHANNELS.items() if 'TABLE DATA public '+table+' ' not in toc]


def history():
    file = APP.resolve(strict=True) / 'dashboard' / HISTORY
    if not file.exists():
        return None
    require(not file.is_symlink() and file.is_file() and file.stat().st_size < 128*1024**2,
            'Unsafe InTech history')
    raw = file.read_bytes()
    data = json.loads(raw)
    require(data.get('station')==2 and data.get('scope')=='main' and data.get('days'),
            'Invalid InTech delivery history')
    return raw


def open_ledger(path):
    require(not path.is_symlink() and path.is_file() and path.resolve()==path.absolute(),
            'Missing or unsafe traffic history')
    return closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro', uri=True, timeout=3))


def validate_ledger(path):
    with open_ledger(path) as db:
        require(db.execute('PRAGMA application_id').fetchone()==(TRAFFIC_APP_ID,),
                'Unknown traffic database')
        require(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],
                'Traffic integrity check failed')
        require(db.execute('SELECT last FROM state WHERE id=1').fetchone(),
                'Missing traffic checkpoint')
        db.execute('SELECT slot, rx, tx FROM hourly LIMIT 1')
        db.execute('SELECT start_day, end_day FROM gaps LIMIT 1')


def copy_ledger(dest):
    # SQLite can keep retrying SQLITE_BUSY even after the connection timeout.
    deadline = time.monotonic()+30
    def progress(code, remaining, total):
        require(time.monotonic()<deadline, 'Traffic snapshot timeout')
    with open_ledger(TRAFFIC) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst, pages=128, progress=progress, sleep=0.1)
    validate_ledger(dest)


def space_needed(db, traffic):
    extra = TRAFFIC.stat().st_size if traffic and TRAFFIC.is_file() else 0
    return db['bytes'] + extra + RESERVE


def flush(path):
    fd = os.open(path,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def completed(config):
    for folder in sorted(Path('.').glob('scada-*'),reverse=True):
        if (not re.fullmatch(r'scada-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}',folder.name)
                or folder.is_symlink() or not folder.is_dir() or folder.is_mount()):
            continue
        try:
            private_dir(folder)
            info = json.loads((folder/'manifest.json').read_bytes())
            if (info['id']==config['id'] and info['name']==folder.name
                    and info['db']==DB and info['checksums'].get(DUMP)
                    and set(info['checksums']) <= {DUMP,HISTORY,LEDGER}):
                yield folder,info
        except (ValueError, AttributeError, KeyError, TypeError, OSError, RuntimeError):
            continue


def verify(folder,info):
    for name,value in info['checksums'].items():
        path = folder/name
        require(not path.is_symlink() and path.is_file() and digest(path)==value,
                f'Checksum failed: {path}')
    if LEDGER in info['checksums']:
        validate_ledger(folder/LEDGER)
    return validate_dump(folder/DUMP)


def prune(config):
    # Opt-in only. Keep every snapshot of the most recent N successful dates.
    if not config['keep']:
        return
    days = set()
    for folder,info in completed(config):
        day = folder.name[6:14]
        if info.get('warnings') or day in days:
            continue
        if len(days)<config['keep']:
            days.add(day)
            continue
        if (set(p.name for p in folder.iterdir()) !=
                {'manifest.json','SHA256SUMS', *info['checksums']}):
            continue
        if any(p.is_symlink() or not p.is_file() for p in folder.iterdir()):
            continue
        for name in [*info['checksums'],'SHA256SUMS','manifest.json']:
            (folder/name).unlink()
        folder.rmdir()


def snapshot(config, db):
    free = shutil.disk_usage('.').free
    require(free > space_needed(db, config.get('traffic')), 'Not enough space for databases plus 1 GiB')
    stamp = datetime.now(ZONE)
    name = stamp.strftime('scada-%Y%m%d-%H%M%S-') + secrets.token_hex(4)
    stage = Path(Path(tempfile.mkdtemp(prefix='.partial-', dir='.')).name)
    try:
        print('Exporting solar_scada...',flush=True)
        with (stage/DUMP).open('xb') as f:
            pg('pg_dump','-Fc','--no-password','--lock-wait-timeout=30s','-d',DB,stdout=f)
        missing = validate_dump(stage/DUMP)
        warnings = ['Missing channel in dump: '+k for k in missing]
        checks = {DUMP:digest(stage/DUMP)}
        try:
            raw = history()
            if raw is not None:
                (stage/HISTORY).write_bytes(raw)
                checks[HISTORY] = hashlib.sha256(raw).hexdigest()
            elif config.get('history'):
                warnings.append('Previously present InTech history is missing')
            else:
                print('No separate InTech corrections file.', flush=True)
        except (OSError,ValueError,RuntimeError,AttributeError) as e:
            warnings.append(f'InTech file: {e}')
        if config.get('traffic'):
            try:
                copy_ledger(stage/LEDGER)
                checks[LEDGER] = digest(stage/LEDGER)
            except (OSError,ValueError,RuntimeError,sqlite3.Error) as e:
                for suffix in ('','-journal','-shm','-wal'):
                    (stage/(LEDGER+suffix)).unlink(missing_ok=True)
                warnings.append(f'Traffic history: {e}')
        try:
            sources=latest()
        except subprocess.CalledProcessError:
            warnings.append('Source diagnostics failed')
            sources={}
        info=dict(id=config['id'], name=name, db=DB, started=stamp.isoformat(),
                  version=db['version'], bytes=(stage/DUMP).stat().st_size, checksums=checks,
                  latest=sources, warnings=warnings)
        (stage/'manifest.json').write_text(json.dumps(info,indent=2)+'\n')
        (stage/'SHA256SUMS').write_text(''.join(f'{v}  {k}\n' for k,v in checks.items()))
        for p in stage.iterdir():
            flush(p)
        flush(stage)
        require(all(digest(stage/k)==v for k,v in checks.items()),'Checksum failed')
        stage.rename(name)
        flush('.')
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print(name,info['bytes'],'bytes',sources,flush=True)
    if warnings:
        print('WARNING:',*warnings,sep='\n',flush=True)
        # Always preserve the SQL backup even if a supplementary source is missing.
        raise RuntimeError('Partial coverage, rotation skipped')
    prune(config)
    print('BACKUP OK',flush=True)


def unit_files(config):
    return {
        SERVICE: f"""[Unit]
Description=JezSolar verified database backup
After=postgresql.service
RequiresMountsFor={config['path']}

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B {SCRIPT} run
UMask=0077
NoNewPrivileges=yes
ProtectSystem=full
PrivateTmp=yes
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
TimeoutStartSec=3h
""",
        TIMER: f"""[Unit]
Description=Nightly JezSolar backup at 02:35 station time

[Timer]
OnCalendar={CALENDAR}
Persistent=false
AccuracySec=1s

[Install]
WantedBy=timers.target
"""}


def inspect():
    run('lsblk','-e','7','-o','NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL')
    db = database()
    print(f"PostgreSQL {db['version']}, {DB} {db['bytes']/1024**2:.1f} MiB")
    print('Data directory:',db['data'])
    print('Latest records at UTC+5 (plan timestamps can be in the future)')
    for key,value in latest().items():
        print(f'  {key}: {value}')
    print('InTech history file:', 'YES' if history() else 'NOT FOUND')
    print('Traffic ledger:', 'YES' if TRAFFIC.is_file() else 'NOT FOUND')
    choices=disks(db)
    for i,item in enumerate(choices,1):
        print(f"{i}. {item['device']} -> {item['path']}  {item['free']/1024**3:.1f} GiB free")
    if not choices:
        print('NO SECOND MOUNTED EXT4/XFS DISK. No changes. Keep the disk information above.')
    return choices,db


def read_config():
    private_dir(BASE)
    return json.loads(CONF.read_bytes())


def first_due(stamp):
    due = stamp.replace(hour=2, minute=35, second=0, microsecond=0)
    return due if stamp<due else due+timedelta(days=1)


def check_units(cfg):
    for name,text in unit_files(cfg).items():
        file = UNITS / name
        require(not file.is_symlink() and file.read_text()==text, f'Unexpected unit: {name}')
        require(output('systemctl','show',name,'--value','-p','FragmentPath')==str(file)
                and not output('systemctl','show',name,'--value','-p','DropInPaths'),
                f'Unexpected systemd override: {name}')


def timer_status():
    run('systemctl','is-enabled','--quiet',TIMER)
    run('systemctl','is-active','--quiet',TIMER)
    run('systemctl','list-timers','--all',TIMER,'--no-pager')
    nxt=output('systemctl','show',TIMER,'--value','-p','NextElapseUSecRealtime')
    require(nxt not in ('','0','n/a','infinity'), 'No next backup scheduled')
    print('Next run:',nxt,flush=True)


def status():
    config=read_config()
    db=database()
    print('Disk:',config['path'],config['uuid'],'Directory:',FOLDER,flush=True)
    check_units(config)
    timer_status()
    run('journalctl','--no-pager','-u',SERVICE,'-n','14')
    result = output('systemctl','show',SERVICE,'--value','-p','Result')
    now = datetime.now(ZONE)
    with target(config,db):
        saved=list(completed(config))
        if not saved:
            require(result=='success','First systemd backup failed')
            if output('systemctl','show',SERVICE,'--value','-p','ActiveState')=='activating':
                print('IN PROGRESS. No completed backup yet.')
                return
            due = datetime.fromisoformat(config['first_due'])
            require(now<due, 'First scheduled copy missing. Check the journal.')
            print('WAITING. First backup scheduled for',due.isoformat())
            return
        folder,info=saved[0]
        print('Snapshots:',len(saved),'Newest:',folder, 'PostgreSQL bytes:',info['bytes'])
        print('Files:',*info['checksums'])
        print('Latest observations at backup:',info['latest'])
        require(not verify(folder, info),'Incomplete table coverage')
        require(not info['warnings'], 'Latest backup has warnings: '+str(info['warnings']))
        require(not config.get('traffic') or LEDGER in info['checksums'], 'Missing traffic backup')
        require(not config.get('history') or HISTORY in info['checksums'], 'Missing InTech history')
        started=datetime.fromisoformat(info['started'])
        require(timedelta(0)<=now-started<timedelta(hours=26),'Backup timestamp outside last 26 hours')
        print('Last archive verified successfully')
    require(result=='success','Latest systemd run failed')
    print('JEZSOLAR BACKUP STATUS OK')


def choose(choices, destination, keep):
    require(choices, 'No suitable second volume. No disk was formatted.')
    if destination is None:
        key=input('Choose destination number or Enter to cancel: ').strip()
        require(key in {str(n+1) for n in range(len(choices))}, 'Cancelled')
        selected=choices[int(key)-1]
    else:
        matches=[v for v in choices if v['path']==destination]
        require(len(matches)==1,'Selected mount is not an eligible independent disk. No changes.')
        selected=matches[0]
    if keep is None:
        print('Only backup sets created by this installation will be rotated.')
        answer=input('Keep last 30 backup dates? Enter 30 or 0 to keep all: ').strip()
        require(answer in ('30','0'),'Cancelled')
        keep=int(answer)
    require(keep in (0,30),'Unexpected retention policy')
    return selected,keep


def install_files(cfg, db, source):
    files=unit_files(cfg)
    with tempfile.TemporaryDirectory() as tmp:
        for name,text in files.items():
            (Path(tmp)/name).write_text(text)
        run('systemd-analyze','verify',*(Path(tmp)/name for name in files))
    # Remember only entries created here. Never replace a pre-existing unit or backup.
    created=[]
    try:
        BASE.mkdir(mode=0o700)
        created.append(BASE)
        for path,data in ((SCRIPT,source),(CONF,(json.dumps(cfg)+'\n').encode())):
            with path.open('xb') as f:
                created.append(path)
                f.write(data)
            flush(path)
        flush(BASE)
        for name,text in files.items():
            path=UNITS/name
            with path.open('x') as f:
                created.append(path)
                f.write(text)
            path.chmod(0o644)
            flush(path)
        run('systemctl','daemon-reload')
        check_units(cfg)
        with target(cfg,db,create=True):
            pass
    except BaseException:
        for path in reversed(created):
            if path==BASE:
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        if created:
            subprocess.run(['systemctl','daemon-reload'],check=False)
        raise


def configure(destination=None, keep=None):
    require(output('systemctl','is-active','jezsolar-dashboard.service')=='active',
            'JezSolar service not active')
    source=Path(__file__).read_bytes()
    if os.path.lexists(BASE):
        private_dir(BASE)
        require(SCRIPT.read_bytes()==source,'Existing installation differs')
        cfg = read_config()
        require(destination in (None,cfg['path']) and keep in (None,cfg['keep']),
                'Existing destination or retention differs. No changes.')
        check_units(cfg)
        with target(cfg,database()):
            pass
        print('Using existing configuration.',cfg['path'])
    else:
        for unit in (SERVICE,TIMER):
            state = subprocess.run(['systemctl','show','-p','LoadState','--value',unit],
                                   capture_output=True, text=True)
            require(not os.path.lexists(UNITS/unit) and state.stdout.strip()=='not-found',
                    f'Unit {unit} already exists')
        choices,db=inspect()
        selected,keep=choose(choices,destination,keep)
        root=Path(selected['path'])
        require(not os.path.lexists(root/FOLDER),'Destination folder exists, no changes')
        traffic=os.path.lexists(TRAFFIC) or TRAFFIC.parent.exists()
        if traffic:
            validate_ledger(TRAFFIC)
        require(selected['free']>space_needed(db,traffic), 'Insufficient space on destination')
        cfg=dict(path=str(root),uuid=selected['uuid'],id=secrets.token_hex(16),
                 keep=keep,history=bool(history()),traffic=traffic,
                 first_due=first_due(datetime.now(ZONE)).isoformat())
        print('Destination:',root/FOLDER,'| Retention:',keep or 'all','| Traffic:',traffic,flush=True)
        install_files(cfg,db,source)
    # No immediate export and no catch-up upon reboot.
    run('systemctl','enable','--now',TIMER)
    timer_status()
    print('NIGHT TIMER OK | 02:35 UTC+5 | No manual backup started.')


def main(cmd, destination=None, keep=None):
    require(os.geteuid()==0, 'Use sudo')
    os.umask(0o077)
    if cmd=='check':
        inspect()
    elif cmd=='install':
        with open('/run/jezsolar-db-backup-install.lock','a') as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            configure(destination,keep)
    elif cmd=='run':
        config=read_config()
        with CONF.open('rb') as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            db=database()
            with target(config,db):
                snapshot(config,db)
    elif cmd=='status':
        status()
    else:
        raise RuntimeError('Use check, install, run or status')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('command',choices=('check','install','status','run'))
    cli.add_argument('--target',help='Exact mount point of the independent disk')
    cli.add_argument('--keep',type=int,choices=(0,30),help='Successful dates to keep, 0 keeps all')
    args=cli.parse_args()
    if args.command!='install' and (args.target is not None or args.keep is not None):
        cli.error('--target and --keep apply to install only')
    try:
        main(args.command,args.target,args.keep)
    except (RuntimeError,OSError,subprocess.CalledProcessError,ValueError,sqlite3.Error,EOFError) as e:
        sys.exit('BACKUP ERROR: '+str(e))
