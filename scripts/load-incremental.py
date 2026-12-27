#!/usr/bin/env python3
"""Bounded concurrent CRUD soak against a disposable existing benchmark dataset."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import time
import urllib.request
import uuid


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values)*fraction)-1)] if values else None


def failed_latency_gates(summary, limit):
    return {op: value for op, value in summary.items()
            if op.rsplit('/', 1)[-1] in ('save', 'publish', 'replay') and not (value['p95_ms'] <= limit)}


def statistics(samples, limit):
    summary = {op: {'count': len(v), 'p95_ms': percentile(v, .95), 'p99_ms': percentile(v, .99), 'max_ms': max(v)} for op, v in samples.items()}
    passed = not failed_latency_gates(summary, limit)
    return summary, passed


def verify_stage(call, dataset, features, action, receipt):
    revision = receipt.get('revision')
    if (receipt.get('status') != 'published' or receipt.get('changes') != len(features)
            or type(revision) is not int or revision <= 0):
        raise RuntimeError('incomplete publication receipt')
    # The UUID prefix isolates this worker's rows. Read outside the timed stage
    # at the receipt revision, even if another writer has already advanced HEAD.
    prefix = features[0]['id'].rsplit('-', 1)[0] + '-'
    expected = {} if action == 'delete' else {row['id']: row for row in features}
    after = prefix
    while True:
        page = call('features', {'dataset': dataset, 'revision': revision, 'after': after, 'limit': 100})
        if page['revision'] != revision:
            raise RuntimeError('readback revision mismatch')
        for row in page['features']:
            if not row['id'].startswith(prefix):
                if expected:
                    raise RuntimeError('missing published features')
                return
            target = expected.pop(row['id'], None)
            if target is None or any(row[key] != target[key] for key in ('properties', 'geometry')):
                raise RuntimeError('readback mismatch')
        cursor = page.get('next_after')
        if not cursor:
            break
        if cursor <= after or not page['features'] or cursor != page['features'][-1]['id']:
            raise RuntimeError('invalid readback cursor')
        after = cursor
    if expected:
        raise RuntimeError('missing published features')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',type=Path,required=True)
    p.add_argument('--feature',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=300)
    p.add_argument('--workers',type=int,default=20)
    p.add_argument('--p95-ms',type=float,default=5000)
    a=p.parse_args()
    if os.environ.get('GL_BENCH_DISPOSABLE')!='1': p.error('disposable fixture required')
    if not 1<=a.workers<=100 or not 1<=a.seconds<=86400 or a.p95_ms<=0:p.error('invalid load limits')
    manifest=json.loads(a.manifest.read_text())
    with a.feature.open() as f: original=json.loads(next(f))
    token=Path(os.environ['GL_API_KEY_FILE']).read_text().strip()
    base=os.environ['GL_BASE_URL']
    deadline=time.monotonic()+a.seconds
    def worker(index):
        timings={}; errors=[]; cycles=0
        def call(op,body):
            body['project']=manifest['project']
            route = 'publish' if op == 'replay' else op
            req=urllib.request.Request(base+'/api/v1/'+route,data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            started=time.monotonic()
            with urllib.request.urlopen(req,timeout=30) as r:result=json.load(r)
            elapsed=(time.monotonic()-started)*1000
            timings.setdefault(op,[]).append(elapsed)
            if op in ('save','publish','replay'): timings.setdefault(f'{action}/{count}/{op}',[]).append(elapsed)
            return result
        try:
            while time.monotonic()<deadline:
                count=(10,100,500)[(index+cycles)%3]
                prefix=uuid.uuid4().hex
                features=[]
                for n in range(count):
                    value=json.loads(json.dumps(original));value['id']=f'{prefix}-{n}';features.append(value)
                for action in ('add','modify','delete'):
                    stage_started=time.monotonic()
                    workspace=call('create_workspace',{})['workspace'];version=0
                    for offset in range(0,count,100):
                        edits=[]
                        for feature in features[offset:offset+100]:
                            if action=='modify': feature['properties']['attributes']['soak_revision']=cycles
                            edits.append({'dataset':manifest['dataset'],'feature_id':feature['id'],'feature':None if action=='delete' else feature})
                        version=call('save',{'workspace':workspace,'expected_workspace_version':version,'edits':edits})['version']
                    request={'workspace':workspace,'expected_workspace_version':version,'request_id':str(uuid.uuid4()),'message':'soak '+action}
                    receipt=call('publish',request)
                    timings.setdefault(f'{action}/{count}/total',[]).append((time.monotonic()-stage_started)*1000)
                    if call('replay', request) != receipt:
                        raise RuntimeError('publication replay mismatch')
                    verify_stage(call, manifest['dataset'], features, action, receipt)
                cycles+=1
        except Exception as error: errors.append(type(error).__name__+': '+str(error))
        return timings,errors,cycles
    with ThreadPoolExecutor(max_workers=a.workers) as pool:results=list(pool.map(worker,range(a.workers)))
    samples={};errors=[];cycles=0
    for timings,failures,count in results:
        errors.extend(failures);cycles+=count
        for op,values in timings.items():samples.setdefault(op,[]).extend(values)
    summary, latency_passed = statistics(samples, a.p95_ms)
    passed=not errors and all(count>=1 for _,_,count in results) and latency_passed
    a.output.write_text(json.dumps({'passed':passed,'workers':a.workers,'seconds':a.seconds,'cycles':cycles,'operations':summary,'errors':errors,'p95_limit_ms':a.p95_ms,'failed_latency_gates':failed_latency_gates(summary, a.p95_ms)},indent=2))
    if not passed:raise SystemExit('incremental soak failed; inspect report')

if __name__=='__main__':main()
