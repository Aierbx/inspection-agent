"""Local Docker deployment/rollback smoke; no registry and no production mutations."""
import argparse
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import tempfile
from uuid import uuid4

from scripts.deploy import deploy


def main(output):
    project='inspection-deploy-smoke-'+uuid4().hex[:8]
    good='ghcr.io/inspection-local/friday:'+uuid4().hex+uuid4().hex[:8]
    bad='ghcr.io/inspection-local/friday:'+uuid4().hex+uuid4().hex[:8]
    created=[]
    def call(command,**kwargs):
        return subprocess.run(command,check=True,capture_output=True,text=True,encoding='utf-8',errors='replace',**kwargs)
    with tempfile.TemporaryDirectory(prefix='inspection-deploy-smoke-') as directory:
        target=Path(directory)
        # Same bootstrap prerequisite as a real deployment: a provisioned KB,
        # copied to this test target without any production conversations.
        source=Path(__file__).resolve().parents[1]/'data'
        data=target/'data';data.mkdir()
        for name in ('standards','reports','chroma','index_manifest'):
            if (source/name).is_dir(): shutil.copytree(source/name,data/name)
        for name in ('catalog.json','bm25_index.pkl'):
            if (source/name).is_file(): shutil.copy2(source/name,data/name)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
        (target/'.env').write_text(f'API_KEY=offline-smoke\nBASE_URL=http://127.0.0.1:9\nINSPECTION_PORT={port}\n',encoding='utf-8')
        compose=Path(__file__).resolve().parents[1]/'compose.deploy.yaml'
        env=dict(os.environ,INSPECTION_TARGET=str(target),INSPECTION_IMAGE=good)
        base=['docker','compose','--project-name',project,'--project-directory',str(target),
              '--env-file',str(target/'.env'),'-f',str(compose)]
        report={'project':project,'registry_pull_exercised':False,'production_modified':False}
        try:
            call(['docker','tag','inspection-agent-app:latest',good]);created.append(good)
            (target/'Dockerfile').write_text('FROM inspection-agent-app:latest\nCMD ["python","-c","raise SystemExit(7)"]\n',encoding='utf-8')
            call(['docker','build','-t',bad,str(target)]);created.append(bad)
            call(base+['up','-d','--pull','never','--wait','--wait-timeout','90','app'],env=env)
            def local_registry(command,**kwargs):
                if 'compose' in command and 'pull' in command:
                    return subprocess.CompletedProcess(command,0,'','')
                return subprocess.run(command,**kwargs)
            deploy(good,target,project,timeout=90,run=local_registry)
            report['healthy_deployment']=True
            try:
                deploy(bad,target,project,timeout=20,run=local_registry)
            except RuntimeError as error:
                report['rollback_message']=str(error)
                report['rollback_passed']='previous image restored and healthy' in str(error)
            else:
                report['rollback_passed']=False
            report['passed']=report['healthy_deployment'] and report['rollback_passed']
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            print(json.dumps(report),flush=True)
            return 0 if report['passed'] else 1
        except subprocess.CalledProcessError as error:
            print((error.stderr or '')[-2000:],flush=True)
            logs=subprocess.run(base+['logs','--tail','30','app'],env=env,capture_output=True,text=True,encoding='utf-8',errors='replace')
            print(logs.stdout[-2500:],flush=True)
            raise
        finally:
            # The generated UUID project owns only test app/networks; no volumes are deleted.
            subprocess.run(base+['down','--timeout','10'],env=env,capture_output=True,text=True)
            for image in created:
                subprocess.run(['docker','image','rm',image],capture_output=True,text=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('eval/deploy-smoke-2026-11-28.json'))
    raise SystemExit(main(parser.parse_args().output))
