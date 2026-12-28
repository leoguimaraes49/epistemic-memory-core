"""Exclusão completa: tira do estado local o que derivou de uma fonte excluída.

Alcança o que o serviço controla em `estado/`: cache, histórico e vetores de
busca, buscas registradas, comprovantes, recibos de SDK/gateway, demandas e
respostas de modelo. Não alcança cópias de segurança, serviços externos nem
notas derivadas: estas continuam no cofre, suspensas, e são relatadas.
"""
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

MARCA='[conteúdo excluído]'
MIN_TRECHO=20      # frase menor que isso é comum demais para procurar sozinha
MIN_TEXTO=4
ENCERRADAS=('completed','failed','cancelled','superseded')


def _contents(versions):
    from nucleo import parse
    texts=[]
    for data in versions:
        try:content=parse(bytes(data))['payload'].get('content')
        except Exception:continue
        if isinstance(content,str) and content.strip() and content not in texts:texts.append(content)
    return texts


def _fragments(texts):
    found=[]
    for text in texts:
        for part in re.split(r'(?<=[.!?;])\s+|\n+',text):
            part=part.strip()
            if len(part)>=MIN_TRECHO and part not in found and part not in texts:found.append(part)
    return found


def _variants(texts):
    """Mesmo texto como aparece cru, dentro de JSON e dentro de JSON dentro de JSON."""
    found=set()
    for text in texts:
        level={text}
        for _ in range(3):
            found|=level
            level={json.dumps(x,ensure_ascii=a)[1:-1] for x in level for a in (False,True)}
        found|=level
    return sorted((x for x in found if len(x)>=MIN_TEXTO),key=len,reverse=True)


def _scrub(value,needles):
    if isinstance(value,bytes):
        for needle in needles:value=value.replace(needle.encode('utf-8'),MARCA.encode('utf-8'))
        return value
    if isinstance(value,str):
        for needle in needles:value=value.replace(needle,MARCA)
    return value


@contextmanager
def _open(path):
    c=sqlite3.connect(path,timeout=15)
    c.execute('PRAGMA secure_delete=ON');c.execute('PRAGMA synchronous=FULL')
    try:
        with c:
            c.execute('BEGIN IMMEDIATE')
            yield c
    finally:c.close()


def _compact(path):
    """Páginas livres de versões anteriores a `secure_delete` ainda guardam texto apagado."""
    c=sqlite3.connect(path,timeout=15,isolation_level=None)
    try:c.execute('VACUUM')
    except sqlite3.OperationalError:pass   # banco em uso: o que sobrar aparece em `residues`
    finally:c.close()


def _tables(c):return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _safe(path):return path.is_file() and not path.is_symlink()


def _purge_search(path,ident,needles):
    """Cache é reconstruível: apaga sem distinguir. Histórico sai quando citou a fonte ou o texto."""
    count=0
    with _open(path) as c:
        tables=_tables(c)
        def linked(text):return bool(text) and (ident in text or any(n in text for n in needles))
        queries=set()
        if 'history' in tables:
            rows=[(i,q) for i,q,r in c.execute('SELECT id,query,result_ids FROM history') if linked(q) or linked(r)]
            queries={q for _,q in rows}
            count+=c.executemany('DELETE FROM history WHERE id=?',[(i,) for i,_ in rows]).rowcount if rows else 0
        if 'recipes' in tables:
            keys=[(k,) for k,q in c.execute('SELECT key,query FROM recipes') if q in queries or linked(q)]
            count+=c.executemany('DELETE FROM recipes WHERE key=?',keys).rowcount if keys else 0
        if 'cache' in tables:count+=c.execute('DELETE FROM cache').rowcount
        if 'vectors' in tables:count+=c.execute('DELETE FROM vectors WHERE id=?',(ident,)).rowcount
        if 'searches' in tables:
            keys=[(k,) for k,q,r in c.execute('SELECT id,query,result FROM searches') if linked(q) or linked(r)]
            count+=c.executemany('DELETE FROM searches WHERE id=?',keys).rowcount if keys else 0
    return count


def _purge_receipts_db(path,table,ident):
    with _open(path) as c:
        if table not in _tables(c):return 0
        return c.execute(f'DELETE FROM {table} WHERE record_id=?',(ident,)).rowcount


def _purge_demands(path,ident,full,partial):
    """Demanda ligada à fonte perde o texto; se ainda estava ativa, é encerrada."""
    count=0
    with _open(path) as c:
        if not {'demands','steps','events'}<=_tables(c):return 0
        linked=set()
        for demand,*values in c.execute('SELECT id,payload,question,answer FROM demands'):
            if any(v and (ident in v or any(n in v for n in full)) for v in values):linked.add(demand)
        for demand,value in c.execute('SELECT demand_id,result FROM steps'):
            if value and (ident in value or any(n in value for n in full)):linked.add(demand)
        needles=full+partial
        for demand in sorted(linked):
            row=c.execute('SELECT payload,question,answer,error,status FROM demands WHERE id=?',(demand,)).fetchone()
            clean=[_scrub(v,needles) for v in row[:4]]
            status,error=row[4],clean[3]
            if status not in ENCERRADAS:status,error='cancelled','fonte excluída pelo proprietário'
            c.execute('UPDATE demands SET payload=?,question=?,answer=?,error=?,status=? WHERE id=?',(*clean[:3],error,status,demand))
            for step,value,err in c.execute('SELECT id,result,error FROM steps WHERE demand_id=?',(demand,)).fetchall():
                c.execute('UPDATE steps SET result=?,error=? WHERE demand_id=? AND id=?',(_scrub(value,needles),_scrub(err,needles),demand,step))
            for seq,value in c.execute('SELECT seq,details FROM events WHERE demand_id=?',(demand,)).fetchall():
                c.execute('UPDATE events SET details=? WHERE seq=?',(_scrub(value,needles),seq))
            count+=1
    return count


def _scrub_columns(path,table,columns,needles):
    count=0
    with _open(path) as c:
        if table not in _tables(c):return 0
        for rowid,*values in c.execute(f"SELECT rowid,{','.join(columns)} FROM {table}").fetchall():
            clean=[_scrub(v,needles) for v in values]
            if clean!=values:
                c.execute(f"UPDATE {table} SET {','.join(x+'=?' for x in columns)} WHERE rowid=?",(*clean,rowid));count+=1
    return count


def _replace(path,data):
    tmp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:
        with tmp.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()


def _purge_answer_receipt(path,ident,needles):
    """O comprovante continua existindo como registro, sem a evidência. Já estava vencido."""
    raw=path.read_bytes()
    if ident.encode() not in raw and not any(n.encode('utf-8') in raw for n in needles):return 0
    receipt=json.loads(raw.decode('utf-8'));packet=receipt.get('packet')
    if isinstance(packet,dict):
        packet.update(evidence={},claims=[],citations=[],answer=MARCA,response_text=MARCA)
        receipt['evidence_removed']=True
    _replace(path,_scrub(json.dumps(receipt,ensure_ascii=False,indent=2).encode('utf-8'),needles))
    return 1


def residues(root,texts):
    """Arquivos de `estado/` que ainda contêm o texto inteiro, em qualquer das formas conhecidas."""
    needles=[n.encode('utf-8') for n in _variants(texts)];found=[]
    if not needles:return found
    state=Path(root)/'estado'
    for path in sorted(state.rglob('*')):
        if not _safe(path):continue
        try:data=path.read_bytes()
        except OSError:continue
        if any(n in data for n in needles):found.append(path.relative_to(state).as_posix())
    return found


def purge_state(root,ident,versions):
    """Idempotente: pode repetir depois de uma interrupção."""
    state=Path(root)/'estado'
    texts=_contents(versions);full=_variants(texts);partial=_variants(_fragments(texts));needles=full+partial
    removed={}
    def add(name,value):
        if value:removed[name]=removed.get(name,0)+value
    for name in ('recuperacao.sqlite3','conhecimento.sqlite3'):
        if _safe(state/name):add('buscas',_purge_search(state/name,ident,full));_compact(state/name)
    for name,table in (('sdk_operacoes.sqlite3','sdk_operation_receipts'),('gateway_operacoes.sqlite3','operation_receipts')):
        if _safe(state/name):add('recibos',_purge_receipts_db(state/name,table,ident))
    demands=state/'coordenacao'/'coordenacao.sqlite3'
    if _safe(demands):add('demandas',_purge_demands(demands,ident,full,partial));_compact(demands)
    if needles:
        if _safe(state/'fila.sqlite3'):
            add('fila',_scrub_columns(state/'fila.sqlite3','execution_inputs',('payload',),needles));_compact(state/'fila.sqlite3')
        models=state/'modelos'
        if models.is_dir() and not models.is_symlink():
            for path in sorted(models.rglob('*')):
                if not _safe(path):continue
                if path.suffix=='.sqlite3':add('modelos',_scrub_columns(path,'calls',('answer','error'),needles));_compact(path)
                elif path.suffix in ('.jsonl','.stderr','.json'):
                    raw=path.read_bytes();clean=_scrub(raw,needles)
                    if clean!=raw:_replace(path,clean);add('modelos',1)
    receipts=state/'comprovantes'/'respostas'
    if receipts.is_dir() and not receipts.is_symlink():
        for path in sorted(receipts.glob('*.json')):
            if _safe(path):add('comprovantes',_purge_answer_receipt(path,ident,needles))
    # A própria fonte (controle, cópia e revisões) sai na mesma transação de quem chamou.
    own=('controle.sqlite3','controle.sqlite3-journal','controle.sqlite3-wal','revisoes/'+ident+'/')
    left=[name for name in residues(root,texts) if not name.startswith(own)]
    return {'removed':removed,'residues':left}
