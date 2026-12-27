#!/usr/bin/env python3
"""Exercise the separate Next.js console against a disposable GeoLedger service."""
import argparse
import json
import re
from pathlib import Path
import uuid
from playwright.sync_api import sync_playwright, expect
from browser_test_support import add_browser_arguments, launch_browser

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:3000')
parser.add_argument('--api-key-file', required=True)
add_browser_arguments(parser)
parser.add_argument('--screenshots', default='artifacts')
args = parser.parse_args()
api_key = Path(args.api_key_file).read_text().strip()
password = Path(args.api_key_file + ".password").read_text().strip()
member_id = Path(args.api_key_file + ".member-id").read_text().strip()
shots = Path(args.screenshots)
shots.mkdir(parents=True, exist_ok=True)
origin = args.url.rstrip('/')
with sync_playwright() as p:
    browser = launch_browser(p, args)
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
    page.get_by_label('API Key',exact=True).fill(api_key)
    page.get_by_role('button',name='进入控制台').click()
    page.wait_for_url('**/projects')
    page.wait_for_load_state('networkidle')
    cookies=context.cookies()
    auth=next(c for c in cookies if c['name']=='gl_session')
    assert auth['httpOnly'] and auth['sameSite']=='Strict' and api_key not in auth['value']
    assert not page.evaluate('document.cookie.includes("gl_session")')
    assert api_key not in page.content()
    for headers in [{}, {'Origin':'https://attacker.example'}]:
        response=context.request.post(origin+'/api/console',data={'action':'createProject','name':'blocked'},headers=headers)
        assert response.status==403
    name='浏览器验证 '+uuid.uuid4().hex[:8]
    page.get_by_role('button',name='创建项目',exact=True).click()
    page.get_by_label('名称',exact=True).fill(name)
    page.get_by_role('button',name='创建',exact=True).click()
    page.get_by_role('link',name=name,exact=True).click()
    page.wait_for_url('**/datasets?project=*')
    project=page.url.split('project=')[1]
    page.get_by_role('button',name='创建数据集',exact=True).click()
    page.get_by_label('名称',exact=True).fill('道路')
    page.get_by_role('button',name='创建',exact=True).click()
    page.get_by_role('button',name='道路',exact=True).click()
    page.get_by_role('button',name='新建工作区',exact=True).click()
    page.get_by_role('button',name='添加要素',exact=True).click()
    page.get_by_label('要素标识',exact=True).fill('road-1')
    feature='{"type":"Feature","properties":{"exact":18446744073709551615,"geojson":"keep","detail_json":"keep"},"geometry":{"type":"Point","coordinates":[104,35]}}'
    page.get_by_label('GeoJSON',exact=True).fill(feature)
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    # The saved feature is selected in the list and the inspector.
    expect(page.locator('.feature-row.is-selected',has_text='road-1')).to_be_visible()
    source=page.get_by_role('combobox',name='数据来源',exact=True)
    expect(source).to_contain_text('v1')
    source.click()
    expect(page.get_by_role('option').nth(1)).to_contain_text('v1')
    page.keyboard.press('Escape')
    page.get_by_role('button',name='编辑',exact=True).click()
    assert '18446744073709551615' in page.get_by_label('GeoJSON',exact=True).input_value()
    page.get_by_role('button',name='取消',exact=True).click()
    expect(page.locator('.map-canvas canvas')).to_be_visible(timeout=30000)
    expect(page.locator('.map-progress')).to_have_count(0,timeout=30000)
    inspector=page.get_by_role('complementary',name='要素信息')
    expect(inspector).to_contain_text('18446744073709551615')
    inspector.get_by_text('GeoJSON',exact=True).click()
    assert '18446744073709551615' in inspector.locator('pre').inner_text()
    page.get_by_role('button',name='放大',exact=True).click()
    page.get_by_role('button',name='属性表',exact=True).click()
    expect(page.get_by_role('region',name='属性表').get_by_role('cell',name='road-1',exact=True)).to_be_visible()
    page.screenshot(path=str(shots/'next-geojson-map.png'),full_page=True)
    # Reopening exercises map cleanup and worker recreation.
    page.get_by_role('button',name='返回数据集',exact=True).click()
    page.get_by_role('button',name='道路',exact=True).click()
    source=page.get_by_role('combobox',name='数据来源',exact=True)
    source.click()
    page.get_by_role('option').nth(1).click()
    expect(page.locator('.map-canvas canvas')).to_be_visible(timeout=30000)
    page.locator('.feature-row',has_text='road-1').click()
    # Homogeneous collections obey the point dataset family.
    collection=json.loads(feature)
    collection['geometry']={'type':'GeometryCollection','geometries':[
        {'type':'MultiPoint','coordinates':[[104,35],[104.01,35.01]]},
        {'type':'Point','coordinates':[103.99,34.99]}]}
    page.get_by_role('button',name='编辑',exact=True).click()
    page.get_by_label('GeoJSON',exact=True).fill(json.dumps(collection))
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    expect(inspector).to_contain_text('GeometryCollection')
    expect(source).to_contain_text('v2')
    page.get_by_role('button',name='缩放至要素',exact=True).click()
    page.screenshot(path=str(shots/'next-geojson-collection.png'),full_page=True)
    page.set_viewport_size({'width':390,'height':844})
    expect(page.locator('.map-canvas canvas')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve))))')
    page.screenshot(path=str(shots/'next-geojson-mobile.png'),full_page=True)
    page.set_viewport_size({'width':1440,'height':960})
    page.locator('.feature-row',has_text='road-1').click()
    page.get_by_role('button',name='编辑',exact=True).click()
    page.get_by_label('GeoJSON',exact=True).fill(feature)
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    expect(inspector).to_contain_text('Point')
    # Browser response fault injection only: the rejected attempt is not forwarded.
    # Real PostgreSQL source rejection is covered by the server integration suite.
    rejected=[]
    def reject_first_publication(route):
        body=route.request.post_data_json
        if body.get('action')=='publish':
            rejected.append(body)
            route.fulfill(status=400,content_type='application/json',body=json.dumps({'error':{'code':'publication_attempt_rejected','message':'测试首次源表拒绝','uncertain':False}}))
            return
        route.continue_()
    page.route('**/api/console',reject_first_publication)
    page.get_by_role('button',name='发布版本',exact=True).click()
    page.get_by_label('版本说明',exact=True).fill('首次拒绝验证')
    page.get_by_role('button',name='确认发布',exact=True).click()
    expect(page.get_by_role('dialog').get_by_role('alert')).to_contain_text('测试首次源表拒绝')
    expect(page.get_by_role('button',name='确认发布',exact=True)).to_be_enabled()
    expect(page.get_by_role('button',name='重试原发布',exact=True)).to_have_count(0)
    expect(page.get_by_label('版本说明',exact=True)).to_be_editable()
    assert len(rejected)==1
    assert page.evaluate('sessionStorage.getItem("gl.publication")') is None
    assert command({'action':'project','project':project})['head']=='0'
    assert command({'action':'workspace','project':project,'workspace':rejected[0]['workspace']})['version']==rejected[0]['version']
    page.screenshot(path=str(shots/'next-publication-rejected.png'),full_page=True)
    page.get_by_role('button',name='关闭',exact=True).click()
    page.unroute('**/api/console',reject_first_publication)
    expect(page.get_by_role('button',name='添加要素',exact=True)).to_be_enabled()
    # Correct through the real editor in the same workspace, then publish below.
    page.get_by_role('button',name='编辑',exact=True).click()
    corrected=json.loads(feature)
    corrected['properties']['recovery']='corrected after rejected attempt'
    page.get_by_label('GeoJSON',exact=True).fill(json.dumps(corrected))
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    expect(page.get_by_role('dialog')).to_have_count(0)
    corrected_version=str(int(rejected[0]['version'])+1)
    expect(source).to_contain_text('v'+corrected_version)
    assert command({'action':'workspace','project':project,'workspace':rejected[0]['workspace']})['version']==corrected_version
    captured=[]
    def interrupted(route):
        body=route.request.post_data_json
        if body.get('action')=='publish':
            captured.append(body)
            if len(captured)==1:
                response=route.fetch()
                assert response.status==200
                route.abort('failed')
                return
            if len(captured)==2:
                # The earlier request really committed, but the browser cannot yet
                # confirm it. A synthetic source-rejection response must retain it.
                route.fulfill(status=400,content_type='application/json',body=json.dumps({'error':{'code':'publication_attempt_rejected','message':'测试重试源表拒绝','uncertain':False}}))
                return
            if len(captured)==3:
                route.fulfill(status=401,content_type='application/json',body=json.dumps({'error':{'message':'expired test session','uncertain':False}}))
                return
        route.continue_()
    page.route('**/api/console',interrupted)
    page.get_by_role('button',name='发布版本',exact=True).click()
    page.get_by_label('版本说明',exact=True).fill('添加道路')
    page.get_by_role('button',name='确认发布',exact=True).click()
    expect(page.get_by_role('button',name='重试原发布',exact=True)).to_be_enabled()
    page.get_by_role('button',name='关闭',exact=True).click()
    expect(page.get_by_role('button',name='添加要素',exact=True)).to_be_disabled()
    # Reconstruct the request after a reload, even though the workspace is already published.
    page.goto(origin+'/workspaces?project='+project)
    page.get_by_role('button',name='重试原发布',exact=True).click()
    page.get_by_role('dialog').get_by_role('button',name='重试原发布',exact=True).click()
    expect(page.get_by_role('dialog').get_by_role('alert')).to_contain_text('测试重试源表拒绝')
    expect(page.get_by_role('dialog').get_by_role('button',name='重试原发布',exact=True)).to_be_enabled()
    expect(page.get_by_label('版本说明',exact=True)).not_to_be_editable()
    retained=page.evaluate('sessionStorage.getItem("gl.publication")')
    assert retained is not None
    assert json.loads(retained)==captured[0]==captured[1]
    assert captured[0]['workspace']==rejected[0]['workspace']
    assert captured[0]['version']==corrected_version
    assert captured[0]['requestId']!=rejected[0]['requestId']
    page.screenshot(path=str(shots/'next-publication-pending-rejection.png'),full_page=True)
    page.get_by_role('dialog').get_by_role('button',name='重试原发布',exact=True).click()
    page.wait_for_url('**/login?expired=1')
    assert page.evaluate('sessionStorage.getItem("gl.publication")') is not None
    page.get_by_role('tab', name='API Key 登录', exact=True).click()
    page.get_by_label('API Key',exact=True).fill(api_key)
    page.get_by_role('button',name='进入控制台').click()
    page.wait_for_url('**/projects')
    page.goto(origin+'/workspaces?project='+project)
    page.get_by_role('button',name='重试原发布',exact=True).click()
    page.get_by_role('dialog').get_by_role('button',name='重试原发布',exact=True).click()
    expect(page.get_by_text('版本 r1 已发布',exact=True)).to_be_visible()
    assert len(captured)==4 and captured[0]==captured[1]==captured[2]==captured[3]
    page.get_by_role('button',name='完成',exact=True).click()
    assert page.evaluate('sessionStorage.getItem("gl.publication")') is None
    page.unroute('**/api/console',interrupted)
    assert command({'action':'project','project':project})['head']=='1'
    datasets=command({'action':'datasets','project':project})
    data=command({'action':'features','project':project,'dataset':datasets[0]['id']})
    assert data['type']=='FeatureCollection' and data['features'][0]['properties']['exact']==18446744073709551615
    assert data['features'][0]['properties']['recovery']=='corrected after rejected attempt'
    for index in range(21):
        command({'action':'createDataset','geometryType':'point','project':project,'name':f'分页数据集 {index:02}'})
    page.goto(origin+'/datasets?project='+project)
    expect(page.get_by_text('第 1 页 · 本页 20 项',exact=True)).to_be_visible()
    page.get_by_role('button',name='下一页',exact=True).click()
    expect(page.get_by_text('第 2 页 · 本页 2 项',exact=True)).to_be_visible()
    page.get_by_role('button',name='上一页',exact=True).click()
    expect(page.get_by_text('第 1 页 · 本页 20 项',exact=True)).to_be_visible()
    page.goto(origin+'/history?project='+project)
    expect(page.get_by_role('cell',name='添加道路',exact=True)).to_be_visible()
    page.get_by_role('button',name='详情',exact=True).click()
    changes=page.get_by_role('list',name='要素变更',exact=True)
    changes.get_by_role('button').filter(has_text='road-1').click()
    expect(page.get_by_role('dialog')).to_contain_text('18446744073709551615')
    page.get_by_role('dialog').get_by_role('button',name='GeoJSON',exact=True).click()
    expect(page.locator('pre').filter(has_text='18446744073709551615')).to_be_visible()
    page.get_by_role('button',name='Close',exact=True).click()
    page.get_by_role('button',name='撤销',exact=True).click()
    page.get_by_role('button',name='创建撤销工作区',exact=True).click()
    expect(page.get_by_text('工作区已创建：',exact=False)).to_be_visible()
    # Conflict, update (rebase) and publish dialogs on a real two-workspace conflict.
    merge=command({'action':'createProject','name':'冲突验证 '+uuid.uuid4().hex[:8]})['id']
    points=command({'action':'createDataset','geometryType':'point','project':merge,'name':'设施'})['id']
    def point(key, name, lanes):
        return {'dataset':points,'featureId':key,'feature':json.dumps({'type':'Feature','id':key,'properties':{'name':name,'lanes':lanes},'geometry':{'type':'Point','coordinates':[104.06,30.66]}})}
    def merge_save(workspace, edits):
        return command({'action':'save','project':merge,'workspace':workspace['id'],'version':workspace['version'],'edits':edits})['version']
    def merge_publish(workspace, version, message):
        return command({'action':'publish','project':merge,'workspace':workspace['id'],'version':version,'requestId':str(uuid.uuid4()),'message':message})
    seed=command({'action':'createWorkspace','project':merge})
    merge_publish(seed,merge_save(seed,[point('p1','天府广场',6),point('p2','春熙路',4)]),'初始数据')
    theirs=command({'action':'createWorkspace','project':merge})
    mine=command({'action':'createWorkspace','project':merge})
    other=command({'action':'createWorkspace','project':merge})
    theirs_version=merge_save(theirs,[point('p1','天府广场',8),point('p2','春熙路步行街',4)])
    merge_save(mine,[point('p1','天府广场',10)])
    merge_save(other,[point('p2','春熙路商圈',4),point('p3','新增道路',2)])
    merge_publish(theirs,theirs_version,'他人先发布')
    page.goto(origin+'/workspaces?project='+merge)
    page.get_by_role('tab',name='表格',exact=True).click()
    row=page.get_by_role('row').filter(has=page.get_by_role('button',name='更多操作 '+mine['id'],exact=True))
    expect(row).to_contain_text('落后 1')
    row.get_by_role('button',name='更新',exact=True).click()
    update=page.get_by_role('dialog')
    expect(update).to_contain_text('他人先发布')
    expect(update).to_contain_text('1 个要素与已发布版本冲突')
    update.get_by_role('button',name='解决冲突',exact=True).last.click()
    conflict=page.get_by_role('navigation',name='冲突要素',exact=True)
    expect(conflict.get_by_role('button')).to_have_count(1)
    confirm=page.get_by_role('button',name='更新到 r2',exact=True)
    expect(confirm).to_be_disabled()
    expect(page.get_by_role('dialog')).to_contain_text('0/1')
    page.get_by_role('dialog').get_by_role('heading',name='天府广场').click()
    page.keyboard.press('1')
    expect(page.get_by_role('dialog')).to_contain_text('1/1')
    page.screenshot(path=str(shots/'next-conflict-dialog.png'),full_page=True)
    confirm.click()
    expect(page.get_by_role('dialog')).to_have_count(0)
    rebased=command({'action':'workspace','project':merge,'workspace':mine['id']})
    assert rebased['baseRevision']=='2', rebased
    assert command({'action':'conflicts','project':merge,'workspace':mine['id']})['total']=='0'
    page.get_by_role('tab',name='表格',exact=True).click()
    row.get_by_role('button',name='发布',exact=True).click()
    publish=page.get_by_role('dialog')
    expect(publish).to_contain_text('r3')
    publish.get_by_role('button',name='变更明细').click()
    expect(publish.get_by_role('list',name='要素变更',exact=True)).to_contain_text('天府广场')
    page.get_by_label('版本说明',exact=True).fill('采用我的车道数')
    page.get_by_role('button',name='确认发布',exact=True).click()
    expect(page.get_by_text('版本 r3 已发布',exact=True)).to_be_visible()
    expect(page.locator('.context-card .context-stats dd').first).to_have_text('r3')
    page.get_by_role('link',name='查看版本').click()
    page.wait_for_url(re.compile(r'/history\?.*revision=3'))
    expect(page.get_by_role('dialog')).to_contain_text('采用我的车道数')
    page.get_by_role('button',name='Close',exact=True).click()
    features=command({'action':'features','project':merge,'dataset':points})['features']
    assert next(f for f in features if f['id']=='p1')['properties']['lanes']==10
    # Resolve-only flow with a bulk action; the publish dialog flags the conflict first.
    page.goto(origin+'/workspaces?project='+merge)
    page.get_by_role('tab',name='表格',exact=True).click()
    row=page.get_by_role('row').filter(has=page.get_by_role('button',name='更多操作 '+other['id'],exact=True))
    row.get_by_role('button',name='发布',exact=True).click()
    expect(page.get_by_role('dialog')).to_contain_text('1 个要素与 r3 冲突')
    expect(page.get_by_role('button',name='确认发布',exact=True)).to_be_disabled()
    publish=page.get_by_role('dialog',name='发布到新版本')
    publish.get_by_role('button',name='变更明细',exact=True).click()
    changes=publish.get_by_role('list',name='要素变更',exact=True)
    expect(changes).to_contain_text('p2')
    page.get_by_role('dialog').get_by_role('button',name='解决冲突',exact=True).click()
    page.get_by_role('button',name='批量操作').click()
    page.get_by_role('menuitem',name='全部采用已发布').click()
    page.get_by_role('button',name='应用 1 个解决',exact=True).click()
    expect(page.get_by_role('dialog',name='发布到新版本')).not_to_contain_text('冲突',timeout=10000)
    assert command({'action':'conflicts','project':merge,'workspace':other['id']})['total']=='0'
    expect(changes).to_contain_text('p3')
    publish.get_by_label('版本说明',exact=True).fill('同窗解决冲突后发布')
    publish.get_by_role('button',name='确认发布',exact=True).click()
    expect(page.get_by_text('版本 r4 已发布',exact=True)).to_be_visible()
    page.get_by_role('button',name='完成',exact=True).click()
    assert any(row['id']=='p3' for row in command({'action':'features','project':merge,'dataset':points})['features'])
    page.goto(origin+'/access?project='+project)
    page.get_by_role('button',name='设置成员权限',exact=True).click()
    page.get_by_role('dialog',name='设置成员权限',exact=True).get_by_label('成员身份',exact=True).fill(member_id)
    page.get_by_role('dialog',name='设置成员权限',exact=True).get_by_label('当前密码',exact=True).fill(password)
    page.get_by_role('button',name='保存权限',exact=True).click()
    expect(page.get_by_text('成员权限已更新。',exact=True)).to_be_visible()
    expect(page.get_by_role('cell',name=member_id,exact=True)).to_be_visible()
    page.get_by_role('button',name='移除成员 '+member_id,exact=True).click()
    page.get_by_role('dialog',name='移除成员',exact=True).get_by_label('当前密码',exact=True).fill(password)
    page.get_by_role('button',name='确认移除',exact=True).click()
    expect(page.get_by_role('cell',name=member_id,exact=True)).to_have_count(0)
    page.goto(origin+'/project-status?project='+project)
    page.get_by_role('button',name='归档项目',exact=True).click()
    expect(page.get_by_role('button',name='恢复项目',exact=True)).to_be_visible()
    page.get_by_role('button',name='恢复项目',exact=True).click()
    expect(page.get_by_role('button',name='归档项目',exact=True)).to_be_visible()
    page.goto(origin+'/audit?project='+project)
    expect(page.get_by_text('第 1 页 · 本页 20 项',exact=True)).to_be_visible()
    page.get_by_role('button',name='下一页',exact=True).click()
    expect(page.get_by_text('set_member',exact=True)).to_be_visible()
    # Interoperability and concurrent paging: workspace beyond first 100, 256-byte ID,
    # stale draft pages, and a published snapshot pinned while another user publishes.
    edge=command({'action':'createProject','name':'分页边界 '+uuid.uuid4().hex[:8]})['id']
    dataset=command({'action':'createDataset','geometryType':'point','project':edge,'name':'边界要素'})['id']
    workspaces=[command({'action':'createWorkspace','project':edge}) for _ in range(101)]
    listed={w['id'] for w in command({'action':'workspaces','project':edge,'limit':100})}
    workspace=next(w for w in workspaces if w['id'] not in listed)
    spaced_id=' '+'x'*254+' '
    def edit_item(identifier, label):
        return {'dataset':dataset,'featureId':identifier,'feature':json.dumps({'type':'Feature','id':identifier,'properties':{'label':label,'exact':18446744073709551615},'geometry':None})}
    saved=command({'action':'save','project':edge,'workspace':workspace['id'],'version':workspace['version'],'edits':[edit_item(spaced_id,'spaced')]+[edit_item(f'f-{i:02}','original') for i in range(21)]})
    page.goto(origin+'/datasets?project='+edge)
    page.get_by_role('button',name='边界要素',exact=True).click()
    # The data source combobox looks up a workspace that is not on the first page.
    source=page.get_by_role('combobox',name='数据来源',exact=True)
    source.click()
    page.get_by_role('combobox',name='工作区标识',exact=True).fill(workspace['id'])
    page.get_by_role('option',name='使用工作区').click()
    expect(source).to_have_attribute('data-value',workspace['id'])
    inspector=page.get_by_role('complementary',name='要素信息')
    page.locator('.feature-row',has_text='x'*254).click()
    page.get_by_role('button',name='编辑',exact=True).click()
    assert page.get_by_label('要素标识',exact=True).input_value()==spaced_id
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    expect(page.get_by_role('dialog')).to_have_count(0)
    expect(page.locator('.feature-row')).to_have_count(22)
    expect(page.locator('.map-progress')).to_have_count(0)
    expect(page.get_by_role('button',name='添加要素',exact=True)).to_be_enabled()
    # A stale draft view cannot overwrite a newer workspace version.
    current=command({'action':'workspace','project':edge,'workspace':workspace['id']})
    saved=command({'action':'save','project':edge,'workspace':workspace['id'],'version':current['version'],'edits':[edit_item('f-20','late')]})
    page.locator('.feature-row',has_text='f-00').click()
    page.get_by_role('button',name='编辑',exact=True).click()
    page.get_by_role('button',name='保存到工作区',exact=True).click()
    expect(page.get_by_role('dialog').get_by_role('alert')).to_be_visible()
    page.get_by_role('button',name='取消',exact=True).click()
    page.get_by_role('button',name='刷新',exact=True).click()
    page.locator('.feature-row',has_text='f-20').click()
    expect(inspector).to_contain_text('late')
    expect(source).to_contain_text('v'+saved['version'])
    command({'action':'publish','project':edge,'workspace':workspace['id'],'version':saved['version'],'requestId':str(uuid.uuid4()),'message':'snapshot one'})
    source.click()
    page.get_by_role('option',name='已发布的数据').click()
    expect(source).to_have_attribute('data-value','')
    expect(page.locator('.feature-row')).to_have_count(22)
    next_workspace=command({'action':'createWorkspace','project':edge})
    next_saved=command({'action':'save','project':edge,'workspace':next_workspace['id'],'version':next_workspace['version'],'edits':[edit_item('f-20','second')]})
    command({'action':'publish','project':edge,'workspace':next_workspace['id'],'version':next_saved['version'],'requestId':str(uuid.uuid4()),'message':'snapshot two'})
    # The loaded published view keeps its revision until refreshed.
    page.locator('.feature-row',has_text='f-20').click()
    expect(inspector).to_contain_text('无几何')
    expect(inspector).to_contain_text('late')
    page.get_by_role('button',name='刷新',exact=True).click()
    expect(inspector).to_contain_text('second')
    page.goto(origin+'/projects')
    expect(page.get_by_role('link',name=name,exact=True)).to_be_visible()
    page.screenshot(path=str(shots/'next-projects.png'),full_page=True)
    page.set_viewport_size({'width':390,'height':844})
    expect(page.get_by_role('button',name='打开导航',exact=True)).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=str(shots/'next-mobile.png'),full_page=True)
    copied=next(c for c in context.cookies() if c['name']=='gl_session')
    page.get_by_role('button',name='打开导航',exact=True).click()
    page.get_by_role('button',name='退出登录',exact=True).click()
    page.wait_for_url('**/login')
    assert not any(c['name']=='gl_session' for c in context.cookies())
    # Logout revokes the server-side session: a copied cookie no longer authenticates.
    replay=browser.new_context()
    replay.add_cookies([copied])
    response=replay.request.post(origin+'/api/console',data={'action':'info'},headers={'Origin':origin})
    assert response.status==401, response.status
    replay.close()
    assert page.evaluate('localStorage.length')==0
    assert page.evaluate('sessionStorage.getItem("gl.publication")') is None
    page.screenshot(path=str(shots/'next-login-mobile.png'),full_page=True)
    response=context.request.post(origin+'/api/console',data={'action':'info'},headers={'Origin':origin})
    assert response.status==401
    assert not errors, errors
    browser.close()
print('Console passed: session/CSRF, exact JSON, injected first publication rejection + same-workspace correction, lost committed response + injected retry rejection + expired-login retry with original intent, 101 workspaces, long IDs, concurrent draft/published paging, history/undo, conflict/update/publish dialogs, access/audit, logout (server-side revocation) and mobile layout.')
