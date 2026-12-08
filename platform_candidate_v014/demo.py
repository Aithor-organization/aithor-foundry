"""Developer-only repeatable authored-fixture demo, not UI acceptance evidence."""
import argparse
import importlib.metadata
import json
from pathlib import Path
from .tests import fixtures
from .engine import Engine
from .dependencies import inventory,tree_digest,canonical

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
    root=Path(args.output).absolute();root.mkdir(exist_ok=False);source=fixtures(root);original=tree_digest(inventory(source));engine=Engine(root/'workspace')
    try:
        row=engine.prepare(source);identity=engine.approve(row['id'],'APPROVE '+row['plan_hash'],engine.review(row['id'])['token']);engine.apply(row['id']);report=engine.verify(row['id']);export=engine.export(row['id'],root/'package')
        try:sdk={'installed_version':importlib.metadata.version('langgraph'),'execution':'NOT_RUN'}
        except importlib.metadata.PackageNotFoundError:sdk={'status':'unavailable','reason':'SDK not installed in this venv','execution':'NOT_RUN'}
        result={'developer_demo':True,'job':row['id'],'state':engine.get(row['id'])['state'],'plan_hash':row['plan_hash'],'original_unchanged':tree_digest(inventory(source))==original,'shield':row['payload']['checks']['shield'],'compiler':row['payload']['checks']['compiler'],'loop':report['loop'],'identity':identity,'sdk':sdk,'export':export,'ui_acceptance':'separate evidence; this script is not a user UI flow','sandbox':'NOT_RUN','clean_host':'NOT_RUN'}
        (root/'demo-result.json').write_bytes(canonical(result));print(json.dumps({'state':result['state'],'original_unchanged':result['original_unchanged'],'shield':result['shield']['status'],'loop':result['loop']['status'],'sdk':sdk,'path':str(root)}))
    finally:engine.close()
if __name__=='__main__':main()
