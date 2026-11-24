import base64,io
import pytest
from PIL import Image
from stardew_agent.server import Workbench
from stardew_agent.state import TaskStore
from stardew_agent.core import ValidationError

def test_roi_and_cancel_invalidate_complete_answer(tmp_path):
    app=Workbench();app.tasks=TaskStore(tmp_path/'api-state.sqlite3')
    task=app.post('/api/task',{});tid=task['task_id']
    app.tasks.save_runtime(tid,0,answer={'answer_text':'stale'},last_bundle_id='stale',results=['calculation:stale'],missing_inputs=['day'])
    stream=io.BytesIO();Image.new('RGB',(20,20),'lime').save(stream,format='PNG')
    upload=app.post('/api/upload',{'task_id':tid,'data':base64.b64encode(stream.getvalue()).decode()})
    app.post('/api/region',{'task_id':tid,'revision':0,'image_id':upload['image_id'],'bbox':[.1,.1,.9,.9]})
    current=app.tasks.get(tid)
    assert current['revision']==1 and not current['results']
    assert not set(('answer','last_bundle_id','missing_inputs'))&set(current)
    assert 'calculation:stale' in current['stale_result_ids']
    with pytest.raises(ValidationError,match='STALE_TASK_REVISION'):
        app.post('/api/cancel',{'task_id':tid,'revision':0})
    result=app.post('/api/cancel',{'task_id':tid,'revision':1})
    assert result['status']=='CANCELLED' and result['revision']==2

def test_task_knowledge_lookup_does_not_read_latest_candidate(tmp_path,monkeypatch):
    app=Workbench();app.tasks=TaskStore(tmp_path/'bound.sqlite3')
    task=app.post('/api/task',{});sid=task['snapshot_id'];tid=task['task_id']
    def forbidden():raise AssertionError('historical task read latest candidate')
    monkeypatch.setattr(app,'snapshot',forbidden)
    graph=app.get('/api/graph',{'task_id':tid,'id':'entity:Kale'})
    assert graph['snapshot_id']==sid
    record=app.get('/api/record',{'task_id':tid,'id':'entity:Kale'})
    assert record['snapshot_id']==sid
    availability=app.get('/api/capabilities',{'task_id':tid})
    assert availability['snapshot_id']==sid and availability['task_revision']==0
    assert availability['status']!='AVAILABLE'

def test_visual_scope_persists_from_region_selection_to_agent(tmp_path,monkeypatch):
    from stardew_agent.agent import Agent
    from stardew_agent.online_vision import VisualMatcher
    app=Workbench()
    app.tasks=TaskStore(tmp_path/'scope.sqlite3')
    task=app.post('/api/task',{})
    tid=task['task_id']
    image=io.BytesIO()
    Image.new('RGB',(30,30),'green').save(image,format='PNG')
    upload=app.post('/api/upload',{'task_id':tid,'data':base64.b64encode(image.getvalue()).decode()})
    request={'task_id':tid,'revision':0,'image_id':upload['image_id'],'bbox':[0,0,1,1]}
    with pytest.raises(ValidationError,match='UNKNOWN_VISION_KIND'):
        app.post('/api/region',{**request,'kind':'scene'})
    assert app.tasks.get(tid)['revision']==0
    modes=[]
    def match(self,path,kind):
        modes.append(kind)
        return {'status':'UNKNOWN','candidates':[]}
    monkeypatch.setattr(VisualMatcher,'match',match)
    first=app.post('/api/region',{**request,'kind':'stage'})
    agent=Agent(app.tasks,object())
    sid=app.task_snapshot(task)
    rid=first['region']['region_id']
    receipt=agent.dispatch('resolve_visual',{'region_id':rid,'kind':'item'},tid,sid,'看看这株')
    assert receipt['kind']=='stage' and modes==['stage','stage']
    # Re-selecting the same box also works for a legacy client omitting kind.
    app.post('/api/region',{**request,'revision':1,'replace_region_id':rid})
    second=agent.dispatch('resolve_visual',{'region_id':rid,'kind':'stage'},tid,sid,'看看生长阶段')
    assert second['kind']=='stage' and modes[-2:]==['item','stage']
