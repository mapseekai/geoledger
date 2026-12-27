#!/usr/bin/env python3
"""Disposable TLS, native restore and restricted-role binding drill. Requires Docker/OpenSSL."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request
from urllib.parse import quote
import uuid
from benchmark import ports, stop
from auth_test_support import provision, auth_call
import secrets
from benchmark_incremental import verify_source_crud


def restore_database(container, dump, sql):
    # The disposable container owns this database. A no-op restore must fail.
    sql("DROP DATABASE geoledger_test", "postgres")
    sql("CREATE DATABASE geoledger_test TEMPLATE template0", "postgres")
    if sql("SELECT to_regclass('public.gl_projects') IS NULL AND to_regclass('business.roads') IS NULL") != 't':
        raise RuntimeError("restore target was not empty")
    with dump.open('rb') as backup:
        subprocess.run(['docker','exec','-i',container,'pg_restore','-U','postgres','--exit-on-error',
                        '-d','geoledger_test'],stdin=backup,check=True)
    if sql("SELECT EXISTS(SELECT 1 FROM public.gl_projects) AND EXISTS(SELECT 1 FROM business.roads)") != 't':
        raise RuntimeError("restore did not recover the fixture")


def main():
    if not __debug__:
        raise SystemExit("PostGIS release verification requires Python assertions (disable -O)")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--server', type=Path, default=Path('target/debug/geoledger-server'))
    p.add_argument('--image', default='postgis/postgis@sha256:01a6a70e41e6c4467c8f55f6063555ed72db2d6662cd0d571040d42eadaeb6f6')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--web', action='store_true')
    p.add_argument('--chromium')
    a = p.parse_args()
    if a.web and not a.chromium: p.error("--web requires --chromium")
    a.output = a.output.resolve()
    a.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    dbport, plainport, http, grpc, webport = ports(5)
    container = 'geoledger-release-' + uuid.uuid4().hex[:12]
    plain_container = container + '-plaintext'
    processes = []
    env = {k:v for k,v in os.environ.items() if not k.startswith('GL_')}
    tls = a.output / 'tls'
    subprocess.run(['bash', 'scripts/make-test-certs.sh', str(tls)], check=True)
    password = secrets.token_hex(32)
    tls_url = f'postgresql://geoledger_app:{password}@localhost:{dbport}/geoledger_test?sslrootcert={quote(str(tls / "ca.crt"))}'
    env.update(GL_DATABASE_URL=tls_url + '&sslmode=verify-full',
               GL_TEST_TLS_DATABASE_URL=tls_url,
               GL_TEST_TLS_WRONG_HOST_DATABASE_URL=tls_url.replace('@localhost:', '@127.0.0.1:'),
               GL_TEST_PLAINTEXT_DATABASE_URL=f'postgresql://postgres@127.0.0.1:{plainport}/geoledger_test')
    def sql(statement, database='geoledger_test'):
        return subprocess.check_output(['docker','exec','-i',container,'psql','-U','postgres','-d',database,'-At','-v','ON_ERROR_STOP=1'], input=statement, text=True).strip()
    def start(cmd, name, url):
        with (a.output/(name+'.log')).open('w') as log:
            proc = subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        processes.append(proc)
        for _ in range(120):
            try:
                with urllib.request.urlopen(url,timeout=1): return proc
            except OSError: pass
            if proc.poll() is not None: raise RuntimeError(name+' exited; inspect log')
            time.sleep(.25)
        raise RuntimeError(name+' readiness timeout')
    def wait_database(name):
        for _ in range(120):
            if subprocess.run(['docker','exec',name,'pg_isready','-h','127.0.0.1','-U','postgres','-d','geoledger_test'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode == 0:
                return
            time.sleep(.5)
        raise RuntimeError(name + ' readiness timeout')
    try:
        # Reuse production's hostssl/SCRAM policy and private-key ownership.
        entrypoint = ('install -d -o postgres -m 0700 /run/geoledger-tls && '
                      'install -o postgres -m 0600 /tls/postgis.key /run/geoledger-tls/server.key && '
                      'install -o postgres -m 0644 /tls/postgis.crt /run/geoledger-tls/server.crt && '
                      'exec docker-entrypoint.sh postgres -c ssl=on '
                      '-c ssl_cert_file=/run/geoledger-tls/server.crt '
                      '-c ssl_key_file=/run/geoledger-tls/server.key '
                      '-c ssl_min_protocol_version=TLSv1.2 -c hba_file=/etc/geoledger/pg_hba.conf')
        subprocess.run(['docker','run','--rm','-d','--name',container,'-e','POSTGRES_PASSWORD',
                        '-e','POSTGRES_DB=geoledger_test','-p',f'127.0.0.1:{dbport}:5432',
                        '-v',f'{tls}:/tls:ro','-v',f'{Path("deploy/postgis/pg_hba.conf").resolve()}:/etc/geoledger/pg_hba.conf:ro',
                        '--entrypoint','sh',a.image,'-c',entrypoint],
                       env={**os.environ, 'POSTGRES_PASSWORD': secrets.token_hex(32)}, check=True,stdout=subprocess.DEVNULL)
        wait_database(container)
        subprocess.run(['docker','cp','deploy/postgis/initialize.sh',container+':/tmp/initialize.sh'],check=True)
        subprocess.run(['docker','exec','-e','POSTGRES_USER=postgres','-e','POSTGRES_DB=geoledger_test','-e','GL_DB_APP_PASSWORD',container,'sh','/tmp/initialize.sh'],
                       env={**os.environ, 'GL_DB_APP_PASSWORD': password}, check=True,stdout=subprocess.DEVNULL)
        subprocess.run(['docker','run','--rm','-d','--name',plain_container,'-e','POSTGRES_HOST_AUTH_METHOD=trust',
                        '-e','POSTGRES_DB=geoledger_test','-p',f'127.0.0.1:{plainport}:5432',a.image,'postgres','-c','ssl=off'],
                       check=True,stdout=subprocess.DEVNULL)
        wait_database(plain_container)
        subprocess.run(['cargo','+1.92.0','test','--locked','-p','geoledger-engine','--test','postgres_tls','--','--ignored','--test-threads=1'],
                       env=env,check=True)
        sql("CREATE SCHEMA business AUTHORIZATION geoledger_app; SET ROLE geoledger_app; CREATE TABLE business.roads(id text PRIMARY KEY, name text, geom geometry(LineString,4326)); INSERT INTO business.roads VALUES('one','original',ST_GeomFromText('LINESTRING(104 35,105 36)',4326));")
        sql('CREATE SCHEMA private; CREATE TABLE private.unrelated(secret text)')
        assert sql("SELECT has_table_privilege('geoledger_app','private.unrelated','SELECT')") == 'f'
        assert sql("SELECT rolsuper OR rolcreatedb OR rolcreaterole FROM pg_roles WHERE rolname='geoledger_app'") == 'f'
        base=f'http://127.0.0.1:{http}'
        cmd=[str(a.server.resolve()),'--storage','postgis','--data-dir',str(a.output/'data'),'--http',f'127.0.0.1:{http}','--grpc',f'127.0.0.1:{grpc}']
        server=start(cmd,'server',base+'/ready')
        identity=provision(base,a.output/'data',a.output/'api-key')
        token=identity['api_key']
        def call(op, body, credential=None):
            req=urllib.request.Request(base+'/api/v1/'+op,data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+(credential or token),'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=30) as r:return json.load(r)
        project=call('create_project',{'name':'restore drill'})['project']
        dataset=call('create_dataset',{'project':project,'name':'roads','postgis_table':{'schema':'business','table':'roads','id_column':'id','geometry_column':'geom'}})['dataset']
        def publish(value):
            workspace=call('create_workspace',{'project':project})['workspace']
            v=call('save',{'project':project,'workspace':workspace,'expected_workspace_version':0,'edits':[{'dataset':dataset,'feature_id':'one','feature':{'type':'Feature','id':'one','properties':{'name':value},'geometry':{'type':'LineString','coordinates':[[104,35],[106,37]]}}}]})['version']
            return call('publish',{'project':project,'workspace':workspace,'expected_workspace_version':v,'request_id':str(uuid.uuid4()),'message':value})
        temporary=secrets.token_urlsafe(32)
        user=auth_call(base,'create_user',{'username':'restore-member','password':temporary,'current_password':identity['password']},identity['session'])
        login=auth_call(base,'login_password',{'username':'restore-member','password':temporary})
        password=secrets.token_urlsafe(32)
        changed=auth_call(base,'change_password',{'current_password':temporary,'new_password':password},login['session'])
        member=auth_call(base,'create_api_key',{'name':'restore','current_password':password},changed['session'])
        call('set_member',{'project':project,'subject':user['id'],'role':'viewer'})
        publish('before backup')
        before=call('features',{'project':project,'dataset':dataset})
        audit=call('audit',{'project':project,'limit':1000})
        with (a.output/'backup.dump').open('wb') as output:
            subprocess.run(['docker','exec',container,'pg_dump','-U','postgres','-Fc','geoledger_test'],stdout=output,check=True)
        stop(server)
        started=time.monotonic()
        restore_database(container, a.output/'backup.dump', sql)
        server=start(cmd,'restored',base+'/ready')
        assert call('features',{'project':project,'dataset':dataset}) == before
        assert call('audit',{'project':project,'limit':1000}) == audit
        assert call('features',{'project':project,'dataset':dataset},member['api_key']) == before
        restore_seconds=time.monotonic()-started
        publish('after restore')
        assert sql("SELECT name FROM business.roads WHERE id='one'",'geoledger_test') == 'after restore'
        assert call('features',{'project':project,'dataset':dataset,'revision':2}) == before
        sql('SET ROLE geoledger_app; CREATE TABLE business.source(id text PRIMARY KEY, attributes jsonb, geom geometry(LineString,4326))','geoledger_test')
        source=call('create_dataset',{'project':project,'name':'batch source','postgis_table':{'schema':'business','table':'source','id_column':'id','geometry_column':'geom'}})['dataset']
        verify_source_crud(call,lambda statement:sql(statement,'geoledger_test'),project,source,{'type':'Feature','id':'sample','properties':{'attributes':{'exact':18446744073709551615}},'geometry':{'type':'LineString','coordinates':[[104,35],[106,37]]}})
        call('delete_project',{'project':project,'confirm_name':'restore drill'})
        assert sql("SELECT name FROM business.roads WHERE id='one'",'geoledger_test') == 'after restore'
        assert sql("SELECT count(*) FROM pg_trigger WHERE tgrelid='business.roads'::regclass AND NOT tgisinternal",'geoledger_test') == '0'
        if a.web:
            env.update(GL_WEB_ENDPOINT=f'http://127.0.0.1:{http}',GL_WEB_ORIGIN=f'http://127.0.0.1:{webport}',GL_WEB_SESSION_SECRET=secrets.token_urlsafe(48))
            start(['npm','--prefix','web','start','--','--port',str(webport)],'web',env['GL_WEB_ORIGIN']+'/login')
            subprocess.run([os.sys.executable,'scripts/test-console-postgis.py','--url',env['GL_WEB_ORIGIN'],'--api-key-file',str(a.output/'api-key'),'--chromium',a.chromium,'--screenshots',str(a.output/'screenshots')],check=True,timeout=180)
        (a.output/'result.json').write_text(json.dumps({'passed':True,'image':a.image,'database_tls':True,'wrong_ca_rejected':True,'wrong_hostname_rejected':True,'plaintext_downgrade_rejected':True,'restore_seconds':restore_seconds,'restricted_role':True,'native_restore':True,'source_survives_unbind':True,'source_batches':[1,100,500]},indent=2))
        print('PASS database TLS, restricted role, native restore, history, audit, continued publication and source unbinding; restore seconds:',round(restore_seconds,3))
    finally:
        for proc in reversed(processes): stop(proc)
        subprocess.run(['docker','rm','-f',container,plain_container],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

if __name__ == '__main__': main()
