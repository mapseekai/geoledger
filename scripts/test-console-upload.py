#!/usr/bin/env python3
"""Exercise the separate Next.js console against a disposable GeoLedger service."""
import re
import argparse
import json
from pathlib import Path
import uuid
from browser_test_support import console_dialog
from playwright.sync_api import sync_playwright, expect

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:3000')
parser.add_argument('--api-key-file', required=True)
parser.add_argument('--chromium')
parser.add_argument('--feature-bytes',type=int,default=128*1024)
parser.add_argument('--screenshots', default='artifacts')
args = parser.parse_args()
token = Path(args.api_key_file).read_text().strip()
shots = Path(args.screenshots)
shots.mkdir(parents=True, exist_ok=True)
origin = args.url.rstrip('/')
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, executable_path=args.chromium,
                                chromium_sandbox=True, args=['--disable-dev-shm-usage'])
    context = browser.new_context(viewport={'width':1440,'height':960})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    def command(body):
        response = page.evaluate('''async body => {const r=await fetch('/api/console',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});return {status:r.status,data:await r.text()};}''', body)
        assert response['status'] == 200, (body['action'], response)
        return json.loads(response['data'])
    page.goto(origin+'/projects')
    page.wait_for_url('**/login')
    page.screenshot(path=str(shots/'next-login.png'), full_page=True)
    page.get_by_role('tab', name='API Key 登录', exact=True).click()
    page.get_by_label('API Key',exact=True).fill('invalid-test-token')
    page.get_by_role('button',name='进入控制台').click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_be_visible()
    page.get_by_label('API Key',exact=True).fill(token)
    page.get_by_role('button',name='进入控制台').click()
    page.wait_for_url('**/projects')
    cookies=context.cookies()
    auth=next(c for c in cookies if c['name']=='gl_session')
    assert auth['httpOnly'] and auth['sameSite']=='Strict' and token not in auth['value']
    assert not page.evaluate('document.cookie.includes("gl_session")')
    assert token not in page.content()
    for headers in [{}, {'Origin':'https://attacker.example'}]:
        response=context.request.post(origin+'/api/console',data={'action':'createProject','name':'blocked'},headers=headers)
        assert response.status==403
    page.wait_for_load_state('networkidle')
    name='浏览器验证 '+uuid.uuid4().hex[:8]
    page.get_by_role('button',name='创建项目',exact=True).click()
    page.get_by_label('名称',exact=True).fill(name)
    page.get_by_role('button',name='创建',exact=True).click()
    page.get_by_role('link',name=name,exact=True).click()
    page.wait_for_url('**/datasets?project=*')
    project=page.url.split('project=')[1]
    page.get_by_role('button',name='创建数据集',exact=True).click()
    page.get_by_label('名称',exact=True).fill('道路')
    expect(page.get_by_role('radio',name='创建模式',exact=True)).to_have_attribute('aria-checked','true')
    page.get_by_role('combobox',name='几何类型',exact=True).click()
    page.get_by_role('option',name='线（LineString / MultiLineString）',exact=True).click()
    page.get_by_role('combobox',name='坐标维度',exact=True).click()
    page.get_by_role('option',name='三维（XYZ）',exact=True).click()
    page.get_by_role('radio',name='上传模式',exact=True).click()
    expect(page.get_by_role('combobox',name='几何类型',exact=True)).to_have_count(0)
    expect(page.get_by_role('combobox',name='坐标维度',exact=True)).to_have_count(0)
    page.get_by_role('radio',name='创建模式',exact=True).click()
    expect(page.get_by_role('combobox',name='坐标维度',exact=True)).to_contain_text('三维')
    page.get_by_role('radio',name='上传模式',exact=True).click()
    upload=page.get_by_label('GeoJSON 文件',exact=True)
    page.screenshot(path=str(shots/'dataset-upload-mode.png'),full_page=True)
    upload.set_input_files({'name':'null.geojson','mimeType':'application/geo+json','buffer':json.dumps({'type':'Feature','properties':{},'geometry':None}).encode()})
    page.get_by_role('button',name='创建',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_contain_text('至少包含一个有坐标要素')
    assert command({'action':'datasets','project':project})==[]
    upload.set_input_files({'name':'invalid.geojson','mimeType':'application/geo+json','buffer':b'{bad'})
    page.get_by_role('button',name='创建',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_contain_text('有效的 JSON')
    features=[{'type':'Feature','id':f'upload-{i:04d}','properties':{'name':f'Imported {i}','padding':'a'*9000},'geometry':{'type':'Point','coordinates':[104+i/1000,35]}} for i in range(130)]
    features[0]['id']=18446744073709551615
    features[0]['properties']['exact']=18446744073709551615
    features[0]['properties']['padding']='a'*args.feature_bytes
    features[1].pop('id')
    features[1]['properties']=None
    features[2]['bbox']=[104,35,105,36]
    raw=json.dumps({'type':'FeatureCollection','features':features}).encode()
    assert len(raw)>1024*1024
    upload.set_input_files({'name':'large.geojson','mimeType':'application/geo+json','buffer':raw})
    saves=[]
    failed=[False]
    committed=[False]
    def intercept(route):
        body=route.request.post_data_json
        if body.get('action')=='save':
            saves.append(body)
            if len(saves)==2:
                failed[0]=True
                route.abort()
                return
            if len(saves)==4:
                response=route.fetch()
                assert response.status==200,response.text()
                committed[0]=True
                route.abort()
                return
        route.continue_()
    page.route('**/api/console',intercept)
    page.get_by_role('button',name='创建',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_be_visible(timeout=30000)
    expect(page.get_by_role('status')).to_contain_text('已导入 '+str(len(saves[0]['edits'])))
    page.get_by_role('button',name='继续导入',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_be_visible(timeout=30000)
    assert committed[0]
    page.get_by_role('button',name='继续导入',exact=True).click()
    expect(console_dialog(page)).to_have_count(0,timeout=60000)
    assert failed[0]
    assert saves[3]['edits'] != saves[4]['edits'], 'committed batch must not be saved twice'
    assert saves[1]['edits']==saves[2]['edits']
    assert saves[1]['version']==saves[2]['version']
    imported=command({'action':'datasets','project':project})[0]
    assert imported['geometryType']=='point' and imported['coordinateDimension']==2, imported
    dataset=imported['id']
    workspace=command({'action':'workspaces','project':project})[0]['id']
    rows=[]
    after=None
    while True:
        body={'action':'features','project':project,'dataset':dataset,'workspace':workspace,'limit':100}
        if after: body['after']=after
        data=command(body)
        rows.extend(data['features'])
        after=data.get('nextAfter')
        if not after: break
    assert len(rows)==130,len(rows)
    exact=next(row for row in rows if row['id']=='18446744073709551615')
    assert exact['type']=='Feature'
    assert exact['properties']['exact']==18446744073709551615
    assert len(exact['properties']['padding'])==args.feature_bytes
    assert command({'action':'info'})['maxFeatureBytes']==0
    current=command({'action':'workspace','project':project,'workspace':workspace})
    command({'action':'publish','project':project,'workspace':workspace,'version':current['version'],'requestId':str(uuid.uuid4()),'message':'large GeoJSON browser validation'})
    published=command({'action':'features','project':project,'dataset':dataset,'featureId':'18446744073709551615'})
    assert len(published['features'][0]['properties']['padding'])==args.feature_bytes
    page.get_by_role('button',name='添加要素',exact=True).click()
    expect(page.get_by_label('GeoJSON 文件',exact=True)).to_have_count(0)
    page.get_by_role('button',name='取消',exact=True).click()
    page.get_by_role('button',name='返回数据集',exact=True).click()
    page.set_viewport_size({'width':390,'height':844})
    page.get_by_role('button',name='创建数据集',exact=True).click()
    page.get_by_role('radio',name='上传模式',exact=True).click()
    expect(page.get_by_label('GeoJSON 文件',exact=True)).to_be_visible()
    page.screenshot(path=str(shots/'geojson-upload-mobile.png'),full_page=True)
    page.get_by_label('名称',exact=True).fill('并发导入校验')
    page.get_by_label('GeoJSON 文件',exact=True).set_input_files({'name':'conflict.geojson','mimeType':'application/geo+json','buffer':raw})
    page.unroute('**/api/console',intercept)
    conflicting=[]
    def concurrent(route):
        body=route.request.post_data_json
        if body.get('action')=='save':
            conflicting.append(body)
            if len(conflicting)==1:
                saved=route.fetch()
                assert saved.status==200,saved.text()
                edit=dict(body['edits'][0])
                feature=json.loads(edit['feature'])
                feature['properties']['concurrent']='preserve me'
                edit['feature']=json.dumps(feature)
                changed={**body,'version':saved.json()['version'],'edits':[edit]}
                response=context.request.post(origin+'/api/console',data=changed,headers={'Origin':origin})
                assert response.status==200,response.text()
                route.abort()
                return
        route.continue_()
    page.route('**/api/console',concurrent)
    page.get_by_role('button',name='创建',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_be_visible(timeout=30000)
    page.get_by_role('button',name='继续导入',exact=True).click()
    expect(page.get_by_role('alert').filter(has_text=re.compile(r'\S'))).to_contain_text('其他修改')
    assert len(conflicting)==1,'recovery must not overwrite concurrent edits'
    attempted=conflicting[0]
    retained=command({'action':'features','project':project,'dataset':attempted['edits'][0]['dataset'],'workspace':attempted['workspace'],'featureId':attempted['edits'][0]['featureId']})
    assert retained['features'][0]['properties']['concurrent']=='preserve me'
    assert not errors,errors
    browser.close()
    print('GeoJSON upload: invalid input, >1 MiB, 130 features, pre-commit retry, lost committed response recovery, concurrent-edit protection, exact IDs/properties and mobile passed')
