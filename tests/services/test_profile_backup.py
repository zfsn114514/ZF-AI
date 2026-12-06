import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from nexus_ai.db import Database


def test_portable_wal_snapshot(tmp_path):
    from nexus_ai.services import backup
    home, archive, dest = [tmp_path / p for p in ('source', 'transfer.zip', 'new')]
    source = Database(home / 'nexus.db')
    avatar, image = home/'cache/avatars/a.png', home/'cache/images/b.png'
    for p in (avatar, image):
        p.parent.mkdir(parents=True)
        p.write_bytes(p.name.encode())
    secret = 'FAKE-CREDENTIAL-DO-NOT-COPY'
    (home/'settings.json').write_text(secret)
    (home/'logs').mkdir()
    (home/'logs/nexus.log').write_text(secret)
    (tmp_path/'external.png').write_text(secret)
    with source.transaction() as c:
        c.execute("insert into characters(id,name,created_at,updated_at,avatar_path) values('c','名字','now','now',?)", (str(avatar),))
        c.execute("insert into providers(id,name,api_key) values('p','p',?)", (secret,))
        c.execute("update characters set model_id='machine-local-binding'")
        c.execute("insert into settings_kv values('other',?)", (secret,))
        items = [dict(kind='image', path=str(p), name=p.name, mime='image/png') for p in (image,image.parent/'missing.png',tmp_path/'external.png')]
        items.append(dict(kind='text', name='note', content='hello'))
        c.execute("insert into chat_messages values('m','c','user','你好','now',?)", (json.dumps(dict(attachments=items, api_key=secret)),))
        c.execute("insert into relationships(id,from_character_id,to_character_id,note,created_at,updated_at) values('r','c','__user__','朋友','now','now')")
        c.execute("insert into journals(id,character_id,entry_date,content,created_at,updated_at) values('j','c','2025-01-01','journal','now','now')")
        c.execute("insert into sim_clock(character_id,virtual_now,last_real_time,updated_at) values('c','now','now','now')")
        c.execute("insert into sim_events(id,character_id,at,summary,created_at) values('e','c','now','event','now')")
        c.execute("insert into memories(id,character_id,content,created_at,updated_at,source_message_id) values('m1','c','fact','now','now','m')")
    try:
        with source.transaction() as c:
            c.execute("update chat_messages set content='uncommitted'")
            backup.export_profile(home,archive)
    finally:
        source.close()
    with ZipFile(archive) as z:
        payload = b''.join(z.read(n) for n in z.namelist())
        assert secret.encode() not in payload and str(home).encode() not in payload
    info = backup.inspect_backup(archive)
    assert [info[k] for k in ('characters','messages','memories','attachments')] == [1,1,1,2]
    assert info['warnings']
    home.rename(tmp_path/'disconnected')
    backup.restore_profile(archive,dest)
    db = Database(dest/'nexus.db')
    try:
        assert db.migrate() == db.version()
        with db.connections.read() as c:
            assert c.execute('select count(*) from providers').fetchone()[0] == 0
            assert c.execute('select count(*) from settings_kv').fetchone()[0] == 0
            assert c.execute('select source_message_id from memories').fetchone()[0] == 'm'
            assert c.execute('select note from relationships').fetchone()[0] == '朋友'
            assert c.execute('select content from journals').fetchone()[0] == 'journal'
            assert c.execute('select virtual_now from sim_clock').fetchone()[0] == 'now'
            assert c.execute('select summary from sim_events').fetchone()[0] == 'event'
        character = db.characters.get('c')
        message, = db.messages.list_by_character('c')
        assert character.name == '名字' and message.content == '你好'
        assert character.model_id == ''
        for raw,data in ((character.avatar_path,b'a.png'),(message.attachments[0]['path'],b'b.png')):
            p = Path(raw)
            assert p.is_relative_to(dest) and p.read_bytes() == data
        assert message.attachments[1]['content'] == 'hello'
    finally:
        db.close()
    with pytest.raises((ValueError,FileExistsError)):
        backup.restore_profile(archive,dest)


@pytest.fixture
def blank(tmp_path):
    from nexus_ai.services import backup
    root, archive = tmp_path/'source', tmp_path/'valid.zip'
    Database(root/'nexus.db').close()
    backup.export_profile(root,archive)
    return root,archive


@pytest.mark.parametrize('change', ['traversal','duplicate','link','checksum','oversize','format','provider','bad-fk','extra-asset','external-reference'])
def test_reject_invalid_archive_without_partial_restore(tmp_path, blank, change):
    import hashlib
    import stat
    import warnings
    from zipfile import ZipInfo
    from nexus_ai.services import backup
    _,original = blank
    archive = tmp_path/'modified.zip'
    with ZipFile(original) as z:
        entries = [(n,z.read(n)) for n in z.namelist()]
    files = dict(entries)
    manifest = json.loads(files['manifest.json'])
    if change == 'traversal':
        files['../outside'] = b'no'
    elif change == 'duplicate':
        entries.append(entries[0])
    elif change == 'link':
        zi = ZipInfo('manifest.json')
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        files[zi] = files.pop('manifest.json')
    elif change == 'checksum':
        manifest['rows_sha256'] = '0'*64
    elif change == 'oversize':
        files['rows.jsonl'] = b'x'*(backup.MAX_LINE+1)
    elif change == 'format':
        manifest['format'] = 'unknown'
    elif change == 'extra-asset':
        files['cache/images/'+hashlib.sha256(b'x').hexdigest()+'.png'] = b'x'
    else:
        data = {'provider':['providers',['secret']], 'bad-fk':['chat_messages',['msg','absent','user','hello','now','{}']], 'external-reference':['characters',['c','name','','','[]','','../outside.png','',0,80,'now','now',0]]}[change]
        files['rows.jsonl'] = json.dumps(data).encode()+b'\n'
        manifest['rows_sha256'] = hashlib.sha256(files['rows.jsonl']).hexdigest()
    if change != 'duplicate':
        if change != 'link':
            files['manifest.json'] = json.dumps(manifest).encode()
        entries = files.items()
    with warnings.catch_warnings(), ZipFile(archive,'w') as z:
        warnings.simplefilter('ignore', UserWarning)
        for n,data in entries:
            z.writestr(n,data)
    dest = tmp_path/'destination'
    with pytest.raises(ValueError):
        backup.inspect_backup(archive)
    with pytest.raises(ValueError):
        backup.restore_profile(archive,dest)
    assert not dest.exists() and not (tmp_path/'outside').exists()


def test_linked_image_directory_not_followed(tmp_path,blank):
    from nexus_ai.services import backup
    root, archive = blank
    external = tmp_path/'external'
    external.mkdir()
    (external/'secret.png').write_bytes(b'PRIVATE-EXTERNAL-BYTES')
    (root/'cache').mkdir()
    linked = root/'cache'/'avatars'
    try:
        linked.symlink_to(external,target_is_directory=True)
    except OSError:
        # Windows 未开启开发者模式时目录 symlink 需要管理员权限；
        # junction 是等价的目录重解析点且无需提权。两者都失败则跳过。
        import subprocess

        if not linked.exists():
            made = subprocess.run(
                ['cmd','/c','mklink','/J',str(linked),str(external)],
                capture_output=True, text=True,
            )
            if not linked.exists():
                pytest.skip(f'当前环境无法创建目录链接: {made.stdout or made.stderr}')
        if not (linked/'secret.png').exists():
            pytest.skip('目录链接已创建但无法访问目标内容')
    db = Database(root/'nexus.db')
    try:
        with db.transaction() as c:
            c.execute("insert into characters(id,name,created_at,updated_at,avatar_path) values('c','n','now','now',?)",(str(linked/'secret.png'),))
        backup.export_profile(root,archive)
    finally:
        db.close()
    with ZipFile(archive) as z:
        assert b'PRIVATE-EXTERNAL-BYTES' not in b''.join(z.read(n) for n in z.namelist())
    assert any('1' in msg for msg in backup.inspect_backup(archive)['warnings'])
    with pytest.raises(ValueError):
        backup.restore_profile(archive,linked/'new')
    assert not (external/'new').exists()


def test_reject_new_folder_inside_empty_active_profile(tmp_path, blank, monkeypatch):
    from nexus_ai.services import backup
    active = tmp_path/'empty-active'
    active.mkdir()
    monkeypatch.setenv('NEXUS_AI_HOME', str(active))
    with pytest.raises(ValueError):
        backup.restore_profile(blank[1], active/'child')
    assert not list(active.iterdir())


def test_reject_archive_claiming_huge_directory_before_zipfile(blank):
    import struct
    from nexus_ai.services import backup
    _, archive = blank
    contents = bytearray(archive.read_bytes())
    pos = contents.rindex(b'PK\x05\x06')
    struct.pack_into('<HH', contents, pos+8, 60000, 60000)
    archive.write_bytes(contents)
    with pytest.raises(ValueError):
        backup.inspect_backup(archive)
