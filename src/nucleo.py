"""Núcleo local: uma fonte por arquivo, com controle de concorrência por plataforma."""
import errno, hashlib, json, os, re, sqlite3, stat, time, unicodedata, uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

if os.name == 'nt':
    import ctypes
    import msvcrt
    _KERNEL32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _KERNEL32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    _KERNEL32.CreateFileW.restype = ctypes.c_void_p
    _KERNEL32.CloseHandle.argtypes = [ctypes.c_void_p]
    _KERNEL32.CloseHandle.restype = ctypes.c_int
    _KERNEL32.SetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    _KERNEL32.SetFileInformationByHandle.restype = ctypes.c_int
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
else:
    import fcntl

_JSON_DECODE = json._default_decoder.decode
_PARSE_MARKER = '\n---\n```brain-json\n'
_KEY_RE = re.compile(r'[A-Za-z0-9_-]{1,80}')
_HIST_NAME_RE = re.compile(r'(?:[1-9][0-9]*\.md|[1-9][0-9]*\.md\.tmp(?:-[A-Za-z0-9_-]+)?)')

HOME=Path(__file__).resolve().parent.parent
REAL_VAULT=Path(os.environ.get('EMC_VAULT',str(HOME/'meu-cofre'))).resolve()
REAL_SYSTEM=Path(os.environ.get('EMC_SYSTEM',str(HOME))).resolve()
def _authorized_env_roots():
    raw=os.environ.get('EMC_AUTHORIZED_ROOTS','')
    roots=[]
    for entry in raw.split(os.pathsep):
        cleaned=entry.strip()
        if not cleaned:continue
        try:roots.append(Path(cleaned).resolve())
        except (OSError,RuntimeError,ValueError):continue
    return roots
def is_authorized_scope(root,vault)->bool:
    try:r=Path(root).resolve(); v=Path(vault).resolve()
    except (OSError,RuntimeError,TypeError,ValueError):return False
    if r==REAL_SYSTEM and v==REAL_VAULT:return True
    temp=(REAL_SYSTEM/'testes_temporarios').resolve()
    if temp in r.parents and temp in v.parents:return True
    extra=_authorized_env_roots()
    if extra and any(r==base or base in r.parents for base in extra) and any(v==base or base in v.parents for base in extra):
        return True
    return False
def config_file(root,name):
    root=Path(root); direct=root/name; cfg=root/'config'/name
    return direct if direct.exists() or not cfg.exists() else cfg
NOW=lambda:datetime.now(timezone.utc).isoformat(timespec='seconds')
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'))
class Conflict(Exception): pass
class Uncertain(Exception): pass
class Locked(Exception): pass
class Invalid(Exception): pass

def exclusive(path,create=False,delete=False):
    if os.name != 'nt':
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT | os.O_EXCL
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Invalid('arquivo controlado deve ser regular e sem outros links físicos')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EAGAIN, errno.EACCES):
                    busy = Locked('arquivo ocupado; nenhuma escrita aplicada')
                    # Criar e travar são dois passos: um leitor pode travar no meio, e o arquivo já é nosso.
                    busy.created = create
                    raise busy from error
                raise
            verify_posix_file(path, fd)
            return os.fdopen(fd, 'r+b')
        except BaseException:
            os.close(fd)
            raise

    h = _KERNEL32.CreateFileW(str(path), 0x80000000 | 0x40000000 | (0x00010000 if delete else 0), 0, None, 1 if create else 3, 0x80, None)
    if h == _INVALID_HANDLE_VALUE:
        err = ctypes.get_last_error()
        if err in (32, 33): raise Locked('arquivo ocupado; nenhuma escrita aplicada')
        raise OSError(err, 'não foi possível abrir arquivo com exclusividade')
    try: fd = msvcrt.open_osfhandle(h, os.O_RDWR | os.O_BINARY)
    except Exception: _KERNEL32.CloseHandle(ctypes.c_void_p(h)); raise
    return os.fdopen(fd, 'r+b')


def verify_posix_file(path, fd, expected=None):
    """Recusa mudanças observáveis antes de confirmar um efeito sob trava cooperativa."""
    if expected is not None and os.pread(fd, len(expected) + 1, 0) != expected:
        raise Uncertain('conteúdo mudou durante a operação; reconciliar antes de repetir')
    try:
        named = os.stat(path, follow_symlinks=False)
    except FileNotFoundError as error:
        raise Uncertain('arquivo saiu do caminho durante a operação') from error
    opened = os.fstat(fd)
    if named.st_nlink != 1 or not os.path.samestat(named, opened):
        raise Uncertain('arquivo foi substituído ou religado durante a operação')


def remove_locked_file(path, stream, expected):
    if os.name != 'nt':
        verify_posix_file(path, stream.fileno(), expected)
        path.unlink()
        return

    disposition = ctypes.c_ubyte(1)
    if not _KERNEL32.SetFileInformationByHandle(ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno())), 4, ctypes.byref(disposition), ctypes.sizeof(disposition)):
        raise OSError(ctypes.get_last_error(), 'não foi possível marcar arquivo para exclusão')


READ_BACKOFF=(0.01,0.025,0.05,0.1)

def acquire_content(path,create=False,delete=False):
    """Repete só a aquisição em Locked; retorna uma vez, antes de executar qualquer corpo."""
    for attempt in range(len(READ_BACKOFF)+1):
        try:return exclusive(path,create=create,delete=delete)
        except Locked as busy:
            if attempt==len(READ_BACKOFF):raise
            create=create and not getattr(busy,'created',False)
            time.sleep(READ_BACKOFF[attempt])


def read_exclusive(path):
    with acquire_content(path) as stream:
        data = stream.read()
        if os.name != 'nt':
            verify_posix_file(path, stream.fileno())
        return data

def render(n):
    common=['id','record_type','schema_version','revision','title','created_at','updated_at','created_by','access_policy_ref','lifecycle_status','payload_format']
    return ('---\n'+''.join(k+': '+json.dumps(n[k],ensure_ascii=False)+'\n' for k in common)+'---\n```brain-json\n'+json.dumps(n['payload'],ensure_ascii=False,indent=2)+'\n```\n').encode('utf-8')
def parse(b):
    text = b.decode('utf-8')
    if not text.startswith('---\n') or not text.endswith('\n```\n'):
        raise Invalid('nota não corresponde ao formato controlado')
    sep_idx = text.find(_PARSE_MARKER, 4)
    body_end = len(text) - 5
    if sep_idx == -1 or sep_idx + len(_PARSE_MARKER) > body_end:
        raise Invalid('nota não corresponde ao formato controlado')
    h = {}
    for line in text[4:sep_idx].split('\n'):
        k, sep, v = line.partition(': ')
        if not sep or k in h: raise Invalid('cabeçalho inválido')
        h[k] = _JSON_DECODE(v)
    h['payload'] = _JSON_DECODE(text[sep_idx + len(_PARSE_MARKER):body_end]); return h

def _has_surrogate(text):
    return any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def _has_visible_text(text):
    return (isinstance(text, str) and '\x00' not in text and not _has_surrogate(text)
            and any(unicodedata.category(c)[0] not in ('C', 'Z', 'M') for c in text))


def filename(title,ident,existing):
    raw=unicodedata.normalize('NFC',str(title or ''))
    cleaned=''.join('' if unicodedata.category(c)=='Cf'
                    else (' ' if unicodedata.category(c) in ('Cc','Zl','Zp','Cs') or c in '<>:"/\\|?*' else c)
                    for c in raw)
    t=unicodedata.normalize('NFC',re.sub(r'\s+',' ',cleaned).strip(' .'))
    while t and (unicodedata.category(t[0]).startswith('M') or t[0] in ' .'):
        t=t[1:]
    t=unicodedata.normalize('NFC',t)[:90].rstrip(' .')
    stem=t.split('.',1)[0].strip(' .')
    if not t or re.fullmatch(r'(?:CON|PRN|AUX|NUL|CLOCK\$|COM[0-9\xb9\xb2\xb3]|LPT[0-9\xb9\xb2\xb3])',stem,re.I): t='Fonte'
    name=t+'.md'
    folded={unicodedata.normalize('NFC',str(x)).casefold() for x in existing if isinstance(x,str)}
    if name.casefold() in folded:
        short=re.sub(r'[^A-Za-z0-9_-]','',str(ident))[:8] or 'id'
        name=f'{t} — {short}.md'
        seq=2
        while name.casefold() in folded:
            name=f'{t} — {short}-{seq}.md'; seq+=1
    return name

class Store:
    is_authorized_scope=staticmethod(is_authorized_scope)
    def __init__(self,root=REAL_SYSTEM,vault=REAL_VAULT):
        self.root=Path(root).resolve(); self.vault=Path(vault).resolve()
        if not is_authorized_scope(self.root,self.vault):
            raise Invalid('raiz fora do escopo autorizado')
        self.folder=self.vault/'30_Fontes'; self.hist=self.root/'estado'/'revisoes'; self.db=self.root/'estado'/'controle.sqlite3'
        for p in (self.folder,self.hist,self.db.parent):p.mkdir(parents=True,exist_ok=True)
        self._folder_resolved=self.folder.resolve(); self._folder_ref=self.folder
        if self._folder_resolved.parent!=self.vault or self.hist.resolve().parent.parent!=self.root:raise Invalid('caminho redirecionado')
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, filename TEXT UNIQUE, revision INTEGER, digest TEXT)')
            c.execute('CREATE TABLE IF NOT EXISTS tombstones(record_id TEXT PRIMARY KEY, operation_key TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS operations(key TEXT PRIMARY KEY, fingerprint TEXT, status TEXT, record_id TEXT, expected INTEGER, filename TEXT, old_digest TEXT, new_digest TEXT, pending BLOB, result TEXT)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_store_ops_record_id ON operations(record_id, expected, status)')
            c.execute("CREATE INDEX IF NOT EXISTS idx_store_ops_pending ON operations(status) WHERE status != 'confirmed'")
            # Cópia íntegra da revisão vigente: sem ela, uma edição externa apagaria o original.
            c.execute('CREATE TABLE IF NOT EXISTS copies(record_id TEXT PRIMARY KEY, revision INTEGER, digest TEXT, data BLOB)')
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.db,timeout=15); c.execute('PRAGMA synchronous=FULL'); c.execute('PRAGMA secure_delete=ON')
        try:
            with c:yield c
        finally:c.close()
    def safe_path(self,name):
        if (not isinstance(name,str) or not name or '\x00' in name or _has_surrogate(name)
                or '/' in name or '\\' in name or name in ('.','..')):
            raise Invalid('caminho fora da pasta controlada')
        folder_resolved = self._folder_resolved if self._folder_ref == self.folder else self.folder.resolve()
        cand = self.folder / name
        if cand.is_symlink() or (hasattr(cand, 'is_junction') and cand.is_junction()):
            raise Invalid('caminho fora da pasta controlada')
        p = cand.resolve()
        if p.parent != folder_resolved or p.name != name or p.is_symlink(): raise Invalid('caminho fora da pasta controlada')
        return p
    def status(self,key):
        with self.connect() as c:r=c.execute('SELECT status,result FROM operations WHERE key=?',(key,)).fetchone()
        return {'status':'unknown'} if not r else {'status':r[0],'result':json.loads(r[1]) if r[1] else None}
    def read(self,ident):
        with self.connect() as c:
            if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():raise Invalid('registro excluído ou em exclusão')
            r=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
        if not r:raise Invalid('registro não encontrado')
        fname,rev,digest=r
        b=read_exclusive(self.safe_path(fname))
        if sha(b)!=digest:
            with self.connect() as c:
                if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():raise Invalid('registro excluído ou em exclusão')
                fresh=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
            if not fresh or fresh[0]!=fname or sha(b)!=fresh[2]:
                raise Conflict('edição externa detectada; reconciliação necessária')
            rev,digest=fresh[1],fresh[2]
        n=parse(b)
        if n['id']!=ident or n['revision']!=rev:raise Conflict('identidade ou revisão divergente')
        return n
    def _pending(self,ident):
        with self.connect() as c:
            return c.execute("SELECT 1 FROM operations WHERE record_id=? AND status!='confirmed'",(ident,)).fetchone() is not None
    def _isolate(self,isolated,ident,fname,reason,path):
        """Isola só a nota divergente, depois de confirmar que a divergência é estável.

        Escrita em andamento ou interrompida continua bloqueando: ali o estado é
        incerto por causa do próprio serviço, não de uma edição externa.
        """
        if isolated is None or self._pending(ident):
            raise Conflict('edição externa detectada; reconciliação necessária')
        time.sleep(0.025)
        with self.connect() as c:
            if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():return None
            row=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
        if not row:return None
        try:data=read_exclusive(path)
        except FileNotFoundError:data=None
        if data is not None and row[0]==fname and sha(data)==row[2]:
            n=parse(data)
            if n['id']==ident and n['revision']==row[1]:return n
        if self._pending(ident):raise Conflict('edição externa detectada; reconciliação necessária')
        isolated.append({'file':fname,'record_id':ident,'isolated':True,'reason':'arquivo ausente' if data is None else reason})
        return None
    def isolated(self):
        """Fontes fora de uso por divergência entre o arquivo e o registro confirmado."""
        found=[]; self.read_all(found); return found
    def read_all(self,isolated=None):
        """Sem `isolated`, qualquer divergência interrompe. Com uma lista, só a nota divergente sai."""
        with self.connect() as c:
            rows=c.execute('SELECT id,filename,revision,digest FROM records WHERE id NOT IN (SELECT record_id FROM tombstones) ORDER BY filename').fetchall()
        if not rows:
            return []
        if self.folder.is_symlink() or (hasattr(self.folder, 'is_junction') and self.folder.is_junction()):
            raise Invalid('caminho fora da pasta controlada')
        folder_resolved = self.folder.resolve()
        if folder_resolved.parent != self.vault:
            raise Invalid('caminho fora da pasta controlada')
        try:
            dir_entries = {e.name: e for e in os.scandir(folder_resolved)}
        except FileNotFoundError:
            dir_entries = {}
        result=[]
        for ident,fname,rev,digest in rows:
            if (not isinstance(fname,str) or not fname or '\x00' in fname or _has_surrogate(fname)
                    or '/' in fname or '\\' in fname or fname in ('.','..')):
                raise Invalid('caminho fora da pasta controlada')
            entry = dir_entries.get(fname)
            if entry is not None:
                if entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction()):
                    raise Invalid('caminho fora da pasta controlada')
                if os.name == 'nt' and getattr(entry.stat(follow_symlinks=False), 'st_reparse_tag', 0) != 0:
                    path = self.safe_path(fname)
                else:
                    path = folder_resolved / fname
            else:
                path = self.safe_path(fname)
            try:
                b=read_exclusive(path)
            except FileNotFoundError:
                with self.connect() as c:
                    if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():
                        continue
                n=self._isolate(isolated,ident,fname,'arquivo ausente',path)
                if n is not None:result.append(n)
                continue
            if sha(b)!=digest:
                with self.connect() as c:
                    if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():
                        continue
                    fresh=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
                if not fresh or fresh[0]!=fname or sha(b)!=fresh[2]:
                    n=self._isolate(isolated,ident,fname,'edição externa',path)
                    if n is not None:result.append(n)
                    continue
                rev,digest=fresh[1],fresh[2]
            n=parse(b)
            if n['id']!=ident or n['revision']!=rev:raise Conflict('identidade ou revisão divergente')
            result.append(n)
        return result
    def list(self):
        return [{'id':n['id'],'title':n['title'],'revision':n['revision']} for n in self.read_all([])]
    def _backfill_copies(self,c):
        """Guarda a cópia íntegra das fontes gravadas antes desta tabela existir."""
        rows=c.execute('SELECT r.id,r.filename,r.revision,r.digest FROM records r LEFT JOIN copies k ON k.record_id=r.id WHERE k.digest IS NOT r.digest').fetchall()
        for ident,fname,rev,digest in rows:
            try:data=read_exclusive(self.safe_path(fname))
            except (OSError,Locked,Invalid,Uncertain):continue
            if sha(data)==digest:c.execute('INSERT OR REPLACE INTO copies VALUES(?,?,?,?)',(ident,rev,digest,data))
    def _validate_parent(self,c,ref,ident):
        if ref['record_id']==ident:raise Invalid('fonte não pode ser sua própria origem')
        if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ref['record_id'],)).fetchone():
            raise Invalid('fonte de origem excluída ou em exclusão')
        row=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ref['record_id'],)).fetchone()
        if not row:raise Invalid('fonte de origem inexistente')
        if ref['revision']!=row[1]:raise Conflict('revisão da fonte de origem desatualizada')
        data=read_exclusive(self.safe_path(row[0]))
        if sha(data)!=row[2]:raise Conflict('fonte de origem alterada externamente')
        parent=parse(data)
        if parent.get('record_type')!='source' or parent.get('id')!=ref['record_id'] or parent.get('revision')!=row[1]:
            raise Conflict('identidade ou revisão da fonte de origem divergente')

    def apply(self,key,kind,title='',text='',ident='',expected=0,reason='',source_metadata=None):
        if not isinstance(key,str) or not _KEY_RE.fullmatch(key):raise Invalid('chave inválida')
        if kind not in ('create','correct') or not _has_visible_text(text) or len(text)>20000:raise Invalid('conteúdo ou operação inválidos')
        if kind=='create' and (not _has_visible_text(title) or len(title)>120):raise Invalid('título inválido')
        if kind=='correct' and (not _has_visible_text(reason) or len(reason)>500):raise Invalid('motivo de correção obrigatório')
        req={'kind':kind,'title':title,'text':text,'id':ident,'expected':expected,'reason':reason}
        if source_metadata is not None:
            from documentos import validate_metadata
            source_metadata=validate_metadata(source_metadata)
            req['source_metadata']=source_metadata
        fingerprint=sha(canon(req).encode())
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE'); op=c.execute('SELECT fingerprint,status,result,record_id FROM operations WHERE key=?',(key,)).fetchone()
            if op:
                if op[0]!=fingerprint:raise Conflict('chave reutilizada para outro pedido')
                if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(op[3],)).fetchone():raise Invalid('registro excluído ou em exclusão')
                if op[1]=='confirmed':return json.loads(op[2])
            else:
                self._backfill_copies(c)
                if kind=='create':
                    ident=str(uuid.uuid4()); expected=0; title=title.strip()
                    names=([r[0] for r in c.execute('SELECT filename FROM records').fetchall()]
                           +[r[0] for r in c.execute("SELECT filename FROM operations WHERE status!='confirmed' AND filename IS NOT NULL").fetchall()]
                           +[e.name for e in os.scandir(self.folder) if (e.name.lower().endswith('.md') if os.name=='nt' else e.name.endswith('.md'))])
                    name=filename(title,ident,names); oldhash=None; created=NOW()
                    n={'id':ident,'record_type':'source','schema_version':'0.1','revision':1,'title':title,'created_at':created,'updated_at':created,'created_by':'ponte_local','access_policy_ref':'proprietario_local','lifecycle_status':'active','payload_format':'brain_json_v1','payload':{'source_kind':'conversation','origin_description':'Relato fornecido à ponte pelo usuário','received_at':created,'availability_status':'retained','retention_conditions':'cofre pessoal local','content_locator':'payload.content','content':text}}
                else:
                    if c.execute("SELECT 1 FROM operations WHERE record_id=? AND status!='confirmed'",(ident,)).fetchone():
                        raise Conflict('operação pendente para este registro; reconciliar antes de repetir')
                    r=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
                    if not r or type(expected)!=int or r[1]!=expected:raise Conflict('revisão esperada não corresponde')
                    name,_,oldhash=r
                    old=read_exclusive(self.safe_path(name))
                    if sha(old)!=oldhash:raise Conflict('edição externa detectada')
                    n=parse(old); n['revision']=expected+1; n['updated_at']=NOW(); n['payload']['content']=text; n['payload']['correction']={'previous_revision':expected,'reason':reason.strip(),'corrected_at':n['updated_at']}
                if source_metadata is not None:
                    parent=source_metadata.get('parent_source_ref')
                    # Uma origem já registrada pode apontar uma revisão histórica legítima.
                    if parent is not None and (kind=='create' or parent!=n['payload'].get('parent_source_ref')):
                        self._validate_parent(c,parent,ident)
                    n['payload'].update(source_metadata)
                data=render(n); newhash=sha(data)
                c.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?,?)',(key,fingerprint,'proposed',ident,expected,name,oldhash,newhash,data,None))
        return self.finish(key)
    def finish(self,key):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE'); op=c.execute('SELECT status,record_id,expected,filename,old_digest,new_digest,pending,result FROM operations WHERE key=?',(key,)).fetchone()
            if not op:raise Invalid('operação desconhecida')
            status,ident,expected,name,oldhash,newhash,data,result=op
            if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():raise Invalid('registro excluído ou em exclusão')
            if status=='confirmed':return json.loads(result)
            row=c.execute('SELECT revision,digest FROM records WHERE id=?',(ident,)).fetchone()
            path=self.safe_path(name)
            if expected==0 and row is None and not path.exists():
                f=acquire_content(path,create=True)
            else:
                if not path.exists():raise Uncertain('arquivo ausente; reconciliar antes de repetir')
                f=acquire_content(path)
            with f:
                fd = f.fileno()
                old=f.read(); current=sha(old)
                if current==newhash:
                    pass # efeito anterior aplicado; confirmação perdida
                else:
                    if expected==0:
                        if old:raise Uncertain('criação parcial ou arquivo inesperado')
                    elif row!=(expected,oldhash) or current!=oldhash:
                        raise Conflict('revisão ou arquivo mudou; não sobrescrito')
                    if expected:
                        hist=(self.hist/ident); hist.mkdir(exist_ok=True); dest=hist/(str(expected)+'.md')
                        if dest.exists() and sha(dest.read_bytes())!=oldhash:raise Conflict('histórico divergente')
                        if not dest.exists():
                            tmp_hist=hist/f'{expected}.md.tmp-{uuid.uuid4().hex}'
                            try:
                                with tmp_hist.open('xb') as h:h.write(old);h.flush();os.fsync(h.fileno())
                                os.replace(tmp_hist,dest)
                            except BaseException:
                                if tmp_hist.exists():
                                    try:tmp_hist.unlink()
                                    except OSError:pass
                                raise
                    if os.name != 'nt':
                        verify_posix_file(path, fd, old)
                    f.seek(0); f.write(data); f.truncate(); f.flush(); os.fsync(fd)
                if os.name != 'nt':
                    verify_posix_file(path, fd, data)
                result={'status':'confirmed','id':ident,'revision':expected+1}
                if row is None:c.execute('INSERT INTO records VALUES(?,?,?,?)',(ident,name,expected+1,newhash))
                else:c.execute('UPDATE records SET revision=?,digest=? WHERE id=?',(expected+1,newhash,ident))
                c.execute('INSERT OR REPLACE INTO copies VALUES(?,?,?,?)',(ident,expected+1,newhash,data))
                c.execute('UPDATE operations SET status=?,pending=NULL,result=? WHERE key=?',('confirmed',json.dumps(result),key))
                c.commit()
            return result

    def delete(self,key,ident,expected):
        if not isinstance(key,str) or not _KEY_RE.fullmatch(key) or type(expected)!=int or expected<1:raise Invalid('pedido de exclusão inválido')
        fingerprint=sha(canon({'kind':'delete','id':ident,'expected':expected}).encode())
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            op=c.execute('SELECT fingerprint,status,result FROM operations WHERE key=?',(key,)).fetchone()
            if op:
                if op[0]!=fingerprint:raise Conflict('chave reutilizada para outro pedido')
                if op[1]=='confirmed':return json.loads(op[2])
            else:
                if c.execute('SELECT 1 FROM tombstones WHERE record_id=?',(ident,)).fetchone():raise Invalid('registro já está em exclusão')
                row=c.execute('SELECT filename,revision,digest FROM records WHERE id=?',(ident,)).fetchone()
                if not row or row[1]!=expected:raise Conflict('revisão esperada não corresponde')
                c.execute('INSERT INTO tombstones VALUES(?,?)',(ident,key))
                c.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?,?)',(key,fingerprint,'proposed',ident,expected,row[0],row[2],None,None,None))
        # O tombstone já foi confirmado: leituras e operações anteriores não servem a fonte.
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            status,name,oldhash,result=c.execute('SELECT status,filename,old_digest,result FROM operations WHERE key=?',(key,)).fetchone()
            if status=='confirmed':return json.loads(result)
            path=self.safe_path(name)
            hist=self.hist/ident
            # Primeiro os derivados, enquanto ainda se sabe o que procurar; a fonte sai por último.
            from exclusao import purge_state
            versions=[r[0] for r in c.execute('SELECT data FROM copies WHERE record_id=?',(ident,)).fetchall()]
            if hist.is_dir() and not hist.is_symlink():
                versions+=[p.read_bytes() for p in hist.iterdir() if p.is_file() and not p.is_symlink()]
            if path.exists():
                with acquire_content(path,delete=True) as f:
                    old = f.read()
                    if sha(old)!=oldhash:raise Conflict('arquivo alterado durante exclusão; não removido')
                    purge=purge_state(self.root,ident,versions+[old])
                    remove_locked_file(path, f, old)
            else:purge=purge_state(self.root,ident,versions)
            if hist.exists():
                if hist.is_symlink() or hist.resolve().parent!=self.hist.resolve():raise Invalid('histórico fora do escopo')
                for p in hist.iterdir():
                    if p.is_symlink() or not p.is_file() or not _HIST_NAME_RE.fullmatch(p.name):
                        raise Invalid('arquivo inesperado no histórico')
                    p.unlink()
                hist.rmdir()
            c.execute('UPDATE operations SET pending=NULL,filename=NULL WHERE record_id=?',(ident,))
            c.execute('DELETE FROM copies WHERE record_id=?',(ident,))
            c.execute('DELETE FROM records WHERE id=?',(ident,))
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reconciliations'").fetchone():
                c.execute('UPDATE reconciliations SET external=NULL WHERE record_id=?',(ident,))
            result={'status':'confirmed','id':ident,'effect':'excluded_from_controlled_store','state_purge':purge}
            c.execute('UPDATE operations SET status=?,result=? WHERE key=?',('confirmed',json.dumps(result),key))
            return result
