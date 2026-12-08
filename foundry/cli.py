import argparse
import json
import sys
from pathlib import Path
from .product import Foundry
from .safety import Blocked
from .cores import unavailable

def main():
    parser=argparse.ArgumentParser(description='Foundry local candidate coordinator')
    parser.add_argument('--store',default='.foundry-store')
    sub=parser.add_subparsers(dest='command',required=True)
    for name,arg in [('import','source'),('import-package','source'),('analyze','job'),('apply','plan'),('verify','job'),('rollback','job'),('status','job')]:
        sub.add_parser(name).add_argument(arg)
    sub.add_parser('jobs')
    for name in ('propose','retry'):
        command=sub.add_parser(name);command.add_argument('job');command.add_argument('--max-input-chars',type=int)
    approval=sub.add_parser('approve');approval.add_argument('plan');approval.add_argument('--hash',required=True)
    export=sub.add_parser('export');export.add_argument('job');export.add_argument('destination')
    args=parser.parse_args();f=None
    try:
        f=Foundry(Path(args.store))
        if args.command=='import': result=f.ingest(args.source)
        elif args.command=='import-package':result=f.import_package(args.source)
        elif args.command=='jobs':result=f.list_jobs()
        elif args.command in ('propose','retry'):result=getattr(f,args.command)(args.job,args.max_input_chars)
        elif args.command=='approve':
            if not sys.stdin.isatty():raise Blocked('real CLI approval requires an interactive console')
            plan=f.plan(args.plan)
            print(json.dumps(plan['payload'],indent=2,ensure_ascii=False))
            print('Review this exact diff. Type APPROVE followed by the full hash: '+args.hash)
            result=f.approve(args.plan,args.hash,input(),channel='cli')
        elif args.command=='export':result=f.export(args.job,args.destination)
        elif args.command=='status':result=f.inspect(args.job)
        else:result=getattr(f,args.command)(getattr(args,'job',None) or args.plan)
        print(json.dumps(result,indent=2,ensure_ascii=False))
    except FileNotFoundError as exc:
        result=unavailable('Foundry',exc);result['status']='BLOCKED'
        print(json.dumps(result,ensure_ascii=True));return 2
    except (Blocked,OSError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc)},ensure_ascii=False));return 2
    finally:
        if f is not None:f.close()
    return 0

if __name__=='__main__':raise SystemExit(main())
