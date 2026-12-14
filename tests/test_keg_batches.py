from types import SimpleNamespace

import pytest

from stardew_agent.calculations import execute
from stardew_agent.core import ValidationError
from stardew_agent.parsing import linked_quantity, sale_column
from stardew_agent.rules import recipe_stock
from stardew_agent.task_contract import bind_plan, quoted_grade_stock


def sample(stock):
    raw,product,machine='entity:Grain','entity:Drink','entity:Mill'
    def fact(key,sub,pred,value,unit,**conditions):
        return dict(id=key,subject=sub,predicate=pred,value=value,unit=unit,conditions=conditions,
                    evidence_ids=['source'],review_status='candidate')
    batch=dict(input_id=raw,product_id=product,equipment_id=machine,input_count=3,output_count=2)
    records=[fact('batch','entity:recipe','batch_recipe',batch,'batch'),
             fact('price',product,'fresh_sale_price',7,'g',profession='none'),
             fact('machine',product,'equipment',machine,'entity'),
             fact('ingredient',product,'processing_input',{'input':'Grain','quantity':3},'per_machine_cycle',equipment=machine),
             fact('policy',product,'batch_quality',{'mode':'same_quality','qualities':['normal','gold']},'stack_policy',equipment=machine)]
    for q,price in [('normal',2),('gold',5)]:
        records.append(fact(q,raw,'sell_'+q,price,'g',quality=q,profession='none'))
    rels=[dict(id='edge',subject=raw,predicate='CAN_PROCESS',object=product,method='explicit_machine_recipe',
              recipe_fact_id='batch',conditions={'equipment':machine},evidence_ids=['source']),
          dict(id='producer',subject=product,predicate='PRODUCED_BY',object=machine,conditions={},evidence_ids=['source'])]
    body={'facts':records,'relations':rels,'entities':[],'bundle_id':'test','snapshot_id':'test','task_id':'test','task_revision':1}
    return body,{'entity_id':raw,'product_id':product,'profession':'none','inventory':{'Grain':stock}}


def run(body,params):
    return execute('recipe_batches',SimpleNamespace(data=lambda:body),params)


def test_literal_item_and_quality_columns():
    assert linked_quantity('Bean (5)',['Bean'])==('Bean',5)
    assert linked_quantity('Bottles (2)',['Bottles'],default_one=True)==('Bottles',2)
    for value in ('Any Bean (5)','Bean (0)','Bean (2) or Pea (3)','Bean'):
        assert linked_quantity(value,['Bean']) is None
    assert sale_column('data-sort-value="150"> 150g')==[150]
    assert sale_column('15g 18g 22g 30g')==[15,18,22,30]
    assert sale_column('15g 30g')==sale_column('2 × 15g')==[]


@pytest.mark.parametrize(('stock','outputs','left','total'),[
    ({'gold':2,'normal':2},0,{'gold':2,'normal':2},14),
    ({'normal':7,'gold':3},6,{'normal':1,'gold':0},44),
    ({'normal':0},0,{'normal':0},0)])
def test_batches_and_multiple_outputs(stock,outputs,left,total):
    body,params=sample(stock)
    result=run(body,params)
    assert result['outputs']['output_count']==outputs
    assert result['outputs']['leftover_by_quality']==left
    assert result['outputs']['products_and_remainder_g']==total
    assert params['inventory']['Grain']==stock
    assert {'batch','ingredient','price','machine','policy'}<=set(result['used_fact_ids'])


@pytest.mark.parametrize('missing',['batch','price','machine','ingredient','policy','edge','producer','gold'])
def test_missing_signed_operand_refuses(missing):
    body,params=sample({'gold':6})
    for group in ('facts','relations'):
        body[group]=[r for r in body[group] if r['id']!=missing]
    assert run(body,params)['status']=='INCOMPLETE_EVIDENCE'


def test_no_implicit_quality_or_equipment_substitution():
    body,params=sample({'normal':3})
    body['facts'][0]['value']['equipment_id']='entity:Other_machine'
    with pytest.raises(ValidationError,match='OPERANDS_DISAGREE'):run(body,params)
    body,params=sample({'gold':3})
    next(f for f in body['facts'] if f['id']=='policy')['value']['qualities']=['normal']
    assert run(body,params)['status']=='UNSUPPORTED_CONDITIONS'


@pytest.mark.parametrize('bad',[{'silver':True},{'gold':-2},{'shiny':10},[],{}])
def test_invalid_inventory(bad):
    _,params=sample(bad)
    with pytest.raises(ValidationError):recipe_stock(params)


def test_remaining_stacks_are_bound_to_the_actual_plan():
    _,params=sample({'normal':2,'gold':1})
    task={'revision':1,'snapshot_id':'s','inventory_plan_copy':{'source':{},'plan_id':'p','task_revision':1,'snapshot_id':'s',
           'options':[{'remaining':{'Grain':{'gold':1,'normal':2}}}]}}
    goals=[{'inventory_scope':'remaining'}]
    assert bind_plan(task,'recipe_batches',params,goals,'p')['status']=='BOUND'
    params['inventory']['Grain']={'gold':2,'normal':1}
    assert bind_plan(task,'recipe_batches',params,goals,'p')['status']=='INVENTORY_PLAN_CONFLICT'


def test_quote_preserves_item_quantity_and_grade_together():
    items={'entity:Bean':['豆子','bean'],'entity:Berry':['浆果']}
    assert quoted_grade_stock('3颗银星豆子和两颗金星豆子，还有7个普通浆果','entity:Bean',items)=={'silver':3,'gold':2}
    assert quoted_grade_stock('4 silver beans and 2 gold beans','entity:Bean',items)=={'silver':4,'gold':2}
    assert not quoted_grade_stock('约3颗银星豆子','entity:Bean',items)
