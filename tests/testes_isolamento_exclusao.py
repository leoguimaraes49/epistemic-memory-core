"""Nota editada por fora isola só ela; exclusão não deixa texto em estado/; firewall."""
import errno
import json
import multiprocessing
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import atribuicao as at
import exclusao
import reconciliacao
from conhecimento import Knowledge
from nucleo import Conflict,Invalid,REAL_SYSTEM,Store,render,sha
from reconciliacao import edicao_descartada,notas_isoladas,reconciliar_edicao
from recuperacao import Retrieval


def _writer(root,vault,ref,start,count):
    k=Knowledge(Store(root,vault))
    for i in range(start,start+count):
        k.apply(f'w{i}','entity',f'Conceito {i}',{'entity_kind':'concept','content':f'Item {i}','idea_scope':'teste',
            'identity_status':'provisional','origin_refs':[ref]})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='fixture-',dir=REAL_SYSTEM/'testes_temporarios');b=Path(self.tmp.name)
        self.s=Store(b/'sistema',b/'cofre');self.k=Knowledge(self.s);self.r=Retrieval(self.s)
        self.addCleanup(self.tmp.cleanup)
    def source(self,key,title,text):return self.s.apply(key,'create',title=title,text=text)
    def path(self,ident):
        with self.s.connect() as c:row=c.execute('SELECT filename FROM records WHERE id=?',(ident,)).fetchone()
        return self.s.folder/row[0]
    def concept(self,key,title,ref,content='Conteúdo do conceito'):
        return self.k.apply(key,'entity',title,{'entity_kind':'concept','content':content,'idea_scope':'teste',
            'identity_status':'provisional','origin_refs':[ref]})
    def ids(self,query):return {x['id'] for x in self.r.search(query)['results']}


class IsolationTests(Base):
    def setUp(self):
        super().setUp()
        self.quote=self.source('a','Cotação','A cotação do fornecedor Alfa é 100 reais.')
        self.minutes=self.source('b','Ata','A ata registra a reunião sobre jardinagem.')
        self.on_quote=self.concept('ca','Custo Alfa',{'record_id':self.quote['id'],'revision':1})
        self.on_minutes=self.concept('cb','Jardim',{'record_id':self.minutes['id'],'revision':1})

    def test_edited_source_isolates_only_it_and_derivatives(self):
        p=self.path(self.minutes['id']);p.write_bytes(p.read_bytes().replace('jardinagem'.encode(),'pesca'.encode()))
        self.assertEqual({x['id'] for x in self.s.list()},{self.quote['id']})
        found=self.ids('cotação fornecedor ata jardim pesca custo')
        self.assertIn(self.quote['id'],found);self.assertIn(self.on_quote['id'],found)
        self.assertNotIn(self.minutes['id'],found);self.assertNotIn(self.on_minutes['id'],found)
        self.assertEqual(self.k.read(self.on_minutes['id'])['validity'],'needs_revalidation')
        with self.assertRaises(Conflict):self.s.read(self.minutes['id'])
        with self.assertRaises(Conflict):self.k.read(self.minutes['id'])
        self.assertEqual([n['record_id'] for n in notas_isoladas(self.s)],[self.minutes['id']])
        # O resto do cofre continua aceitando escrita.
        self.source('c','Nova','Fonte nova com o cofre ainda isolando uma nota.')
        self.concept('cc','Outro',{'record_id':self.quote['id'],'revision':1})
        with self.assertRaises((Invalid,Conflict)):self.concept('cd','Sobre a isolada',{'record_id':self.minutes['id'],'revision':1})

    def test_edited_or_missing_knowledge_isolates_only_it(self):
        path=self.k.catalog()[1][self.on_minutes['id']];good=path.read_bytes()
        for damage in (lambda:path.write_bytes(good+b'\nexterno'),lambda:path.write_bytes(good[:40]),path.unlink):
            damage();records,_,issues=self.k.catalog()
            self.assertEqual([i['record_id'] for i in issues if i.get('isolated')],[self.on_minutes['id']])
            self.assertIn(self.on_quote['id'],records);self.assertIn(self.on_quote['id'],self.ids('custo alfa conteúdo'))
            with self.assertRaises(Conflict):
                self.k.apply('mudar','entity','Jardim',{},ident=self.on_minutes['id'],expected=1)
        path.write_bytes(good);self.assertEqual(self.k.isolated(),[])

    def test_stray_copy_does_not_stop_the_vault(self):
        path=self.k.catalog()[1][self.on_minutes['id']];path.with_name('Jardim (1).md').write_bytes(path.read_bytes())
        path.with_name('A cópia.md').write_bytes(path.read_bytes())
        records,_,issues=self.k.catalog()
        self.assertIn(self.on_minutes['id'],records);self.assertEqual(len(issues),2)
        self.assertFalse(any(i.get('isolated') for i in issues))

    def test_restore_brings_back_the_original_and_keeps_the_discarded_edit(self):
        p=self.path(self.minutes['id']);original=p.read_bytes();edited=original.replace(b'jardinagem',b'pesca');p.write_bytes(edited)
        r=reconciliar_edicao(self.s,'r1',self.minutes['id'],'restaurar')
        self.assertEqual((r['action'],r['revision'],r['external_kept']),('restaurada',1,True))
        self.assertEqual(p.read_bytes(),original);self.assertEqual(self.s.isolated(),[])
        self.assertIn(self.on_minutes['id'],self.ids('jardim conteúdo'))
        self.assertEqual(edicao_descartada(self.s,'r1'),edited)
        self.assertEqual(reconciliar_edicao(self.s,'r1',self.minutes['id'],'restaurar'),r)
        with self.assertRaises(Conflict):reconciliar_edicao(self.s,'r1',self.minutes['id'],'adotar','outro pedido')

    def test_restore_missing_file(self):
        p=self.path(self.minutes['id']);original=p.read_bytes();p.unlink()
        with self.assertRaises(Invalid):reconciliar_edicao(self.s,'r0',self.minutes['id'],'adotar','não há o que adotar')
        reconciliar_edicao(self.s,'r1',self.minutes['id'],'restaurar');self.assertEqual(p.read_bytes(),original)

    def test_adopt_becomes_a_normal_revision_with_history(self):
        p=self.path(self.minutes['id']);original=p.read_bytes();p.write_bytes(original.replace(b'jardinagem',b'pesca'))
        r=reconciliar_edicao(self.s,'r1',self.minutes['id'],'adotar','corrigi a pauta à mão')
        self.assertEqual((r['action'],r['revision'],r['external_kept']),('adotada',2,False))
        note=self.s.read(self.minutes['id'])
        self.assertIn('pesca',note['payload']['content']);self.assertIn('edição externa adotada',note['payload']['correction']['reason'])
        self.assertEqual((self.s.hist/self.minutes['id']/'1.md').read_bytes(),original)
        self.assertEqual(self.k.read(self.on_minutes['id'])['validity'],'needs_revalidation')
        self.assertEqual(reconciliar_edicao(self.s,'r1',self.minutes['id'],'adotar','corrigi a pauta à mão'),r)

    def test_adopt_knowledge_passes_through_normal_validation(self):
        path=self.k.catalog()[1][self.on_minutes['id']];good=path.read_bytes()
        path.write_bytes(good.replace('Conteúdo do conceito'.encode(),'Conteúdo revisto'.encode()))
        self.assertEqual(reconciliar_edicao(self.s,'r1',self.on_minutes['id'],'adotar','revisão')['revision'],2)
        self.assertEqual(self.k.read(self.on_minutes['id'])['record']['payload']['content'],'Conteúdo revisto')
        # Edição que quebra o contrato não entra: o cofre volta ao original e nada se perde.
        good=path.read_bytes();bad=good.replace(b'"provisional"',b'"inventado"');path.write_bytes(bad)
        r=reconciliar_edicao(self.s,'r2',self.on_minutes['id'],'adotar','não deveria passar')
        self.assertEqual(r['action'],'restaurada');self.assertIn('rejected',r)
        self.assertEqual(path.read_bytes(),good);self.assertEqual(edicao_descartada(self.s,'r2'),bad)

    def test_adopt_refuses_control_fields_and_unreadable_edit(self):
        p=self.path(self.minutes['id']);good=p.read_bytes()
        for bad in (good.replace(b'revision: 1',b'revision: 9'),good.replace(b'"ponte_local"',b'"outra pessoa"'),good[:50],good.replace(b'conversation',b'document')):
            p.write_bytes(bad)
            with self.assertRaises(Invalid):reconciliar_edicao(self.s,'x'+sha(bad)[:8],self.minutes['id'],'adotar','tentativa')
            self.assertEqual(p.read_bytes(),bad,'recusa não pode mexer no arquivo')
        p.write_bytes(good)
        with self.assertRaises(Invalid):reconciliar_edicao(self.s,'nada',self.minutes['id'],'restaurar')

    def test_interrupted_reconciliation_resumes_without_losing_either_version(self):
        p=self.path(self.minutes['id']);original=p.read_bytes();p.write_bytes(original.replace(b'jardinagem',b'pesca'))
        for target in ('_put_back','_finish'):
            with patch.object(reconciliacao,target,side_effect=RuntimeError('queda')),self.assertRaises(RuntimeError):
                reconciliar_edicao(self.s,'r1',self.minutes['id'],'adotar','pauta')
        r=reconciliar_edicao(self.s,'r1',self.minutes['id'],'adotar','pauta')
        self.assertEqual((r['action'],r['revision']),('adotada',2));self.assertIn('pesca',self.s.read(self.minutes['id'])['payload']['content'])

    def test_vault_from_before_copies_is_protected_on_first_write(self):
        with self.s.connect() as c:c.execute('DELETE FROM copies')
        with self.k.connect() as c:c.execute('DELETE FROM copies')
        p=self.path(self.minutes['id']);good=p.read_bytes();p.write_bytes(good+b' ')
        with self.assertRaisesRegex(Invalid,'cópia íntegra'):reconciliar_edicao(self.s,'r1',self.minutes['id'],'restaurar')
        p.write_bytes(good);self.source('z','Primeira escrita','Dispara a guarda das cópias.')
        self.concept('zz','Primeiro conceito',{'record_id':self.quote['id'],'revision':1})
        with self.s.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM copies').fetchone()[0],3)
        with self.k.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM copies').fetchone()[0],3)

    def test_note_born_during_the_scan_is_not_reported_as_a_foreign_file(self):
        # A lista foi lida, outra gravação criou a nota, e o arquivo apareceu ainda vazio.
        stale=self.k._load_db_state();born=self.concept('cn','Nasceu Agora',{'record_id':self.quote['id'],'revision':1})
        path=self.k.catalog()[1][born['id']];import conhecimento
        for still_empty in (True,False):
            states=[stale];reads=[still_empty];real_state=self.k._load_db_state;real_read=conhecimento.read_exclusive
            def state():return states.pop() if states else real_state()
            def read(p):
                if Path(p)==path and reads and reads.pop():return b''
                return real_read(p)
            with patch.object(self.k,'_load_db_state',state),patch('conhecimento.read_exclusive',read):
                records,paths,issues=self.k.catalog()
            self.assertEqual(issues,[]);self.assertIn(born['id'],records);self.assertEqual(paths[born['id']],path)
            self.assertEqual(states,[])
        # Arquivo estranho de verdade continua sendo apontado.
        path.with_name('estranho.md').write_text('não é nota controlada',encoding='utf-8')
        self.assertEqual([i['reason'] for i in self.k.catalog()[2]],['formato não reconhecido'])

    @unittest.skipIf(os.name=='nt','no Windows criar e travar são um passo só')
    def test_reader_locking_a_newborn_file_does_not_break_the_write(self):
        import nucleo
        real=nucleo.fcntl.flock;refused=[]
        def flock(fd,op):
            if os.fstat(fd).st_size==0 and len(refused)<2:refused.append(fd);raise BlockingIOError(errno.EAGAIN,'ocupado')
            return real(fd,op)
        with patch('nucleo.fcntl.flock',flock):
            source=self.source('nova','Fonte Nova','Texto da fonte nova.')
            refused.clear();note=self.concept('nota','Nota Nova',{'record_id':source['id'],'revision':1})
        self.assertEqual(len(refused),2);self.assertIn(note['id'],self.k.catalog()[0])

    def test_concurrent_creation_is_not_reported_as_missing_or_isolated(self):
        ref={'record_id':self.quote['id'],'revision':1};ctx=multiprocessing.get_context('spawn')
        workers=[ctx.Process(target=_writer,args=(str(self.s.root),str(self.s.vault),ref,n*100,12)) for n in (1,2)]
        for w in workers:w.start()
        reads=0
        while any(w.is_alive() for w in workers):
            try:issues=self.k.catalog()[2]
            except Conflict as error:
                self.assertNotIn('ausente',str(error));continue
            self.assertFalse(any(i.get('isolated') for i in issues),issues);reads+=1
        for w in workers:w.join();self.assertEqual(w.exitcode,0)
        self.assertGreater(reads,0);self.assertEqual(len(self.k.catalog()[0]),4+24)


class DeletionTests(Base):
    TEXT='O cliente Fulano Fictício deve "R$ 4.321" até sexta.\nSegunda linha sigilosa com acento: ação.'
    def state_files_with(self,*texts):
        needles=[n.encode() for n in exclusao._variants(texts)]
        return [str(p.relative_to(self.s.root)) for p in (self.s.root/'estado').rglob('*') if p.is_file() and any(n in p.read_bytes() for n in needles)]

    def test_no_trace_in_state_after_deletion(self):
        from coordenador import Coordinator
        from evidencias import inspect_response
        keep=self.source('k','Outra','Fonte que continua no cofre depois da exclusão.')
        x=self.source('a','Dívida sigilosa',self.TEXT)
        self.s.apply('c','correct',ident=x['id'],expected=1,text=self.TEXT+' Corrigido.',reason='ajuste')
        for q in ('cliente fulano','sigilosa','Segunda linha sigilosa com acento: ação.'):self.r.search(q);self.k.search(q)
        inspect_response(self.s,'resp',{'answer':'c1 = 1','answer_format':'controlled','claims':[{'id':'c1','kind':'field',
            'refs':[{'record_id':x['id'],'revision':2,'path':'/n'}],'value':1}],'citations':[]})
        state=self.s.root/'estado'
        for name,table,cols in (('sdk_operacoes.sqlite3','sdk_operation_receipts','domain,operation_key,request_fingerprint,record_id,revision,receipt_json,created_at'),
                                ('gateway_operacoes.sqlite3','operation_receipts','endpoint_kind,operation_key,fingerprint,record_id,revision,confirmed_at,receipt_json')):
            c=sqlite3.connect(state/name)
            with c:
                c.execute(f'CREATE TABLE {table}({cols})');body=json.dumps({'content':self.TEXT,'nested':json.dumps({'t':self.TEXT})})
                c.execute(f'INSERT INTO {table}({cols}) VALUES(?,?,?,?,?,?,?)',['x','k','f',x['id'],1,body,body])
            c.close()
        (state/'coordenacao').mkdir(exist_ok=True);engine=Coordinator(state/'coordenacao')
        with engine.connect() as c:
            c.execute("INSERT INTO demands(id,request_key,payload,status) VALUES('d1','k1',?,'queued')",(json.dumps({'input':{'text':self.TEXT}},ensure_ascii=False),))
            c.execute("INSERT INTO demands(id,request_key,payload,status) VALUES('d2','k2',?,'completed')",(json.dumps({'input':{'text':'outra demanda'}}),))
            c.execute("INSERT INTO steps(demand_id,id,position,status,result) VALUES('d1','s1',0,'completed',?)",(json.dumps({'quote':'Segunda linha sigilosa com acento: ação.','record_id':x['id']}),))
        models=state/'modelos'/'d1';models.mkdir(parents=True);(models/'x.jsonl').write_text(json.dumps({'text':'cita: Segunda linha sigilosa com acento: ação.'}),encoding='utf-8')
        self.assertGreaterEqual(len(self.state_files_with(self.TEXT)),6)

        result=self.s.delete('del',x['id'],2)
        self.assertEqual(result['state_purge']['residues'],[])
        self.assertEqual(self.state_files_with(self.TEXT,'Segunda linha sigilosa com acento: ação.','Dívida sigilosa'),[])
        self.assertEqual(self.s.delete('del',x['id'],2),result)
        with engine.connect() as c:
            rows={r['id']:(r['status'],json.loads(r['payload'])) for r in c.execute('SELECT * FROM demands')}
        self.assertEqual(rows['d1'],('cancelled',{'input':{'text':exclusao.MARCA}}));self.assertEqual(rows['d2'][0],'completed')
        self.assertIn(keep['id'],self.ids('continua cofre'));self.assertEqual(self.s.read(keep['id'])['revision'],1)

    def test_quote_in_live_derivative_is_reported_not_hidden(self):
        x=self.source('a','Curta','Frase inteira citada pela derivada.')
        self.concept('c','Cita a fonte',{'record_id':x['id'],'revision':1},content='Frase inteira citada pela derivada.')
        result=self.s.delete('del',x['id'],1)
        self.assertIn('conhecimento.sqlite3',result['state_purge']['residues'])
        self.assertEqual(self.k.stale(self.k.catalog()[0]),{next(i for i in self.k.catalog()[0])})

    def test_interrupted_deletion_resumes_clean(self):
        x=self.source('a','Sigilo',self.TEXT);self.r.search('cliente fulano')
        with patch('nucleo.remove_locked_file',side_effect=RuntimeError('queda')),self.assertRaises(RuntimeError):self.s.delete('del',x['id'],1)
        with self.assertRaises(Invalid):self.s.read(x['id'])
        self.path(x['id']).unlink()
        self.assertEqual(self.s.delete('del',x['id'],1)['state_purge']['residues'],[]);self.assertEqual(self.state_files_with(self.TEXT),[])

    def test_text_erased_before_secure_delete_also_goes(self):
        x=self.source('a','Sigilo',self.TEXT)
        c=sqlite3.connect(self.r.db);c.execute('PRAGMA secure_delete=OFF')
        with c:c.execute('INSERT INTO cache VALUES(?,?,?)',('velho','g',self.TEXT*50))
        with c:c.execute("DELETE FROM cache WHERE key='velho'")
        c.close();self.assertIn('estado'+os.sep+'recuperacao.sqlite3',self.state_files_with(self.TEXT))
        self.s.delete('del',x['id'],1);self.assertEqual(self.state_files_with(self.TEXT),[])


class InterruptedCorrectionTests(unittest.TestCase):
    """A nota corrigida foi gravada, mas o processo caiu antes da confirmação."""
    def setUp(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]));self.addCleanup(sys.path.pop,0)
        self.tmp=tempfile.TemporaryDirectory(prefix='fixture-',dir=REAL_SYSTEM/'testes_temporarios',ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        access=patch.dict(os.environ,{'CEREBRO_PESSOAL_ACESSO':'permitido'});access.start();self.addCleanup(access.stop)

    def check(self,store,create,correct,suspended):
        ident=create();self.assertEqual(len(Knowledge(store).catalog()[0]),1)
        note=Knowledge(store).apply('nota','entity','Custo',{'entity_kind':'concept','content':'Cabe no teto','idea_scope':'teste',
            'identity_status':'provisional','origin_refs':[{'record_id':ident,'revision':1}]})
        real=os.fsync;calls=[]
        def fsync(fd):
            real(fd);calls.append(fd)
            if len(calls)==2:raise KeyboardInterrupt      # 1: histórico; 2: a própria nota
        with patch('nucleo.os.fsync',fsync),self.assertRaises(KeyboardInterrupt):correct(ident)
        with self.assertRaises(Conflict):Knowledge(store).catalog()
        self.assertEqual(suspended(correct(ident)),[note['id']])
        records=Knowledge(store).catalog()[0]
        self.assertEqual(records[ident]['revision'],2);self.assertEqual(Knowledge(store).stale(records),{note['id']})

    def test_sdk_resumes(self):
        from apps.agent_memory_sdk import EpistemicMemoryClient
        m=EpistemicMemoryClient.from_workspace(self.tmp.name,enable_embeddings=False)
        self.check(m.store,lambda:m.remember_source('Cotação','Custa 100 reais.')['id'],
            lambda i:m.rectify_source(i,1,'Custa 200 reais.','novo preço',operation_key='corr'),lambda r:r['newly_suspended_ids'])

    def test_gateway_resumes(self):
        from apps.http_gateway.server import EpistemicGatewayRuntime
        g=EpistemicGatewayRuntime.from_workspace(self.tmp.name,enable_embeddings=False)
        self.check(g.store,lambda:g.store.apply('fonte','create',title='Cotação',text='Custa 100 reais.')['id'],
            lambda i:g.rectify_source({'operation_key':'corr','record_id':i,'expected_revision':1,'content':'Custa 200 reais.','reason':'novo preço'}),
            lambda r:r['newly_suspended_ids'])

    def test_dossier_resumes(self):
        from apps.dossie_studio.engine_adapter import DossieWorkspace
        base=Path(self.tmp.name);d=DossieWorkspace(base/'sistema',base/'cofre')
        self.check(d.store,lambda:d.store.apply('fonte','create',title='Cotação',text='Custa 100 reais.')['id'],
            lambda i:d.rectify_source('corr',i,1,'Custa 200 reais.','novo preço'),lambda r:r['newly_suspended_ids'])


class AttributionTests(unittest.TestCase):
    def setUp(self):
        person=lambda i,n:{'id':i,'record_type':'entity','revision':1,'title':n,'payload':{'entity_kind':'person','display_name':n,'aliases':[],'identity_status':'identified'}}
        self.records={'1':person('1','Ana'),'2':person('2','Bruno')}
    def quote(self,subject,text,value,owner=None):
        try:return at.validate_quote(subject,text,self.records,owner,value)['status']
        except at.AttributionError as e:return 'bloqueado'
    def test_reported_speech_is_not_a_fact_about_the_speaker(self):
        for text in ('Ana disse que Bruno mora em Lavras','Ana me contou que Bruno mora em Lavras','Ana acha que o Bruno mora em Lavras','Ana já disse para mim que Bruno mora em Lavras'):
            self.assertEqual(self.quote('1',text,'Lavras'),'bloqueado',text)
        self.assertEqual(self.quote('1','Eu acho que Bruno mora em Lavras','Lavras',owner='1'),'bloqueado')
        self.assertEqual(self.quote('1','Ana disse que ela mora em Lavras','Lavras'),'unresolved')
    def test_good_cases_still_pass(self):
        for text in ('Ana mora em Lavras','Ana disse que mora em Lavras','Ana mora em Lavras e Bruno em Ijaci'):
            self.assertEqual(self.quote('1',text,'Lavras'),'checked_for_known_mentions',text)
        self.assertEqual(self.quote('1','Eu disse que moro em Lavras','Lavras',owner='1'),'checked_for_known_mentions')
    def test_number_inside_another_is_blocked(self):
        for value,text in (('100','Ana recebe 1000 reais'),(100,'Ana recebe 2100 reais'),('100','Ana recebe 100,50 reais'),('30','Ana chega 10:30')):
            self.assertEqual(self.quote('1',text,value),'bloqueado',(value,text))
        for value,text in (('100','Ana recebe 100 reais.'),('100,50','Ana recebe R$ 100,50.'),('10:30','Ana chega 10:30')):
            self.assertEqual(self.quote('1',text,value),'checked_for_known_mentions',(value,text))
    def test_faithful_report_can_be_repeated_but_not_distorted(self):
        text='Ana disse que Bruno mora em Lavras.'
        self.records['s']={'id':'s','record_type':'source','revision':1,'title':'t','payload':{'source_kind':'conversation','content':text}}
        cite=[{'record_id':'s','revision':1,'quote':text}]
        self.assertNotEqual(at.check_answer(text,cite,self.records)['status'],'rejected')
        for answer in ('Bruno disse que Ana mora em Lavras.','Ana mora em Lavras.','Bruno mora em Lavras.','Ana disse que Bruno mora em Ijaci.'):
            self.assertEqual(at.check_answer(answer,cite,self.records)['status'],'rejected',answer)


if __name__=='__main__':unittest.main(verbosity=2)
