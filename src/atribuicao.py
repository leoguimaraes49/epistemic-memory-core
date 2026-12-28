"""Controles locais de atribuição, sem certificar semântica livre ou diagnóstico.

Reconhece nomes/aliases já cadastrados e a primeira pessoa explicitamente
vinculada ao proprietário configurado. Ambiguidades não são resolvidas por
similaridade, frequência ou pela ordem das entidades no catálogo.
"""
import json,re,unicodedata
from nucleo import Invalid,Conflict,config_file


class AttributionError(Invalid):
    def __init__(self,reason,*,ambiguous=False):
        self.reason=reason;self.ambiguous=ambiguous
        super().__init__('atribuição precisa de revisão: '+reason)


_FIRST_PERSON_SEARCH_RE = re.compile(r'^\s*(?:eu\b|sou\b|estou\b|tenho\b|prefiro\b|nasci\b|moro\b|trabalho\b|estudo\b|quero\b|gosto\b|sinto\b|fiz\b|vou\b|consigo\b)')
_FIRST_PERSON_MATCH_RE = re.compile(r'^(?:eu|sou|estou|tenho|prefiro|nasci|moro|trabalho|estudo|quero|gosto|sinto|fiz|vou|consigo)\b')
_VOCE_SEARCH_RE = re.compile(r'\bvoce\b')
_VOCE_MATCH_RE = re.compile(r'^voce\b')
_CLAUSE_SPLIT_RE = re.compile(r'(?<=[.!?;])\s+|\n+|\s+(?:e|mas|enquanto|já)\s+(?=(?:eu\b|sou\b|você\b|[A-ZÀ-Ý]))')
_PRONOUN_RE = re.compile(r'\b(ele|ela|dele|dela|eles|elas)\b')
_PRONOUN4_RE = re.compile(r'\b(ele|ela|dele|dela)\b')
_SHORT_FIRST_RE = re.compile(r'^\s*(?:eu|sou|estou|tenho)\b')
_DIGIT_RE = re.compile(r'\d')
_NUMBERS_RE = re.compile(r'\d+(?:[.,:]\d+)*')
_WORD_RE = re.compile(r'\w+')


def normalized(text):
    s = str(text)
    if s.isascii():
        return s.lower()
    return ''.join(c for c in unicodedata.normalize('NFKD', s).casefold()
                   if not unicodedata.combining(c))


def _is_active_person(record):
    return (isinstance(record, dict) and record.get('record_type') == 'entity'
            and record.get('payload', {}).get('entity_kind') == 'person'
            and record['payload'].get('identity_status') != 'merged')


def persons(records):
    return {i: r for i, r in records.items() if _is_active_person(r)}


def aliases(record):
    p=record['payload'];extra=p.get('aliases',[])
    if not isinstance(extra,list):raise Invalid('aliases de pessoa precisam de uma lista explícita')
    values=[p.get('display_name','')]+extra
    return {normalized(x).strip() for x in values if isinstance(x,str) and len(x.strip())>=2}


def _person_alias_entries(records):
    entries = []
    for ident, record in records.items():
        if _is_active_person(record):
            names = sorted(aliases(record), key=len, reverse=True)
            patterns = [(name, re.compile(r'(?<!\w)' + re.escape(name) + r'(?!\w)'),
                         re.compile(r'^(?:o |a )?' + re.escape(name) + r'(?!\w)')) for name in names]
            entries.append((ident, patterns))
    return entries


def owner_id(root,records):
    path=config_file(root,'execucao.json')
    if not path.exists():return None
    if path.is_symlink():raise Invalid('configuração de identidade redirecionada')
    ident=json.loads(path.read_text(encoding='utf-8')).get('owner_person_id')
    if ident is None:return None
    if not isinstance(ident,str) or not _is_active_person(records.get(ident)):
        raise Invalid('proprietário configurado não corresponde a pessoa atual')
    return ident


def speaker_for_source(record,owner):
    # A primeira pessoa de um artigo, documento ou saída de ferramenta não é
    # uma credencial para atribuir a frase ao proprietário do cofre.
    return owner if record.get('payload',{}).get('source_kind') in ('conversation','conversation_turn','observation_record') else None


def mentions(text,records,owner=None,answer=False,*,_person_aliases=None):
    text=normalized(text);hits=[]
    entries = _person_alias_entries(records) if _person_aliases is None else _person_aliases
    for ident, patterns in entries:
        for _, search_re, _ in patterns:
            for match in search_re.finditer(text):
                hits.append((match.start(),match.end(),ident))
    # Um nome completo prevalece sobre um alias curto contido nele. Homônimos
    # completos, em contrapartida, continuam ambíguos.
    found={i for a,b,i in hits if not any(c<=a and b<=d and (c<a or b<d) for c,d,_ in hits)}
    if owner:
        if _FIRST_PERSON_SEARCH_RE.search(text) or answer and _VOCE_SEARCH_RE.search(text):found.add(owner)
    return found


def clauses(text):
    # Delimitação conservadora: não infere correferência entre duas frases.
    return [part.strip() for part in _CLAUSE_SPLIT_RE.split(text) if part.strip()]


# "Ana disse que Bruno mora em Lavras": quem fala não é de quem se fala.
_REPORTED_RE=re.compile(
    r'^(?P<who>.{1,120}?)\s+(?:(?:ja|sempre|tambem|so|me|nos|lhe|te)\s+)*'
    r'(?:disse|diz|dizia|digo|falou|fala|falei|contou|conta|contei|afirmou|afirma|afirmei|relatou|relata|relatei|'
    r'informou|informa|informei|comentou|comenta|comentei|explicou|explica|expliquei|garantiu|garante|garanti|'
    r'mencionou|menciona|mencionei|escreveu|escreve|escrevi|respondeu|responde|respondi|acha|achou|achava|acho|achei|'
    r'acredita|acreditava|acredito|pensa|penso|sabe|sei|soube|percebeu|percebi|confirmou|confirma|confirmei)\s+'
    r'(?:(?:a|ao|para|pra|pro)\s+\S+\s+)?que\s+(?P<what>.+)$',re.S)
_REPORTED_PRONOUN_RE=re.compile(r'^(?:ele|ela|eles|elas|dele|dela)\b')


def _reported(text,records,owner=None,answer=False,*,_person_aliases=None):
    """(quem fala, de quem se fala) em fala relatada; None nas demais frases."""
    match=_REPORTED_RE.match(normalized(text).lstrip(' \t\r\n"\'—-'))
    if not match:return None
    who=primary_mentions(match['who'],records,owner,answer,_person_aliases=_person_aliases)
    if owner and not who and match['who'].strip() in ('eu','voce' if answer else 'eu'):who={owner}
    if not who:return None
    if _REPORTED_PRONOUN_RE.match(match['what']):return who,None
    return who,primary_mentions(match['what'],records,owner,answer,_person_aliases=_person_aliases)


def primary_mentions(text,records,owner=None,answer=False,*,_person_aliases=None):
    """Um nome citado como objeto não substitui o sujeito explícito da frase."""
    report=_reported(text,records,owner,answer,_person_aliases=_person_aliases)
    if report is not None:
        who,about=report
        # Pronome não diz de quem se fala; sem sujeito novo, a fala é sobre quem fala.
        return set() if about is None else who|about
    plain=normalized(text).lstrip(' \t\r\n"\'—-')
    if owner and (_FIRST_PERSON_MATCH_RE.match(plain)
                  or answer and _VOCE_MATCH_RE.match(plain)):
        return {owner}
    candidates=[]
    entries = _person_alias_entries(records) if _person_aliases is None else _person_aliases
    for ident, patterns in entries:
        for name, _, head_re in patterns:
            if head_re.match(plain):candidates.append((len(name),ident))
    if candidates:
        longest=max(n for n,_ in candidates)
        return {i for n,i in candidates if n==longest}
    return mentions(text,records,owner,answer,_person_aliases=entries)


def _has_literal(literal,text):
    """Valor inteiro, não pedaço: 100 não está em 1000 nem em 100,50."""
    return bool(re.search(r'(?<!\w)(?<!\d[.,:])'+re.escape(literal)+r'(?!\w)(?![.,:]\d)',text))


def validate_quote(subject,quote,records,owner=None,value=None,*,_person_aliases=None):
    if not _is_active_person(records.get(subject)):return {'status':'not_applicable'}
    entries = _person_alias_entries(records) if _person_aliases is None else _person_aliases
    parts=clauses(quote)
    literal=normalized(value).strip() if isinstance(value,(str,int,float)) and not isinstance(value,bool) else ''
    selected=[part for part in parts if literal and _has_literal(literal,normalized(part))]
    examined=selected or parts
    found=set().union(*(primary_mentions(part,records,owner,_person_aliases=entries) for part in examined))
    if found and subject not in found:raise AttributionError('trecho identifica outra pessoa')
    if len(found)>1:raise AttributionError('trecho mistura pessoas sem vínculo inequívoco',ambiguous=True)
    if not found:
        pronoun=bool(_PRONOUN_RE.search(normalized(quote)))
        return {'status':'unresolved' if pronoun or len(entries)>1 else 'limited',
                'reason':'sujeito não explicitado no trecho'}
    # Detecta troca de números literais, sem alegar equivalência de paráfrases.
    if literal and _DIGIT_RE.search(literal) and not selected:
        numbers=_NUMBERS_RE.findall(literal)
        quote_nums=_NUMBERS_RE.findall(normalized(quote))
        if any(n not in quote_nums for n in numbers):
            raise AttributionError('valor numérico não corresponde ao trecho do sujeito')
    return {'status':'checked_for_known_mentions','scope':'identidade por menções explícitas; conteúdo permanece revisável'}


def validate_assertion(payload,records,owner=None):
    subject=payload.get('subject_ref',{}).get('record_id')
    if not _is_active_person(records.get(subject)):return {'status':'not_applicable'}
    entries=_person_alias_entries(records)
    evidence=payload.get('attribution_evidence')
    value=payload.get('value',{}).get('content')
    bases=payload.get('source_refs',[]) if payload.get('nature')!='inference' else payload.get('basis_refs',[])
    if evidence is not None:
        if not isinstance(evidence,dict) or set(evidence)!={'source_ref','quote'}:
            raise Invalid('apoio de atribuição inválido')
        ref=evidence['source_ref'];quote=evidence['quote']
        if (not isinstance(ref,dict) or ref not in bases or type(ref.get('revision')) is not int
                or not isinstance(quote,str) or not quote):raise Invalid('apoio de atribuição exige origem própria')
        record=records.get(ref.get('record_id'))
        if not record or record.get('revision')!=ref['revision']:raise Conflict('origem da atribuição mudou')
        if record['record_type']!='source' or quote not in record['payload'].get('content',''):
            raise Invalid('trecho da atribuição não corresponde à fonte')
        result=validate_quote(subject,quote,records,speaker_for_source(record,owner),value,_person_aliases=entries)
        resolution=payload.get('attribution_resolution_ref')
        if result['status']=='unresolved' and resolution is not None:
            if resolution not in bases or type(resolution.get('revision')) is not int:
                raise Invalid('resolução de identidade exige fonte separada')
            answer=records.get(resolution.get('record_id'))
            if not answer or answer.get('revision')!=resolution['revision'] or answer['record_type']!='source':
                raise Conflict('fonte do esclarecimento mudou')
            resolved=mentions(answer['payload'].get('content',''),records,owner,_person_aliases=entries)
            if resolved!={subject}:raise AttributionError('esclarecimento não identifica unicamente o sujeito',ambiguous=True)
            return {'status':'resolved_by_separate_source'}
        return result
    # Compatibilidade dos pedidos antigos: só recusa contradição explícita nas
    # bases, sem preencher silenciosamente uma prova que o cliente não enviou.
    if isinstance(value,(str,int,float)) and not isinstance(value,bool) and str(value).strip():
        literal=normalized(value).strip();found=set()
        for ref in bases:
            record=records.get(ref.get('record_id'),{})
            if record.get('record_type')!='source':continue
            speaker=speaker_for_source(record,owner)
            for part in clauses(record['payload'].get('content','')):
                if _has_literal(literal,normalized(part)):found.update(primary_mentions(part,records,speaker,_person_aliases=entries))
        if found and subject not in found:raise AttributionError('valor literal vinculado a outra pessoa nas fontes')
    return {'status':'limited','reason':'pedido legado sem trecho de atribuição explícito'}


_STOP=set('a o as os um uma de da do das dos e ou que em no na nos nas ao aos com por para se sobre seu sua voce eu ele ela meu minha ficticio ficticia prefere preferencia estudar estudo esta estou sou tem tenho era foi ser e mora horario relatada relato acordo diz disse tambem mais como'.split())


def content_words(text,records,*,_person_aliases=None):
    text=normalized(text)
    entries = _person_alias_entries(records) if _person_aliases is None else _person_aliases
    for _, patterns in entries:
        for _, search_re, _ in patterns:
            text=search_re.sub(' ',text)
    tokens=_WORD_RE.findall(text)
    return {('engenharia' if t in ('engenheiro','engenheira','engenharia') else 'confiar' if t in ('confio','confia','confiava','confiam','confiar') else t)
            for t in tokens if t not in _STOP and len(t)>1}


def check_answer(answer,citations,records,owner=None):
    if not isinstance(answer,str) or not isinstance(citations,list):raise Invalid('resposta de atribuição inválida')
    entries=_person_alias_entries(records)
    active_persons={ident for ident, _ in entries}
    from nucleo import canon
    supports=[]
    for citation in citations:
        if not isinstance(citation,dict):raise Invalid('citação de atribuição inválida')
        record=records.get(citation.get('record_id'));quote=citation.get('quote')
        if (not record or type(citation.get('revision')) is not int or record['revision']!=citation['revision']
                or not isinstance(quote,str) or not quote):raise Conflict('citação da resposta mudou ou está ausente')
        payload=record.get('payload',{})
        if quote not in payload.get('content','') and quote not in canon(payload):raise Invalid('citação de atribuição não é literal')
        if record['record_type']=='assertion':
            subject=payload.get('subject_ref',{}).get('record_id')
            supports.append(({subject} if subject in active_persons else set(),content_words(quote,records,_person_aliases=entries),False,None))
        else:
            speaker=speaker_for_source(record,owner)
            for part in clauses(quote):
                norm_part=normalized(part);said=_reported(part,records,speaker,_person_aliases=entries)
                # Fala relatada sobre terceiro não sustenta, sozinha, afirmação direta sobre ninguém.
                owners=({'fala relatada'} if said and said[1] and said[1]!=said[0]
                        else primary_mentions(part,records,speaker,_person_aliases=entries))
                supports.append((owners,
                    content_words(part,records,_person_aliases=entries),
                    bool(_PRONOUN4_RE.search(norm_part))
                    or speaker is None and bool(_SHORT_FIRST_RE.match(norm_part)),
                    said))
    checked=0;findings=[]
    for part in clauses(answer):
        subjects=primary_mentions(part,records,owner,answer=True,_person_aliases=entries)
        if not subjects:continue
        words=content_words(part,records,_person_aliases=entries)
        if len(subjects)>1:
            # Repetir uma fala relatada é fiel quando falante, assunto e conteúdo são os da fonte.
            pair=_reported(part,records,owner,True,_person_aliases=entries)
            if pair and any(said==pair and words and words<=terms for _,terms,_,said in supports):checked+=1;continue
            findings.append('frase da resposta mistura sujeitos');continue
        subject=next(iter(subjects))
        own=max((len(words&terms) for owners,terms,_,_ in supports if owners=={subject}),default=0)
        other=max((len(words&terms) for owners,terms,_,_ in supports if owners and subject not in owners),default=0)
        if other>own and other>=1:findings.append('informação da resposta apoiada somente em trecho de outra pessoa')
        if not own and any(not owners and pronoun and words&terms for owners,terms,pronoun,_ in supports):
            findings.append('pronome da evidência não identifica o sujeito da resposta')
        checked+=1
    return {'status':'rejected' if findings else 'checked_for_known_mentions' if checked else 'not_applicable',
            'findings':findings,'checked_clauses':checked,
            'limits':['Não comprova semântica geral; nomes desconhecidos, paráfrases e correferência continuam sujeitos à revisão.']}
