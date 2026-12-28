"""Reconciliação de nota alterada fora do serviço: adotar a edição ou restaurar o original.

A escolha é do proprietário, por isso existe na CLI e na API local e não no
MCP: um agente não deve poder adotar sozinho uma edição que ele mesmo fez.

Ordem dos efeitos: guarda a versão externa no banco, devolve o original ao
arquivo e, só então, aplica a edição pelo caminho normal de escrita (validação,
firewall, histórico e nova revisão). Uma queda no meio não perde nenhuma das
duas versões; repetir a mesma chave continua de onde parou.
"""
import json
import os
from pathlib import Path

from conhecimento import Knowledge, _nfc, decode
from nucleo import (Conflict, Invalid, NOW, _KEY_RE, _has_visible_text, acquire_content, canon,
                    parse, read_exclusive, sha, verify_posix_file)

ACOES=('adotar','restaurar')
CABECALHO=('id','record_type','schema_version','revision','created_at','updated_at','created_by',
           'access_policy_ref','lifecycle_status','payload_format')


def notas_isoladas(sources):
    return [{k:item[k] for k in ('record_id','file','reason')} for item in Knowledge(sources).isolated()]


def _table(c):
    c.execute('''CREATE TABLE IF NOT EXISTS reconciliations(key TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,
      record_id TEXT NOT NULL,action TEXT NOT NULL,external BLOB,status TEXT NOT NULL,result TEXT,at TEXT NOT NULL)''')


def _locate(sources,k,ident):
    with sources.connect() as c:
        if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():raise Invalid('registro excluído ou em exclusão')
        row=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
        if row:
            pending=c.execute("SELECT 1 FROM operations WHERE record_id=? AND status!='confirmed'",(ident,)).fetchone()
            copy=c.execute('SELECT digest,data FROM copies WHERE record_id=?',(ident,)).fetchone()
            return 'source',sources.safe_path(row[0]),row[1],row[2],copy,bool(pending)
    with k.connect() as c:
        row=c.execute('SELECT path,revision,digest FROM managed WHERE id=?',(ident,)).fetchone()
        if not row:raise Invalid('registro não encontrado')
        rel=_nfc(row[0].replace('\\','/'))
        pending=any(_nfc(p[0].replace('\\','/'))==rel for p in c.execute("SELECT path FROM operations WHERE status='proposed'").fetchall())
        copy=c.execute('SELECT digest,data FROM copies WHERE record_id=?',(ident,)).fetchone()
    path=k.vault/rel
    if path.is_symlink() or not path.resolve().is_relative_to(k.vault):raise Invalid('nota redirecionada')
    return 'knowledge',path,row[1],row[2],copy,pending


def _put_back(path,original,external):
    """Só sobrescreve exatamente o que foi guardado; se mudou de novo, para."""
    path.parent.mkdir(parents=True,exist_ok=True)
    with acquire_content(path,create=not path.exists()) as f:
        now=f.read()
        if now==original:return
        if external is None and now or external is not None and now!=external:
            raise Conflict('arquivo mudou de novo durante a reconciliação; repetir com outra chave')
        if os.name!='nt':verify_posix_file(path,f.fileno(),now)
        f.seek(0);f.write(original);f.truncate();f.flush();os.fsync(f.fileno())


def _changes(family,original,external):
    """O que a edição mudou. Só conteúdo pode ser adotado; identidade e histórico, não."""
    read=parse if family=='source' else decode
    try:edited=read(external)
    except Exception as error:raise Invalid('edição ilegível para o formato controlado; use restaurar') from error
    base=read(original)
    moved=[k for k in CABECALHO if edited.get(k)!=base.get(k)]
    if set(edited)!=set(base) or moved:raise Invalid('edição mudou campos de controle ('+', '.join(moved or ['estrutura'])+'); use restaurar')
    if family=='source':
        other=[k for k in set(base['payload'])|set(edited['payload']) if k!='content' and edited['payload'].get(k)!=base['payload'].get(k)]
        if edited['title']!=base['title']:other.append('title')
        if other:raise Invalid('em fonte, só o conteúdo pode ser adotado; também mudou: '+', '.join(sorted(other)))
        if edited['payload'].get('content')==base['payload'].get('content'):raise Invalid('a edição não mudou o conteúdo; use restaurar')
    elif edited['title']==base['title'] and canon(edited['payload'])==canon(base['payload']):
        raise Invalid('a edição não mudou título nem dados; use restaurar')
    return base,edited


def reconciliar_edicao(sources,operation_key,record_id,acao,motivo=''):
    if not isinstance(operation_key,str) or not _KEY_RE.fullmatch(operation_key) or len(operation_key)>72:raise Invalid('chave inválida')
    if acao not in ACOES:raise Invalid('ação deve ser adotar ou restaurar')
    if not isinstance(record_id,str) or not record_id:raise Invalid('registro inválido')
    if acao=='adotar' and (not _has_visible_text(motivo) or len(motivo)>400):raise Invalid('adotar exige motivo')
    k=Knowledge(sources);fingerprint=sha(canon([record_id,acao,motivo]).encode())
    with sources.connect() as c:
        _table(c);row=c.execute('SELECT fingerprint,status,external,result FROM reconciliations WHERE key=?',(operation_key,)).fetchone()
    if row:
        if row[0]!=fingerprint:raise Conflict('chave reutilizada para outro pedido')
        if row[1]=='confirmed':return json.loads(row[3])
    family,path,revision,digest,copy,pending=_locate(sources,k,record_id)
    inner='rec-'+operation_key
    if row:
        external=bytes(row[2]) if row[2] is not None else None
        applied=sources.status(inner) if family=='source' else _status(k,inner)
        if applied.get('status')=='confirmed':return _finish(sources,operation_key,acao,applied['result'],external)
    else:
        if pending:raise Conflict('há operação pendente neste registro; repetir a chave original antes')
        try:external=read_exclusive(path)
        except FileNotFoundError:external=None
        if external is not None and sha(external)==digest:raise Invalid('registro não está isolado; nada a reconciliar')
    if not copy or copy[0]!=digest and not row:
        raise Invalid('não há cópia íntegra da revisão vigente (nota anterior à versão 0.6.0); recupere o original de um backup')
    original=bytes(copy[1])
    if acao=='adotar' and external is None:raise Invalid('arquivo ausente; não há edição para adotar, use restaurar')
    if acao=='adotar':base,edited=_changes(family,original,external)
    if not row:
        with sources.connect() as c:
            c.execute('INSERT INTO reconciliations VALUES(?,?,?,?,?,?,?,?)',(operation_key,fingerprint,record_id,acao,external,'proposed',None,NOW()))
    if not pending:_put_back(path,original,external)
    if acao=='restaurar':
        return _finish(sources,operation_key,acao,{'id':record_id,'revision':revision},external)
    reason='edição externa adotada: '+motivo.strip()
    try:
        if family=='source':
            result=sources.apply(inner,'correct',text=edited['payload']['content'],ident=record_id,expected=revision,reason=reason)
        else:
            result=k.apply(inner,base['record_type'],edited['title'],edited['payload'],ident=record_id,expected=revision)
    except Invalid as error:
        # O cofre voltou ao original e a edição recusada segue guardada para consulta.
        return _finish(sources,operation_key,acao,{'id':record_id,'revision':revision,'rejected':str(error)},external)
    return _finish(sources,operation_key,acao,result,external)


def _status(k,key):
    with k.connect() as c:row=c.execute('SELECT status,result FROM operations WHERE key=?',(key,)).fetchone()
    return {'status':row[0],'result':json.loads(row[1])} if row else {'status':'unknown'}


def _finish(sources,key,acao,applied,external):
    adopted=acao=='adotar' and 'rejected' not in applied
    result={'status':'confirmed','action':'adotada' if adopted else 'restaurada','id':applied['id'],'revision':applied['revision'],
            'external_kept':external is not None and not adopted}
    if 'rejected' in applied:result['rejected']=applied['rejected']
    with sources.connect() as c:
        # Adotada, a edição já é a revisão vigente. Descartada, fica guardada: nada some sem rastro.
        c.execute("UPDATE reconciliations SET status='confirmed',result=?,external=CASE WHEN ? THEN NULL ELSE external END WHERE key=?",
                  (json.dumps(result,ensure_ascii=False),int(adopted),key))
    return result


def edicao_descartada(sources,operation_key):
    """Recupera a versão externa que não foi adotada."""
    with sources.connect() as c:
        _table(c);row=c.execute('SELECT external FROM reconciliations WHERE key=?',(operation_key,)).fetchone()
    if not row or row[0] is None:raise Invalid('não há edição guardada para esta chave')
    return bytes(row[0])
