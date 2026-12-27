from __future__ import annotations
import uuid,re
from contextlib import closing, contextmanager
from .core import *

FIELDS={'goal','date','inventory','equipment','bundle_progress','confirmed_entities','quality','profession','quantity','watered','acceleration','season','day','selected_regions','entity_id','product_id','completed','user_level','stage','elapsed_in_stage','plan_option','entity_inputs'}
INPUT_VALUE_WORDS={
    'quality':{'normal':['普通','无星'],'silver':['银星'],'gold':['金星'],'iridium':['铱星']},
    'profession':{'none':['无职业','没有职业','无加成','没选职业加成','没有选择职业加成','没选加成职业'],'artisan':['工匠'],'tiller':['农耕人','耕种者']},
    'season':{'Spring':['春季','春天'],'Summer':['夏季','夏天'],'Fall':['秋季','秋天'],'Winter':['冬季','冬天']},
    'acceleration':{'none':['无加速','没有加速','不加速']},
    'watered':{True:['每天浇水','每日浇水','一直浇水','每天都浇水','每日都浇水','天天浇水','每天都浇','每日都浇','全程浇水','每天浇','每日浇','正常浇水','按时浇水','照常浇水'],False:['未浇水','没有浇水','没浇水']}}

_NO_GROWTH_BOOST = re.compile(
    r'(?:没(?:有)?(?:使用|用)?|无|不(?:使用|用)?)(?:任何)?'
    r'(?:(?:生长|生長)?加速(?:效果|肥料)?|(?:生长|生長)加成)'
    r'|\b(?:without|no)\s+(?:any\s+)?(?:growth\s+boosts?|acceleration)\b',
    re.IGNORECASE)
_NO_PROFESSION = re.compile(
    r'(?:无|不带|没(?:有)?(?:选(?:择)?)?)(?:任何)?(?:职业(?:加成)?|加成职业|加成)'
    r'|\b(?:no|without)\s+(?:any\s+)?profession(?:\s+bonus(?:es)?)?\b',re.I)

def counted_chinese_integers(text, units):
    """Read explicit, exact Chinese integers below 1,000 with a field-appropriate unit."""
    digits='零一二三四五六七八九'
    digit='[一二三四五六七八九]'
    pattern=rf'(?<![零〇一二两三四五六七八九十百千万点负约近几半数到至])((?:(?:{digit}|两)百(?:零{digit}|{digit}十{digit}?)?|(?:{digit}?十{digit}?)|{digit}|两|零))\s*({units})'
    values=set()
    for found in re.finditer(pattern,text):
        tail=text[found.end():]
        prior=text[max(0,found.start()-5):found.start()]
        if re.search(r'(?:少于|多于|至少|至多|不到|没有|不足|或者|大概|介于|[-~～—])$',prior) or re.match(r'(?:左右|以上|以下|上下|多|半|到|至)',tail):
            continue
        numeral=found[1].replace('两','二')
        total=0
        if '百' in numeral:
            hundreds,numeral=numeral.split('百')
            total=digits.index(hundreds)*100
            numeral=numeral.removeprefix('零')
        if '十' in numeral:
            tens,numeral=numeral.split('十')
            total+=(digits.index(tens) if tens else 1)*10
        values.add(total+(digits.index(numeral) if numeral else 0))
    return values

def explicit_condition(pattern,quote,full):
    """Require the same affirmative statement in the excerpt and the original clause."""
    for clause in re.split(r'[,，。.;；!！\n]', full):
        if re.search(r'不确定|不清楚|是否|有没有|有无|是不是|并非|不是|不代表|如果|假如|\b(?:if|whether|unsure|not)\b', clause, re.I):
            continue
        if pattern is _NO_GROWTH_BOOST and re.search(r'[?？]',clause):continue
        for match in pattern.finditer(clause):
            if pattern is _NO_PROFESSION and re.match(r'\s*(吗|么|[?？])',clause[match.end():]):continue
            if match.group().casefold() in quote.casefold():
                return True
    return False

def check_extracted_values(fields,quote,full=None):
    """Lexical provenance guard; this is deliberately not a semantic approval."""
    for key,value in fields.items():
        if key in INPUT_VALUE_WORDS:
            terms=[str(value)]+INPUT_VALUE_WORDS[key].get(value,[])
            shorthand=False
            if key=='watered' and value is True:
                for clause in re.split(r'[,，。.;；!！\n]',full or quote):
                    # Excluding a boost or profession does not negate irrigation.
                    # Keep other negations and uncertainty within the same clause.
                    clause=_NO_GROWTH_BOOST.sub('',_NO_PROFESSION.sub('',clause))
                    if not any(term.casefold() in quote.casefold() and term.casefold() in clause.casefold() for term in terms):
                        continue
                    if not re.search(r'并非|不是|没有|不确定|不清楚|能否|是否|有没有|没法|不能|没能|无法|不浇|漏浇|不一定|[不没未](?:能|够)?(?:每天|天天|每日|正常|按时|照常)|[吗么][？?]?$|浇水?[?？]$',clause.strip()):
                        break
                else:
                    raise ValidationError('STATE_VALUE_NOT_IN_QUOTE:watered')
            if key in ('acceleration','profession') and value=='none' and 'none' not in quote.casefold():
                pattern=_NO_GROWTH_BOOST if key=='acceleration' else _NO_PROFESSION
                if not explicit_condition(pattern,quote,full or quote):
                    raise ValidationError('STATE_VALUE_NOT_IN_QUOTE:'+key)
                continue
            if key=='season' and value in ('Spring','Summer','Fall','Winter'):
                symbol={'Spring':'春','Summer':'夏','Fall':'秋','Winter':'冬'}[value]
                # A bounded calendar expression, not a lone seasonal character
                # inside a plant name or an unrelated word such as 春卷.
                dates=re.findall(re.escape(symbol)+r'(?:季)?\s*(?:第\s*)?([1-9]|1\d|2[0-8])'
                                 r'(?:\s*(?:日|天|号)(?!\d)|(?=$|[，,。！？；：\s]|早上|上午|中午|下午|傍晚|晚上|当天|(?:才|就|再)?(?:播种|下种|种(?!子|类))|收获))',quote)
                shorthand=any('day' not in fields or int(d)==fields['day'] for d in dates)
                if not shorthand:
                    # A season segment can establish the season, never a precise
                    # planting date. Numeric fields still require separate binding.
                    shorthand=bool(re.search(r'(?:^|[，,。！？；：\s]|在|于|从|到|年|的)'+re.escape(symbol)+r'(?:初|末)',quote))
            if not shorthand and not any(term.casefold() in quote.casefold() for term in terms):raise ValidationError('STATE_VALUE_NOT_IN_QUOTE:'+key)
        if key=='entity_inputs' and isinstance(value,dict):
            for scoped in value.values():
                if isinstance(scoped,dict):check_extracted_values(scoped,quote,full)

def defaults(state):
    for key,value in {'goal_spec':{},'previous_goal_spec':{},'goal_coverage':{},'user_turns':[],'current_turn_id':None,'invalidation_history':[],'visual_results':[]}.items():state.setdefault(key,value)
    return state

def extracted_numbers(value):
    if isinstance(value,bool):return []
    if isinstance(value,(int,float)):return [value]
    if isinstance(value,dict):return [n for v in value.values() for n in extracted_numbers(v)]
    if isinstance(value,list):return [n for v in value for n in extracted_numbers(v)]
    return []

def valid_source_excerpt(quote,text):
    """A literal excerpt may not start/end inside an ASCII/number token."""
    if not isinstance(quote,str) or not quote:return False
    token=lambda c:bool(c and re.fullmatch(r'[A-Za-z0-9_.:\-]',c))
    for match in re.finditer(re.escape(quote),text):
        start,end=match.span()
        if start and token(text[start-1]) and token(quote[0]):continue
        if end<len(text) and token(text[end]) and token(quote[-1]):continue
        return True
    return False

def registered_regions(task):
    """Validate image-store registration before using any user-region path."""
    from .online_vision import ImageStore
    regions=task.get('selected_regions',[])
    if not isinstance(regions,list):raise ValidationError('INVALID_REGISTERED_REGIONS')
    valid={}
    for row in regions:
        if not isinstance(row,dict) or not isinstance(row.get('region_id'),str) or not isinstance(row.get('image_id'),str):raise ValidationError('INVALID_REGISTERED_REGION')
        validate_bbox(row.get('bbox'))
        expected_id=ident('user_region',row['image_id'],row['bbox'],'v1')
        expected_path=DATA/'uploads'/task['task_id']/(expected_id.split(':')[1]+'.png')
        if row['region_id']!=expected_id or row.get('task_id')!=task['task_id'] or row.get('path')!=str(expected_path.relative_to(ROOT)):raise ValidationError('UNREGISTERED_REGION_PATH')
        ImageStore().get(row['image_id'],task['task_id'])
        if file_hash(expected_path)!=row.get('sha256'):raise ValidationError('REGISTERED_REGION_CHANGED')
        valid[row['region_id']]=row
    return valid

def clear_derived(state,reason):
    """One invalidation boundary for inputs, goals, regions, new turns and cancel."""
    state['revision']+=1
    state['stale_result_ids']=list(dict.fromkeys(state.get('stale_result_ids',[])+state.get('results',[])))
    state.update(results=[],visual_results=[],inventory_plan_copy={},goal_coverage={},status='READY')
    for key in ('answer','last_bundle_id','missing_inputs','messages_checkpoint'):state.pop(key,None)
    if state.get('goal_spec'):state['goal_spec']['task_revision']=state['revision']
    state['invalidation_history']=(state.get('invalidation_history',[])+[{'reason':reason,'revision':state['revision'],'at':now()}])[-50:]
    return state


def quantity_amendment(state, text, catalog):
    """Bind one explicit replacement to a single, previously quoted stock.

    Never distribute a count across grades, a reservation, a hypothetical,
    a user confirmation or multiple entities. Require agreement among all
    existing representations before changing any of them.
    """
    from .retrieval import identity_mentions
    from .task_contract import quoted_grade_stock
    previous=state.get('user_turns',[])
    goals=state.get('goal_spec',{}).get('goals',[])
    inputs=state['inputs']
    if (not previous or len(goals)!=1 or state.get('selected_regions') or
            state.get('inventory_plan_copy') or inputs.get('confirmed_entities')):
        return None
    goal=goals[0]
    if (goal.get('kind')!='calculation' or goal.get('inventory_scope')!='observed'
            or goal.get('source_turn_id')!=previous[-1]['turn_id']
            or not set(goal['rule_ids']).intersection({'sale_value','recipe_batches','processing_value'})):
        return None
    if (re.search(r'如果|假如|假设|可能|不确定|不对吗|是否|至少|大约|最多|另有|留|每(?:个|份|杯|瓶)|单价改|打算|准备|也许|至多|大概|或者|不改',text)
            or len(re.findall(r'\d+',text))!=1):
        return None
    change=re.search(r'(?:^|[，,。；;])\s*(?:我)?(?:数量|总数|库存)?(?:改成|改为|更正为|实际(?:是|只有)|其实(?:是|只有)|应为|只有|只剩下?)\s*([0-9]{1,7})\s*(?:个|颗|份|株|枚|件|粒|根|袋|瓶|杯|条|片|朵)',text)
    if not change:return None
    stock=inputs.get('inventory',{})
    scoped=inputs.get('entity_inputs',{})
    if not isinstance(stock,dict) or not isinstance(scoped,dict):return None
    subjects=set(scoped)|{'entity:'+key.replace(' ','_') for key in stock}
    subjects.update(x for x in (inputs.get('entity_id'),goal.get('entity_id'),goal.get('params',{}).get('entity_id')) if x)
    if len(subjects)!=1:return None
    target=subjects.pop()
    prior=previous[-1]
    if not isinstance(target,str) or target not in identity_mentions(prior['text'],catalog):return None
    if identity_mentions(text,catalog)-{target}:return None
    rest=re.split(r'[，,。；;？?]',text[change.end():],1)[0].strip()
    if rest and not any(rest.removeprefix('同样的').strip().casefold()==a.casefold() for a in catalog.get(target,())):
        return None
    if re.search(r'普通|无星|银星|金星|铱星|品质改|假定|或者|换成|加上|卖掉了',text):return None
    if re.match(r'\s*[?？]',text[change.end():]):return None
    values={}
    if 'quantity' in inputs:values['quantity']=inputs['quantity']
    row=scoped.get(target,{})
    if not isinstance(row,dict) or set(row)-{'quantity','quality'}:return None
    if 'quantity' in row:values['entity_inputs']=row['quantity']
    grades={q for q in (row.get('quality'),inputs.get('quality')) if isinstance(q,str)}
    if stock:
        item,parts=next(iter(stock.items()))
        if len(stock)!=1 or not isinstance(parts,dict) or len(parts)!=1:return None
        grade,amount=next(iter(parts.items()))
        if quoted_grade_stock(prior['text'],target,catalog)!=parts:return None
        values['inventory']=amount
        grades.add(grade)
    if not values or len(grades)>1 or any(type(v)!=int for v in values.values()) or len(set(values.values()))!=1:
        return None
    if not stock:
        # A number from some other part of the prior question is insufficient.
        known=quoted_grade_stock(prior['text'],target,catalog)
        if known=={} and goal.get('rule_ids')==['sale_value'] and len(re.findall(r'\d+',prior['text']))==1:
            # “物品名直接卖 N 个” expresses sale volume, not the full stock.
            volume=re.sub(r'(?<![不没未])(?:直接卖|直接出售|直售)(?=\s*\d+\s*(?:颗|个|份|瓶|杯|条|朵|片|件))','',prior['text'])
            known=quoted_grade_stock(volume,target,catalog)
        if not known or len(known)!=1 or next(iter(known.values()))!=next(iter(values.values())):return None
        if grades and set(known)!=grades:return None
    for field in values:
        source=state['input_sources'].get(field,{})
        if source.get('source')!='user_text_extracted' or source.get('turn_id')!=prior['turn_id']:
            return None
    count=int(change[1])
    patches={}
    if 'quantity' in values:patches['quantity']=count
    if 'entity_inputs' in values:patches['entity_inputs']={target:{**row,'quantity':count}}
    if stock:patches['inventory']={item:{grade:count}}
    return patches,dict(entity_id=target,previous_turn=prior['turn_id'],previous_quantity=next(iter(values.values())),
                        quantity=count,grade=next(iter(grades),None))


class TaskStore:
    def __init__(self,path=None):
        self.path=Path(path) if path else DATA/'runtime/tasks.sqlite3'
        with self._connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,revision INTEGER,state TEXT);
                CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,task_id TEXT,revision INTEGER,role TEXT,content TEXT);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,task_id TEXT,revision INTEGER,event TEXT);
                CREATE INDEX IF NOT EXISTS task_messages ON messages(task_id);
                CREATE INDEX IF NOT EXISTS task_events ON events(task_id);
            ''')

    @contextmanager
    def _connection(self):
        with closing(database(self.path)) as db, db:
            yield db

    @staticmethod
    def _read_task(db, task_id):
        row = db.execute('SELECT state FROM tasks WHERE id=?', (task_id,)).fetchone()
        if row is None:
            raise ValidationError('TASK_NOT_FOUND')
        return defaults(json.loads(row[0]))

    @staticmethod
    def _write_task(db, state):
        db.execute('UPDATE tasks SET revision=?,state=? WHERE id=?',
                   (state['revision'], canonical(state), state['task_id']))

    @staticmethod
    def _append_message(db, state, role, content):
        db.execute('INSERT INTO messages(task_id,revision,role,content) VALUES (?,?,?,?)',
                   (state['task_id'], state['revision'], role, canonical(content)))

    def create(self,snapshot_id,mode='candidate_diagnostic'):
        task={'task_id':str(uuid.uuid4()),'revision':0,'snapshot_id':snapshot_id,'execution_mode':mode,'inputs':{},'input_sources':{},
              'inventory_plan_copy':{},'uploaded_images':[],'selected_regions':[],'status':'READY','results':[],'stale_result_ids':[],'created_at':now()}
        defaults(task)
        with self._connection() as db:db.execute('INSERT INTO tasks VALUES (?,?,?)',(task['task_id'],0,canonical(task)))
        return task

    def get(self,task_id):
        with self._connection() as db:
            return self._read_task(db, task_id)

    def list(self):
        with self._connection() as db:return [defaults(json.loads(r[0])) for r in db.execute('SELECT state FROM tasks ORDER BY rowid DESC LIMIT 100')]

    def _mutate(self, task_id, expected_revision, change, *, message=None, advance_generation=False):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            state = self._read_task(db, task_id)
            if state['revision'] != expected_revision:
                raise ValidationError('STALE_TASK_REVISION')
            change(state)
            generation = state.get('generation')
            if advance_generation and generation and generation['revision'] == expected_revision:
                generation['revision'] = state['revision']
            self._write_task(db, state)
            if message is not None:
                self._append_message(db, state, *message)
        return state

    def queue_generation(self, task_id, message):
        state = self.get(task_id)
        generation_id = str(uuid.uuid4())

        def change(current):
            if current.get('generation'):
                raise ValidationError('TASK_BUSY')
            current['generation'] = {'id': generation_id, 'revision': current['revision'], 'message': message}

        self._mutate(task_id, state['revision'], change)
        return generation_id

    @staticmethod
    def _interrupt_generation(state, generation, error_code):
        state['status'] = 'ERROR'
        state['answer'] = {
            'status': 'ERROR',
            'answer_text': '本轮请求已中断，可以恢复问题后重新发送。',
            'error_code': error_code,
        }
        if generation:
            state['answer']['retry_message'] = generation['message']
        elif state['user_turns']:
            state['answer']['retry_message'] = state['user_turns'][-1]['text']

    def finish_generation(self, task_id, generation_id, *, error_code=None):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            state = self._read_task(db, task_id)
            generation = state.get('generation')
            if not generation or generation['id'] != generation_id:
                return
            state.pop('generation')
            if error_code and state['revision'] == generation['revision']:
                self._interrupt_generation(state, generation, error_code)
            self._write_task(db, state)

    def recover_interrupted_generations(self):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            records = db.execute("""
                SELECT state FROM tasks
                WHERE json_extract(state, '$.generation') IS NOT NULL
                   OR json_extract(state, '$.status') = 'RUNNING'
            """).fetchall()
            for (record,) in records:
                state = defaults(json.loads(record))
                generation = state.pop('generation', None)
                if not generation or generation['revision'] == state['revision']:
                    self._interrupt_generation(state, generation, 'WORKBENCH_RESTARTED')
                self._write_task(db, state)

    def begin_turn(self, task_id, message, *, identity_aliases=None, expected_revision=None,
                   generation_id=None, running=False):
        if not isinstance(message,str) or not message.strip():raise ValidationError('USER_MESSAGE_REQUIRED')
        if expected_revision is None:
            expected_revision = self.get(task_id)['revision']

        def change(state):
            generation = state.get('generation')
            if generation and generation['id'] != generation_id:
                raise ValidationError('TASK_BUSY')
            if generation_id and (not generation or generation['revision'] != state['revision']):
                raise ValidationError('STALE_TASK_REVISION')
            old=state.get('goal_spec',{})
            amendment=quantity_amendment(state,message,identity_aliases) if identity_aliases else None
            clear_derived(state,'user_turn')
            state['previous_goal_spec']=old;state['goal_spec']={}
            turn={'turn_id':'turn:'+str(uuid.uuid4()),'text':message,'at':now()}
            state['user_turns'].append(turn);state['current_turn_id']=turn['turn_id']
            if running:
                state['status'] = 'RUNNING'
            if amendment:
                patches,proof=amendment
                for key,value in patches.items():
                    state['inputs'][key]=value
                    state['input_sources'][key]=dict(source='user_text_extracted',quote=message,at=turn['at'],
                        turn_id=turn['turn_id'],human_confirmation=False,amendment=proof)
        return self._mutate(task_id, expected_revision, change, message=('user', message), advance_generation=True)
    def set_goals(self,task_id,expected_revision,spec,source_turn_id=None):
        from .task_contract import normalize_goals
        def change(state):
            if source_turn_id and source_turn_id!=state.get('current_turn_id'):raise ValidationError('STALE_SOURCE_TURN')
            normalized=normalize_goals(spec,state)
            clear_derived(state,'goals_changed');normalized['task_revision']=state['revision'];state['goal_spec']=normalized
        return self._mutate(task_id, expected_revision, change, advance_generation=True)
    def invalidate(self,task_id,expected_revision,reason,**runtime_fields):
        if set(runtime_fields)-{'selected_regions','uploaded_images'}:raise ValidationError('INVALID_INVALIDATION_FIELD')
        def change(state):
            if 'selected_regions' in runtime_fields:registered_regions({**state,'selected_regions':runtime_fields['selected_regions']})
            clear_derived(state,reason);state.update(runtime_fields)
        return self._mutate(task_id,expected_revision,change)
    def cancel(self,task_id,expected_revision):
        def change(state):
            clear_derived(state,'cancelled');state['status']='CANCELLED'
        return self._mutate(task_id,expected_revision,change)
    def update(self,task_id,expected_revision,fields,*,source='user_ui',quote=''):
        if set(fields)-FIELDS:raise ValidationError('UNKNOWN_STATE_FIELDS')
        if 'selected_regions' in fields:raise ValidationError('REGIONS_REQUIRE_REGISTERED_IMAGE_API')
        if 'confirmed_entities' in fields and source not in ('user_ui','user_confirmation'):raise ValidationError('HUMAN_CONFIRMATION_REQUIRED')
        if source=='user_text_extracted':
            current=self.get(task_id);turns={r['turn_id']:r['text'] for r in current.get('user_turns',[])}
            full=turns.get(current.get('current_turn_id'),quote)
            if not valid_source_excerpt(quote,full):raise ValidationError('STATE_QUOTE_SPLITS_SOURCE_TOKEN')
            fields=dict(fields)
            value=fields.get('acceleration')
            if isinstance(value,str) and _NO_GROWTH_BOOST.fullmatch(value.strip()):
                fields['acceleration']='none'
            check_extracted_values(fields,quote,full)
        def change(state):
            if 'confirmed_entities' in fields:
                confirmed=fields['confirmed_entities'];regions=registered_regions(state)
                if not isinstance(confirmed,dict):raise ValidationError('INVALID_CONFIRMED_ENTITIES')
                for rid,row in confirmed.items():
                    if not isinstance(rid,str) or rid not in regions or not isinstance(row,dict):raise ValidationError('CONFIRMATION_REGION_REQUIRED')
                    if not isinstance(row.get('entity_id'),str) or not row['entity_id'].startswith('entity:'):raise ValidationError('INVALID_CONFIRMED_ENTITY')
                    if row.get('quantity') is not None and (type(row['quantity'])!=int or row['quantity']<0):raise ValidationError('INVALID_CONFIRMED_QUANTITY')
                    if row.get('quality') is not None and row['quality'] not in ('normal','silver','gold','iridium'):raise ValidationError('INVALID_CONFIRMED_QUALITY')
            clear_derived(state,'inputs_changed')
            for key,value in fields.items():
                origin=state['input_sources'].get(key,{})
                if (source=='user_text_extracted' and origin.get('amendment')
                        and origin.get('turn_id')==state.get('current_turn_id') and state['inputs'].get(key)==value):
                    continue
                if key in ('quantity','day','user_level','stage','elapsed_in_stage','plan_option') and (type(value)!=int or value<0):raise ValidationError('INVALID_STATE_NUMBER')
                if source=='user_text_extracted':
                    # Arabic literals retain their existing binding. A Chinese count
                    # additionally requires a unit of the right kind inside the excerpt.
                    supplied={float(n) for n in re.findall(r'(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![A-Za-z0-9_.])',full)}
                    operands=[(key,value)]
                    if key=='entity_inputs' and isinstance(value,dict):
                        operands=[(k,v) for scoped in value.values() if isinstance(scoped,dict) for k,v in scoped.items()]
                    for field,operand in operands:
                        licensed=set(supplied)
                        if field=='equipment' and isinstance(operand,dict):
                            aliases=read(ROOT/'configs/aliases.json')
                            for name,count in operand.items():
                                canonical_name=name.removeprefix('entity:').replace(' ','_')
                                names=[name,canonical_name.replace('_',' '),*aliases.get(canonical_name,[])]
                                unit=r'(?:个|台|套|只)?\s*(?:'+'|'.join(re.escape(n) for n in names)+')'
                                if any(n not in supplied|counted_chinese_integers(quote,unit) for n in extracted_numbers(count)):
                                    raise ValidationError('STATE_NUMBER_NOT_IN_QUOTE')
                            continue
                        if field in ('quantity','inventory'):
                            licensed.update(counted_chinese_integers(quote,'个|颗|份|株|枚|件|粒|根|袋|瓶|桶|杯|条|片|朵'))
                        elif field=='day':
                            licensed.update(counted_chinese_integers(quote,'日|号'))
                        if any(float(n) not in licensed for n in extracted_numbers(operand)):
                            raise ValidationError('STATE_NUMBER_NOT_IN_QUOTE')
                state['inputs'][key]=value;state['input_sources'][key]={'source':source,'quote':quote,'at':now(),'turn_id':state.get('current_turn_id'),'human_confirmation':source in ('user_ui','user_confirmation')}
                if key=='selected_regions':state['selected_regions']=value
        return self._mutate(task_id, expected_revision, change, advance_generation=source == 'user_text_extracted')

    def complete_turn(self, task_id, revision, answer, goal_coverage):
        def change(state):
            if state['status'] == 'CANCELLED':
                raise ValidationError('TASK_CANCELLED')
            state.update(answer=answer, status=answer.get('status', 'PARTIAL_ANSWER'),
                         goal_coverage=goal_coverage)
            state.pop('generation', None)

        visible_answer = {key: value for key, value in answer.items()
                          if key not in ('tool_events', 'calculation_traces')}
        return self._mutate(task_id, revision, change, message=('assistant', visible_answer))

    def save_runtime(self,task_id,revision,**fields):
        allowed={'status','results','visual_results','uploaded_images','selected_regions','inventory_plan_copy','missing_inputs','answer','last_bundle_id','messages_checkpoint','goal_coverage'}
        if set(fields)-allowed:raise ValidationError('INVALID_RUNTIME_FIELD')
        def change(state):
            if state.get('status')=='CANCELLED' and (fields.get('status','CANCELLED')!='CANCELLED' or any(k in fields for k in ('results','visual_results','inventory_plan_copy','last_bundle_id'))):raise ValidationError('TASK_CANCELLED')
            state.update(fields)

        return self._mutate(task_id, revision, change)

    def message(self,task_id,role,content):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self._append_message(db, self._read_task(db, task_id), role, content)

    @staticmethod
    def _messages(db, task_id):
        return [{'role': row[0], 'content': json.loads(row[1])}
                for row in db.execute('SELECT role,content FROM messages WHERE task_id=? ORDER BY id', (task_id,))]

    def messages(self,task_id):
        with self._connection() as db:
            return self._messages(db, task_id)

    def event(self, task_id, value, *, revision=None):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            current_revision = self._read_task(db, task_id)['revision']
            revision = value.get('task_revision', current_revision) if revision is None else revision
            if type(revision) is not int or not 0 <= revision <= current_revision:
                raise ValidationError('STALE_TASK_REVISION')
            db.execute('INSERT INTO events(task_id,revision,event) VALUES (?,?,?)',
                       (task_id, revision, canonical(value)))

    @staticmethod
    def _events(db, task_id):
        return [json.loads(row[0])
                for row in db.execute('SELECT event FROM events WHERE task_id=? ORDER BY id', (task_id,))]

    def events(self,task_id):
        with self._connection() as db:
            return self._events(db, task_id)

    def history(self, task_id):
        with self._connection() as db:
            db.execute('BEGIN')
            return {'task': self._read_task(db, task_id), 'messages': self._messages(db, task_id),
                    'events': self._events(db, task_id)}
