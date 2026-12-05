"""Portable, unencrypted v1 backup. Archive contains rows, never executable SQL.

One read-only SQLite transaction includes committed WAL changes and excludes
uncommitted writes. Media is read separately; unavailable references are dropped.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import struct
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath

from nexus_ai.core.config import resolve_data_dir
from nexus_ai.db import Database

_FIELDS = {
    'characters': 'id name persona greeting tags_json avatar_color avatar_path voice_name voice_rate voice_volume created_at updated_at is_deleted',
    'chat_messages': 'id character_id role content created_at metadata_json',
    'memories': 'id character_id content kind importance source created_at updated_at last_accessed_at is_deleted source_message_id source_offset',
    'relationships': 'id from_character_id to_character_id affinity trust stage last_interaction_at interactions note created_at updated_at',
    'journals': 'id character_id entry_date content mood source created_at updated_at is_deleted',
    'sim_clock': 'character_id virtual_now last_real_time speed updated_at',
    'sim_events': 'id character_id at kind summary created_at',
}
COLS = {table: fields.split() for table, fields in _FIELDS.items()}
MAX_TOTAL = 256 << 20
MAX_ROWS = 64 << 20
MAX_LINE = 2 << 20
MAX_ASSET = 12 << 20
MAX_FILES = 4096
MAX_RECORDS = 250000
ASSET = re.compile(r'cache/(images|avatars)/([0-9a-f]{64})\.(png|jpg|jpeg|webp|gif)')
MIME = {'png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg','webp':'image/webp','gif':'image/gif'}
SCOPE = '含角色、聊天、记忆、关系、日记、模拟生活和引用的托管图片。群聊（系统 QSettings）、草稿、模型绑定、设置、凭据和日志不在备份范围内。备份未加密。'


def _require(ok, reason='无效的备份数据'):
    if not ok:
        raise ValueError(reason)


def _path(value):
    p = Path(value)
    _require('..' not in p.parts and not str(p).startswith(('\\\\', '//')), '不支持此路径')
    p = p.absolute()
    for part in p.parts[1:]:
        _require(not os.path.isreserved(part) if hasattr(os.path,'isreserved') else ':' not in part, '不安全的路径')
    for component in (*reversed(p.parents), p):
        try:
            st = component.lstat()
        except FileNotFoundError:
            continue
        _require(not stat.S_ISLNK(st.st_mode) and not getattr(st,'st_file_attributes',0) & 1024, '不允许链接或重解析点')
    return p


def _regular(p):
    st = p.lstat()
    _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, '需要非链接的普通文件')
    return st.st_size


def _json(x):
    return json.dumps(x, ensure_ascii=False, separators=(',',':'), allow_nan=False).encode('utf-8')


def _transform(table, row, asset, *, strict):
    if table == 'characters':
        tags = json.loads(row['tags_json'])
        _require(isinstance(tags,list) and all(isinstance(t,str) for t in tags))
        if row['avatar_path']:
            row['avatar_path'] = asset(row['avatar_path'], 'avatars')
    if table != 'chat_messages':
        return 0
    raw = json.loads(row['metadata_json'])
    _require(isinstance(raw, dict))
    meta = {k:raw[k] for k in ('thinking','display_ts') if isinstance(raw.get(k),str)}
    if strict:
        _require(not raw.keys() - {'thinking','display_ts','attachments'})
    items = raw.get('attachments', [])
    _require(isinstance(items,list))
    result = []
    for item in items:
        _require(isinstance(item,dict))
        kind = item.get('kind','image')
        name = PureWindowsPath(str(item.get('name',''))).name
        if kind == 'image':
            path = asset(item.get('path',''), 'images')
            if path:
                result.append(dict(kind=kind,name=name,path=path,mime=MIME[Path(path).suffix[1:]]))
        elif kind == 'text' and isinstance(item.get('content'),str):
            result.append(dict(kind=kind,name=name,content=item['content']))
        elif strict:
            raise ValueError('未知附件类型')
    if result:
        meta['attachments'] = result
    row['metadata_json'] = _json(meta).decode()
    return len(result)


def _dump(profile,z):
    path = _path(profile / 'nexus.db')
    _regular(path)
    for suffix in ('-wal','-shm','-journal'):
        side = _path(str(path)+suffix)
        if side.exists():
            _regular(side)
    skipped = size = records = 0
    written = set()

    def asset(value, folder):
        nonlocal skipped, size
        try:
            _require(isinstance(value,str) and value)
            p = profile / value
            _require(p.parent == profile/'cache'/folder and p.suffix.lower()[1:] in MIME)
            _require(_regular(_path(p)) <= MAX_ASSET)
            with p.open('rb') as f:
                data = f.read(MAX_ASSET+1)
            _require(0 < len(data) <= MAX_ASSET)
        except (OSError, ValueError):
            skipped += 1
            return ''
        key = f'cache/{folder}/{hashlib.sha256(data).hexdigest()}{p.suffix.lower()}'
        if key not in written:
            size += len(data)
            _require(size <= MAX_TOTAL and len(written)+3 <= MAX_FILES, '备份超出容量限制')
            z.writestr(key,data)
            written.add(key)
        return key

    digest = hashlib.sha256()
    with tempfile.SpooledTemporaryFile(max_size=1<<20) as rows, closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('pragma trusted_schema=off')
        db.execute('begin')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_LINE)
        for table, cols in COLS.items():
            _require(db.execute('select type from sqlite_schema where name=?',(table,)).fetchone()==('table',))
            for values in db.execute(f"select {','.join(cols)} from {table}"):
                row = dict(zip(cols, values))
                _transform(table,row,asset,strict=False)
                line = _json([table,list(row.values())])+b'\n'
                records += 1
                _require(len(line)<=MAX_LINE and rows.tell()+len(line)<=MAX_ROWS and records<=MAX_RECORDS,'聊天数据超出限制')
                rows.write(line)
                digest.update(line)
        _require(size+rows.tell()+1024<=MAX_TOTAL)
        rows.seek(0)
        with z.open('rows.jsonl','w') as out:
            shutil.copyfileobj(rows,out)
    z.writestr('manifest.json',_json(dict(format='nexus-profile/1',rows_sha256=digest.hexdigest(),skipped=skipped)))


def export_profile(profile: Path, archive: Path):
    profile,archive = _path(profile),_path(archive)
    _require(not archive.is_relative_to(profile),'请将备份保存到档案目录之外')
    fd,name = tempfile.mkstemp(dir=archive.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        with zipfile.ZipFile(tmp,'w',allowZip64=False) as z:
            _dump(profile,z)
        inspect_backup(tmp)
        os.replace(tmp,archive)
    finally:
        tmp.unlink(missing_ok=True)


def _load(z, work, destination):
    infos = z.infolist()
    names = set(z.namelist())
    _require(len(infos)==len(names)<=MAX_FILES and sum(i.file_size for i in infos)<=MAX_TOTAL)
    _require({'manifest.json','rows.jsonl'}<=names)
    for i in infos:
        _require(i.compress_type == zipfile.ZIP_STORED and i.compress_size==i.file_size and not i.flag_bits&1)
        _require(stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and not i.external_attr&1024)
        _require(i.orig_filename==i.filename)
        if i.filename=='manifest.json':
            _require(i.file_size<=1024)
        elif i.filename=='rows.jsonl':
            _require(i.file_size<=MAX_ROWS)
        else:
            _require(ASSET.fullmatch(i.filename) and 0<i.file_size<=MAX_ASSET)
    manifest = json.loads(z.read('manifest.json'))
    _require(isinstance(manifest,dict) and set(manifest)=={'format','rows_sha256','skipped'} and manifest['format']=='nexus-profile/1')
    skipped = manifest['skipped']
    _require(type(skipped) is int and skipped>=0)
    used = set()

    def asset(key,folder):
        match = ASSET.fullmatch(key) if isinstance(key,str) else None
        _require(match and match[1]==folder and key in names,'无效或缺失的图片文件')
        if key not in used:
            data = z.read(key)
            _require(hashlib.sha256(data).hexdigest()==match[2],'图片校验失败')
            target = work/key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            used.add(key)
        return str(destination/key)

    warnings = [SCOPE]
    if skipped:
        warnings.append(f'导出时跳过了 {skipped} 个缺失、不安全或不支持的图片引用。')
    info = dict(attachments=0,warnings=warnings)
    db = Database(work/'nexus.db')
    try:
        digest = hashlib.sha256()
        with z.open('rows.jsonl') as rows, db.transaction() as c:
            n = 0
            while line := rows.readline(MAX_LINE+1):
                n += 1
                _require(len(line)<=MAX_LINE and n<=MAX_RECORDS)
                digest.update(line)
                table,values = json.loads(line)
                _require(isinstance(table,str) and table in COLS and isinstance(values,list) and len(values)==len(COLS[table]))
                _require(all(v is None or type(v) in (str,int) or type(v) is float and math.isfinite(v) for v in values))
                row = dict(zip(COLS[table],values))
                info['attachments'] += _transform(table,row,asset,strict=True)
                c.execute(f"insert into {table} ({','.join(row)}) values ({','.join('?' for _ in row)})",tuple(row.values()))
            _require(digest.hexdigest()==manifest['rows_sha256'] and names==used|{'manifest.json','rows.jsonl'},'备份内容校验失败')
            _require(c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchone())
            for key,table in [('characters','characters'),('messages','chat_messages'),('memories','memories')]:
                info[key] = c.execute(f'select count(*) from {table}').fetchone()[0]
    finally:
        db.close()
    return info


def _read_archive(archive, work, dest):
    path = _path(archive)
    size = _regular(path)
    _require(22 <= size <= MAX_TOTAL+(1<<20),'备份文件大小不受支持')
    try:
        # Check the end-of-central-directory before ZipFile allocates its index.
        # v1 never emits comments, split/ZIP64 archives, or arbitrary extra fields.
        with path.open('rb') as f:
            f.seek(-22, os.SEEK_END)
            sig,disk,central,local,count,length,start,comment = struct.unpack('<4s4H2IH', f.read(22))
            _require(sig == b'PK\x05\x06' and disk==central==comment==0 and 2<=local==count<=MAX_FILES)
            _require(length<=MAX_FILES*256 and length+start==size-22)
            with zipfile.ZipFile(f) as z:
                _require(count == len(z.infolist()))
                return _load(z,work,dest)
    except (sqlite3.Error,zipfile.BadZipFile,TypeError,OverflowError,RecursionError) as exc:
        raise ValueError('无效或损坏的备份') from exc


def inspect_backup(archive: Path):
    with tempfile.TemporaryDirectory() as work:
        return _read_archive(archive,Path(work),Path(work))


def restore_profile(archive: Path, destination: Path):
    dest = _path(destination)
    _require(not dest.is_relative_to(resolve_data_dir()) and not any(os.path.lexists(p/'nexus.db') for p in dest.parents),'请选择档案目录之外的新目录')
    dest.mkdir()  # Exclusive reservation: never merge with an existing profile.
    try:
        return _read_archive(archive,dest,dest)
    except BaseException:
        shutil.rmtree(dest)
        raise
